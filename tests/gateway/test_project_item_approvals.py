"""Each immutable proposal item can receive comments and an independent decision."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reqflow.gateway import deps
from reqflow.gateway.routes import projects as routes
from reqflow.projects.models import ProjectError, Proposal
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def group(tmp_path):
    store = ProjectStore(tmp_path / "approvals.sqlite3")
    pid = store.create_project("owner", "研发群")["project_id"]
    store.add_member(pid, "owner", {"display_name": "开发", "role": "member", "account_id": "member"})
    return store, pid


def proposal(store, pid, changes=None):
    run = store.post_chat(pid, "owner", "@ReqFlow 整理", uuid4().hex)["run"]
    context = store.begin_run(run["run_id"])
    source = context["messages"][-1]["message_id"]
    items = changes if changes is not None else [{"kind": "requirement", "after": {"title": title}}
                                                for title in ("导出报表", "项目检索")]
    contract = Proposal.model_validate({"summary": "仅保留两项独立需求。", "items": [
        {"reason": "成员明确提出", "source_refs": [source], **item} for item in items]})
    result = store.save_result(run["run_id"], context, contract)
    return next(row for row in store.collection(pid, "owner", "change_sets") if row["change_set_id"] == result["change_set_id"])


def review(store, pid, change, index, decision="approve", account="owner", comment="确认"):
    return store.review_item(pid, account, change["change_set_id"], index, decision, change["snapshot_hash"], comment)


@pytest.mark.parametrize("decisions,status,version", [
    (("approve", "approve"), "applied", 2),
    (("approve", "reject"), "partially_applied", 1),
    (("reject", "approve"), "partially_applied", 1),
    (("reject", "reject"), "rejected", 0),
])
def test_independent_decisions_apply_only_approved_items(group, decisions, status, version):
    store, pid = group
    change = proposal(store, pid)
    assert review(store, pid, change, 0, decisions[0])["status"] == "pending_review"
    assert len(store.state(pid, "member")["objects"]) == int(decisions[0] == "approve")
    assert review(store, pid, change, 1, decisions[1])["status"] == status
    state = store.state(pid, "member")
    assert state["version"] == version
    assert {obj["content"]["title"] for obj in state["objects"]} == {
        title for title, decision in zip(("导出报表", "项目检索"), decisions, strict=True) if decision == "approve"}
    restored = ProjectStore(store.path).collection(pid, "member", "change_sets")[0]
    assert restored["status"] == status and len(restored["item_reviews"]) == 2
    assert restored["snapshot_hash"] == change["snapshot_hash"]
    assert restored["snapshot"] == change["snapshot"]
    assert len(store.collection(pid, "member", "history")) == version


def test_parallel_same_item_is_idempotent_and_bulk_review_cannot_reapply(group):
    store, pid = group
    change = proposal(store, pid)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: review(store, pid, change, 0), range(2)))
    assert store.state(pid, "owner")["version"] == 1
    assert len(store.collection(pid, "owner", "history")) == 1
    with pytest.raises(ProjectError) as conflict:
        review(store, pid, change, 0, "reject")
    assert conflict.value.status == 409
    with pytest.raises(ProjectError, match="逐条审批"):
        store.review(pid, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "")
    review(store, pid, change, 1)
    assert len(store.state(pid, "owner")["objects"]) == 2


def test_member_comments_persist_but_only_managers_review(group):
    store, pid = group
    change = proposal(store, pid)
    with pytest.raises(ProjectError) as forbidden:
        review(store, pid, change, 0, account="member")
    assert forbidden.value.status == 403
    store.comment_item(pid, "member", change["change_set_id"], 1, "检索要覆盖标题", change["snapshot_hash"])
    restored = ProjectStore(store.path).collection(pid, "owner", "change_sets")[0]
    assert restored["item_comments"][0]["comment"] == "检索要覆盖标题"
    assert restored["item_comments"][0]["item_index"] == 1
    assert restored["item_comments"][0]["author_name"] == "开发"
    assert not restored["item_reviews"]
    review(store, pid, change, 1, "reject", comment="本期不做检索")
    run = store.post_chat(pid, "owner", "@ReqFlow 继续", "follow-up")["run"]
    context = store.begin_run(run["run_id"])
    assert {"title": "项目检索", "decision": "reject", "comment": "本期不做检索"} in context["review_feedback"]
    assert {"title": "项目检索", "decision": "comment", "comment": "检索要覆盖标题"} in context["review_feedback"]
    assert store.state(pid, "owner")["version"] == 0


def test_item_review_rejects_wrong_snapshots_indices_projects_and_stale_state(group):
    store, pid = group
    change = proposal(store, pid)
    for action in (
        lambda: store.review_item(pid, "owner", change["change_set_id"], 0, "approve", "0" * 64, ""),
        lambda: store.comment_item(pid, "member", change["change_set_id"], 0, "意见", "0" * 64),
        lambda: review(store, pid, change, -1),
        lambda: review(store, pid, change, 9),
    ):
        with pytest.raises(ProjectError):
            action()
    other = store.create_project("owner", "其他项目")["project_id"]
    with pytest.raises(ProjectError) as wrong_project:
        review(store, other, change, 0)
    assert wrong_project.value.status == 404
    another = proposal(store, pid)
    review(store, pid, change, 0)
    with pytest.raises(ProjectError) as stale:
        review(store, pid, another, 0)
    assert stale.value.status == 409
    review(store, pid, change, 1)
    assert store.state(pid, "owner")["version"] == 2


def test_updates_and_deletes_use_the_approved_snapshot(group):
    store, pid = group
    original = proposal(store, pid)
    store.review(pid, "owner", original["change_set_id"], "approve", original["snapshot_hash"], "")
    objects = store.state(pid, "owner")["objects"]
    change = proposal(store, pid, [
        {"kind": "requirement", "operation": "update", "target_ref": objects[0]["object_id"], "after": {"title": "新版需求"}},
        {"kind": "requirement", "operation": "delete", "target_ref": objects[1]["object_id"]},
    ])
    review(store, pid, change, 0)
    review(store, pid, change, 1)
    remaining = store.state(pid, "owner")["objects"]
    assert len(remaining) == 1 and remaining[0]["content"]["title"] == "新版需求"
    assert store.collection(pid, "owner", "change_sets")[0]["snapshot"] == change["snapshot"]


def test_proposal_contract_limits_review_workload():
    item = {"kind": "requirement", "after": {"title": "需求"}, "reason": "成员提出", "source_refs": ["message"]}
    assert len(Proposal(summary="六项", items=[item] * 6).items) == 6
    assert Proposal(summary="无需审批").items == []
    with pytest.raises(ValidationError):
        Proposal(summary="过多条目", items=[item] * 7)


def test_item_comment_and_review_routes_use_authenticated_members(group, monkeypatch):
    store, pid = group
    change = proposal(store, pid)
    monkeypatch.setattr(deps, "project_service", ProjectService(store, MagicMock()))
    monkeypatch.setattr(routes, "account", lambda request: request.headers.get("x-test-account", "member"))
    app = FastAPI()

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, exc.status)

    app.include_router(routes.router)
    path = f"/api/projects/{pid}/change-sets/{change['change_set_id']}/items/0"
    body = {"snapshot_hash": change["snapshot_hash"], "comment": "确认导出范围"}
    with TestClient(app) as client:
        assert client.post(path + "/comments", json={**body, "comment": " "}).status_code == 422
        assert client.post(path + "/comments", json=body, headers={"x-test-account": "stranger"}).status_code == 403
        assert client.post(path + "/comments", json=body).status_code == 201
        assert client.post(path + "/review", json={**body, "decision": "approve"}).status_code == 403
        approved = client.post(path + "/review", json={**body, "decision": "approve"}, headers={"x-test-account": "owner"})
        assert approved.status_code == 200 and approved.json()["status"] == "pending_review"
        changes = client.get(f"/api/projects/{pid}/change-sets").json()["change_sets"][0]
        assert len(changes["item_comments"]) == len(changes["item_reviews"]) == 1
        assert client.get(f"/api/projects/{pid}/state").json()["version"] == 1
