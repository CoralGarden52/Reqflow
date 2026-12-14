"""Agent work changes require explicit user execution or snapshot approval."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import deps
from reqflow.gateway.routes import project_collaboration
from reqflow.projects.collaboration_models import WorkItemInput
from reqflow.projects.models import ProjectError
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def project_work(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    pid = store.create_project("owner", "研发协作")["project_id"]
    store.add_member(pid, "owner", {"display_name": "成员", "role": "member", "account_id": "member"})
    return store, pid


def request(key="once", apply=False):
    return {"instruction": "新增联调任务，12 月 2 日开始、12 月 4 日完成", "idempotency_key": key, "apply": apply}


def draft():
    return {"summary": "新增联调任务并安排日期。", "changes": [
        {"operation": "create", "fields": {"title": "接口联调", "start_date": "2026-12-02", "due_date": "2026-12-04"}}
    ]}


def test_agent_draft_waits_for_authorized_review_and_is_idempotent(project_work):
    store, pid = project_work
    context = store.work_agent_context(pid, "member")
    plan = store.save_work_plan(pid, "member", request(), draft(), context)
    assert plan["status"] == "pending_review"
    assert store.work_items(pid, "owner") == []
    with pytest.raises(ProjectError) as denied:
        store.review_work_plan(pid, "member", plan["plan_id"], "approve", plan["snapshot_hash"])
    assert denied.value.status == 403
    applied = store.review_work_plan(pid, "owner", plan["plan_id"], "approve", plan["snapshot_hash"])
    assert applied["status"] == "applied"
    items = store.work_items(pid, "member")
    assert len(items) == 1
    assert (items[0]["title"], items[0]["start_date"], items[0]["due_date"]) == (
        "接口联调", "2026-12-02", "2026-12-04")
    again = store.review_work_plan(pid, "owner", plan["plan_id"], "approve", plan["snapshot_hash"])
    assert again == applied
    assert len(store.work_items(pid, "owner")) == 1


def test_user_explicit_execution_writes_once_and_preserves_unmodified_fields(project_work):
    store, pid = project_work
    item = store.save_work_item(pid, "owner", WorkItemInput(
        title="已有任务", description="保留验收条件", priority="high", due_date="2026-12-01"
    ).model_dump(mode="json"))
    context = store.work_agent_context(pid, "member")
    change = {"summary": "延期至 12 月 4 日。", "changes": [
        {"operation": "update", "item_id": item["item_id"], "fields": {"due_date": "2026-12-04"}}
    ]}
    plan = store.save_work_plan(pid, "member", request(apply=True), change, context)
    assert plan["status"] == "applied"
    updated = store.work_items(pid, "owner")[0]
    assert (updated["description"], updated["priority"], updated["due_date"], updated["version"]) == (
        "保留验收条件", "high", "2026-12-04", 2)
    assert store.save_work_plan(pid, "member", request(apply=True), change, context) == plan
    assert store.work_items(pid, "owner")[0]["version"] == 2


def test_stale_approval_rolls_back_entire_batch(project_work):
    store, pid = project_work
    item = store.save_work_item(pid, "owner", WorkItemInput(title="已有任务").model_dump(mode="json"))
    context = store.work_agent_context(pid, "owner")
    changes = draft()
    changes["changes"].append({"operation": "update", "item_id": item["item_id"], "fields": {"status": "done"}})
    plan = store.save_work_plan(pid, "owner", request(), changes, context)
    store.save_work_item(pid, "member", WorkItemInput(title="人工调整", version=1).model_dump(mode="json"), item["item_id"])
    with pytest.raises(ProjectError) as conflict:
        store.review_work_plan(pid, "owner", plan["plan_id"], "approve", plan["snapshot_hash"])
    assert conflict.value.status == 409
    assert [(row["title"], row["version"]) for row in store.work_items(pid, "owner")] == [("人工调整", 2)]
    assert store.work_plans(pid, "owner")[0]["status"] == "pending_review"


def test_rejection_is_durable_and_cannot_later_be_approved(project_work):
    store, pid = project_work
    plan = store.save_work_plan(pid, "member", request(), draft(), store.work_agent_context(pid, "member"))
    reopened = ProjectStore(store.path)
    rejected = reopened.review_work_plan(pid, "owner", plan["plan_id"], "reject", plan["snapshot_hash"])
    assert rejected["status"] == "rejected"
    with pytest.raises(ProjectError) as conflict:
        reopened.review_work_plan(pid, "owner", plan["plan_id"], "approve", plan["snapshot_hash"])
    assert conflict.value.status == 409
    assert reopened.work_items(pid, "owner") == []


@pytest.mark.parametrize("change", [
    {"operation": "create", "fields": {"title": None}},
    {"operation": "create", "fields": {"title": "逆序日期", "start_date": "2026-12-05", "due_date": "2026-12-04"}},
    {"operation": "create", "fields": {"title": "越界负责人", "assignee": "other_member"}},
    {"operation": "delete", "item_id": "other_project_task"},
    {"operation": "create", "item_id": "chosen_id", "fields": {"title": "伪造编号"}},
])
def test_invalid_model_changes_leave_no_plan_or_partial_writes(project_work, change):
    store, pid = project_work
    proposal = draft()
    proposal["changes"].append(change)
    with pytest.raises(ProjectError):
        store.save_work_plan(pid, "owner", request(apply=True), proposal, store.work_agent_context(pid, "owner"))
    assert store.work_plans(pid, "owner") == []
    assert store.work_items(pid, "owner") == []


def test_model_cannot_authorize_its_own_writes(project_work):
    store, pid = project_work
    proposal = {**draft(), "apply": True}
    with pytest.raises(ProjectError):
        store.save_work_plan(pid, "member", request(), proposal, store.work_agent_context(pid, "member"))
    assert store.work_items(pid, "owner") == []


def test_revoked_membership_and_assignee_are_rechecked_at_commit(project_work):
    store, pid = project_work
    context = store.work_agent_context(pid, "member")
    member = next(row for row in context["members"] if row["display_name"] == "成员")
    proposal = draft()
    proposal["changes"].append({"operation": "create", "fields": {"title": "分配成员", "assignee": member["member_id"]}})
    plan = store.save_work_plan(pid, "member", request(), proposal, context)
    store.remove_chat_member(pid, "owner", member["member_id"])
    with pytest.raises(ProjectError) as denied:
        store.save_work_plan(pid, "member", request(key="second", apply=True), draft(), context)
    assert denied.value.status == 403
    with pytest.raises(ProjectError):
        store.review_work_plan(pid, "owner", plan["plan_id"], "approve", plan["snapshot_hash"])
    assert store.work_items(pid, "owner") == []
    assert store.work_plans(pid, "owner")[0]["status"] == "pending_review"


def test_approval_requires_exact_snapshot_and_current_project(project_work):
    store, pid = project_work
    plan = store.save_work_plan(pid, "owner", request(), draft(), store.work_agent_context(pid, "owner"))
    with pytest.raises(ProjectError) as conflict:
        store.review_work_plan(pid, "owner", plan["plan_id"], "approve", "0" * 64)
    assert conflict.value.status == 409
    other = store.create_project("owner", "另一个项目")["project_id"]
    with pytest.raises(ProjectError) as absent:
        store.review_work_plan(other, "owner", plan["plan_id"], "approve", plan["snapshot_hash"])
    assert absent.value.status == 404
    assert store.work_items(pid, "owner") == []


def test_clear_optional_fields_and_delete_existing_item(project_work):
    store, pid = project_work
    member = next(row for row in store.work_agent_context(pid, "owner")["members"] if row["display_name"] == "成员")
    first = store.save_work_item(pid, "owner", WorkItemInput(
        title="清除排期", assignee=member["member_id"], start_date="2026-12-01", due_date="2026-12-02",
    ).model_dump(mode="json"))
    second = store.save_work_item(pid, "owner", WorkItemInput(title="删除任务").model_dump(mode="json"))
    proposal = {"summary": "清除排期并删除任务", "changes": [
        {"operation": "update", "item_id": first["item_id"], "fields": {"assignee": None, "start_date": None, "due_date": None}},
        {"operation": "delete", "item_id": second["item_id"]},
    ]}
    plan = store.save_work_plan(pid, "member", request(apply=True), proposal, store.work_agent_context(pid, "member"))
    assert plan["result"] == {"created": 0, "updated": 1, "deleted": 1}
    remaining, = store.work_items(pid, "owner")
    assert remaining["title"] == "清除排期"
    assert remaining["assignee"] is remaining["start_date"] is remaining["due_date"] is None


def test_concurrent_retries_commit_once_and_cannot_change_authorization(project_work):
    store, pid = project_work
    context = store.work_agent_context(pid, "member")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: store.save_work_plan(pid, "member", request(apply=True), draft(), context), range(2)))
    assert results[0] == results[1]
    assert len(store.work_items(pid, "owner")) == 1
    with pytest.raises(ProjectError) as conflict:
        store.find_work_plan(pid, "member", request(apply=False))
    assert conflict.value.status == 409


@pytest.fixture
def work_api(project_work, monkeypatch):
    store, pid = project_work
    service = ProjectService(store, SimpleNamespace())
    service.work_agent = SimpleNamespace(plan=AsyncMock(return_value=draft()))
    monkeypatch.setattr(deps, "project_service", service)
    monkeypatch.setattr(project_collaboration, "account", lambda req: req.headers.get("x-test-account", "owner"))
    app = FastAPI()

    @app.exception_handler(ProjectError)
    async def error(req, exc):
        return JSONResponse({"detail": str(exc)}, exc.status)

    app.include_router(project_collaboration.router)
    with TestClient(app) as client:
        yield SimpleNamespace(store=store, pid=pid, service=service, client=client, url=f"/api/projects/{pid}")
    asyncio.run(service.close())


def test_http_defaults_to_draft_then_owner_approves(work_api):
    w = work_api
    payload = {"instruction": "新增联调任务", "idempotency_key": "http-once"}
    response = w.client.post(w.url + "/work-plans", json=payload, headers={"x-test-account": "member"})
    assert response.status_code == 201, response.text
    plan = response.json()
    assert plan["status"] == "pending_review"
    assert w.client.get(w.url + "/work-items").json() == {"items": []}
    assert w.client.post(w.url + "/work-plans", json=payload, headers={"x-test-account": "member"}).json() == plan
    assert w.service.work_agent.plan.await_count == 1
    review = w.url + f"/work-plans/{plan['plan_id']}/review"
    body = {"decision": "approve", "snapshot_hash": plan["snapshot_hash"]}
    assert w.client.post(review, json=body, headers={"x-test-account": "member"}).status_code == 403
    assert w.client.post(review, json=body).json()["status"] == "applied"
    assert w.client.get(w.url + "/work-items").json()["items"][0]["title"] == "接口联调"
    assert w.client.get(w.url + "/work-plans").json()["plans"][0]["status"] == "applied"


def test_http_explicit_execution_and_project_access(work_api):
    w = work_api
    response = w.client.post(w.url + "/work-plans", json=request(apply=True))
    assert response.status_code == 201 and response.json()["status"] == "applied"
    assert len(w.store.work_items(w.pid, "owner")) == 1
    for method in ("get", "post"):
        kwargs = {"json": request()} if method == "post" else {}
        assert getattr(w.client, method)(w.url + "/work-plans", headers={"x-test-account": "stranger"}, **kwargs).status_code == 403
    assert w.service.work_agent.plan.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("large_snapshot", [False, True])
async def test_planner_returns_structured_read_only_proposal_and_closes_model(large_snapshot):
    import json

    from reqflow.projects.work_agent import ProjectWorkAgent

    response = SimpleNamespace(content=json.dumps(draft()), break_reason=None)
    model = SimpleNamespace(context_window=1200 if large_snapshot else 128000, id="test", close_client=AsyncMock())
    captured = {}

    def create(project_id, role, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(run=AsyncMock(return_value=response))

    runtime = SimpleNamespace(create=create, tool_config=lambda: SimpleNamespace(compact_token_limit=None))
    agent = ProjectWorkAgent(SimpleNamespace(agent_runtime=runtime), model_factory=lambda: model)
    context = {"project_id": "project", "work_items": [], "members": []}
    if large_snapshot:
        context["work_items"] = [{"title": "长任务", "description": "协作内容" * 5000}]
    parsed = await agent.plan("project", "新增任务", context)
    assert parsed == draft()
    if large_snapshot:
        tool, = captured["tools"]
        page = json.loads(tool.read_governance_context("work_items", limit=100))
        assert page["total"] > 100 and page["next_offset"] == 100
        assert "协作内容" in page["content"]
    else:
        assert captured["tools"] == []
    assert captured["tool_config"].include_memory_tools is False
    assert captured["tool_config"].include_session_search is False
    assert captured["tool_config"].auto_load_mcp is False
    model.close_client.assert_awaited_once()


@pytest.mark.asyncio
async def test_planner_timeout_reports_failure_and_closes_model():
    from reqflow.projects.work_agent import ProjectWorkAgent

    model = SimpleNamespace(context_window=128000, id="test", close_client=AsyncMock())
    runtime = SimpleNamespace(
        create=lambda *args, **kwargs: SimpleNamespace(run=AsyncMock(side_effect=asyncio.TimeoutError)),
        tool_config=lambda: SimpleNamespace(compact_token_limit=None),
    )
    planner = ProjectWorkAgent(SimpleNamespace(agent_runtime=runtime), model_factory=lambda: model)
    with pytest.raises(ProjectError) as failed:
        await planner.plan("project", "新增任务", {"project_id": "project", "work_items": [], "members": []})
    assert failed.value.status == 504
    model.close_client.assert_awaited_once()


@pytest.mark.asyncio
async def test_planner_corrects_invalid_output_before_returning_a_complete_draft():
    import json

    from reqflow.projects.work_agent import ProjectWorkAgent

    model = SimpleNamespace(context_window=128000, id="test", close_client=AsyncMock())
    tasks, timeouts = [], []

    async def run(task, *, config):
        tasks.append(task)
        timeouts.append(config.run_timeout)
        await asyncio.sleep(0.01)
        content = '{"summary":"缺少标题","changes":[{"operation":"create","fields":{}}]}' if len(tasks) == 1 else (
            "草案如下：\n```json\n" + json.dumps(draft()) + "\n```\n请审阅。")
        return SimpleNamespace(content=content, break_reason=None)

    runtime = SimpleNamespace(create=lambda *args, **kwargs: SimpleNamespace(run=run),
                              tool_config=lambda: SimpleNamespace(compact_token_limit=None))
    planner = ProjectWorkAgent(SimpleNamespace(agent_runtime=runtime), model_factory=lambda: model, timeout=30)
    assert await planner.plan("project", "新增任务", {"project_id": "project", "work_items": [], "members": []}) == draft()
    assert len(tasks) == 2 and "校验错误" in tasks[1]
    assert 0 < timeouts[1] < timeouts[0] <= 30
    model.close_client.assert_awaited_once()


@pytest.mark.asyncio
async def test_planner_never_returns_a_partially_valid_write_batch():
    from reqflow.projects.work_agent import ProjectWorkAgent

    model = SimpleNamespace(context_window=128000, id="test", close_client=AsyncMock())
    run = AsyncMock(return_value=SimpleNamespace(content='{"summary":"bad","changes":[{"operation":"create","fields":{}}]}', break_reason=None))
    runtime = SimpleNamespace(create=lambda *args, **kwargs: SimpleNamespace(run=run),
                              tool_config=lambda: SimpleNamespace(compact_token_limit=None))
    planner = ProjectWorkAgent(SimpleNamespace(agent_runtime=runtime), model_factory=lambda: model)
    with pytest.raises(ProjectError, match="自动修正"):
        await planner.plan("project", "新增任务", {"project_id": "project", "work_items": [], "members": []})
    assert run.await_count == 2
    model.close_client.assert_awaited_once()


def _seed_succeeded_run(store, pid, key, title):
    from reqflow.projects.models import Proposal

    run = store.post_chat(pid, "owner", f"@ReqFlow 整理 {title}", key)["run"]
    context = store.begin_run(run["run_id"])
    msg_id = context["messages"][-1]["message_id"]
    proposal = Proposal.model_validate({
        "summary": f"已整理 {title}",
        "items": [{
            "kind": "task",
            "operation": "create",
            "after": {"title": title, "description": "", "status": "open"},
            "reason": "讨论决定",
            "source_refs": [msg_id],
        }],
        "uncertainties": [],
    })
    store.save_result(run["run_id"], context, proposal)
    return run["run_id"]


def test_incremental_analysis_schedule_only_processes_unscheduled_runs(work_api):
    from datetime import date

    w = work_api
    today = date.today().isoformat()
    assert w.client.get(w.url + "/analysis-schedule").json() == {
        "pending_count": 0, "pending_run_ids": [], "latest_plan": None,
    }
    assert w.client.post(w.url + "/analysis-schedule", json={"start_date": today, "timezone": "UTC"}).status_code == 409

    run1 = _seed_succeeded_run(w.store, w.pid, "r1", "需求设计")
    run2 = _seed_succeeded_run(w.store, w.pid, "r2", "后端实现")
    run_rejected = _seed_succeeded_run(w.store, w.pid, "r3", "已驳回需求")
    cs = w.store.collection(w.pid, "owner", "change_sets")[0]
    w.store.review(w.pid, "owner", cs["change_set_id"], "reject", cs["snapshot_hash"], "不做")

    status = w.client.get(w.url + "/analysis-schedule").json()
    assert status["pending_count"] == 2
    assert status["pending_run_ids"] == [run1, run2]

    seen_contexts = []

    async def fake_schedule(project_id, instruction, context):
        seen_contexts.append(context)
        tasks = []
        for idx, rid in enumerate(context["analysis"]["run_ids"]):
            tasks.append({
                "key": f"t{idx}",
                "title": f"排期任务-{rid[-4:]}",
                "effort_days": 2,
                "depends_on": [f"t{idx - 1}"] if idx else [],
                "source_refs": [f"analysis:{rid}:item:0"],
            })
        return {"summary": "按未排期分析安排", "tasks": tasks}

    w.service.work_agent.schedule = fake_schedule
    first_res = w.client.post(w.url + "/analysis-schedule", json={"start_date": today, "timezone": "UTC"})
    assert first_res.status_code == 201, first_res.text
    assert first_res.json()["snapshot"]["analysis_schedule"]["run_ids"] == [run1, run2]
    assert len(w.store.work_items(w.pid, "owner")) == 2
    assert seen_contexts[0]["analysis"]["run_ids"] == [run1, run2]

    after_first = w.client.get(w.url + "/analysis-schedule").json()
    assert after_first["pending_count"] == 0
    assert after_first["pending_run_ids"] == []
    assert after_first["latest_plan"]["plan_id"] == first_res.json()["plan_id"]
    assert w.client.post(w.url + "/analysis-schedule", json={"start_date": today, "timezone": "UTC"}).status_code == 409

    run3 = _seed_succeeded_run(w.store, w.pid, "r4", "联调测试")
    assert w.client.get(w.url + "/analysis-schedule").json()["pending_run_ids"] == [run3]
    second_res = w.client.post(w.url + "/analysis-schedule", json={"start_date": today, "timezone": "UTC"})
    assert second_res.status_code == 201, second_res.text
    assert seen_contexts[1]["analysis"]["run_ids"] == [run3]
    assert f"analysis:{run1}:item:0" not in seen_contexts[1]["analysis"]["sources"]
    assert f"analysis:{run2}:item:0" not in seen_contexts[1]["analysis"]["sources"]
    assert f"analysis:{run_rejected}:item:0" not in seen_contexts[1]["analysis"]["sources"]
    assert len(w.store.work_items(w.pid, "owner")) == 3
    assert w.client.get(w.url + "/analysis-schedule").json()["pending_count"] == 0


def test_scheduling_maps_job_title_and_account_to_project_members(work_api):
    from datetime import date

    w = work_api
    pm = w.store.add_member(w.pid, "owner", {
        "display_name": "product", "role": "member", "account_id": "product", "job_title": "产品",
    })
    dev = w.store.add_member(w.pid, "owner", {
        "display_name": "dev", "role": "member", "account_id": "dev", "job_title": "研发",
    })
    qa = w.store.add_member(w.pid, "owner", {
        "display_name": "qa", "role": "member", "account_id": "qa", "job_title": "测试",
    })
    run_id = _seed_succeeded_run(w.store, w.pid, "role-map", "角色排期")

    async def role_schedule(project_id, instruction, context):
        assert any(m.get("job_title") == "产品" and m.get("account_id") == "product" for m in context["members"])
        return {
            "summary": "按职能分配任务",
            "tasks": [
                {"key": "prd", "title": "需求评审", "assignee": "产品", "effort_days": 1,
                 "source_refs": [f"analysis:{run_id}:item:0"]},
                {"key": "impl", "title": "后端开发", "assignee": "dev", "effort_days": 2,
                 "depends_on": ["prd"], "source_refs": [f"analysis:{run_id}:item:0"]},
                {"key": "test", "title": "集成测试", "assignee": qa["member_id"], "effort_days": 1,
                 "depends_on": ["impl"], "source_refs": [f"analysis:{run_id}:item:0"]},
            ],
        }

    w.service.work_agent.schedule = role_schedule
    res = w.client.post(w.url + "/analysis-schedule", json={"start_date": date.today().isoformat(), "timezone": "UTC"})
    assert res.status_code == 201, res.text
    by_title = {item["title"]: item["assignee"] for item in w.store.work_items(w.pid, "owner")}
    assert by_title == {
        "需求评审": pm["member_id"],
        "后端开发": dev["member_id"],
        "集成测试": qa["member_id"],
    }
