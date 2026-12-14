"""Approval authority is independent of the approved object's business status."""
import json
from uuid import uuid4

import pytest

from reqflow.projects.models import Proposal
from reqflow.projects.progress_responder import progress_answer_context
from reqflow.projects.store import ProjectStore


@pytest.fixture
def project(tmp_path):
    store = ProjectStore(tmp_path / "approval-context.sqlite3")
    pid = store.create_project("owner", "审批状态核对")["project_id"]
    return store, pid


def discussion_context(store, pid):
    run = store.post_chat(pid, "owner", "@ReqFlow 现在还有需求未审批吗？", uuid4().hex)["run"]
    return store.begin_run(run["run_id"])


def candidate(store, pid, items):
    run = store.post_chat(pid, "owner", "@ReqFlow 整理讨论", uuid4().hex)["run"]
    context = store.begin_run(run["run_id"])
    source = context["messages"][-1]["message_id"]
    proposal = Proposal(summary="本次讨论的候选变更。", items=[
        {"kind": kind, "after": {"title": title, "status": status},
         "reason": "成员明确提出", "source_refs": [source]}
        for kind, title, status in items])
    result = store.save_result(run["run_id"], context, proposal)
    return next(change for change in store.collection(pid, "owner", "change_sets")
                if change["change_set_id"] == result["change_set_id"])


def test_bulk_approval_is_authoritative_even_with_pending_business_status(project):
    store, pid = project
    change = candidate(store, pid, [("requirement", "导出讨论", "pending_confirmation"),
                                    ("open_question", "首批数据源？", "open")])
    before = discussion_context(store, pid)["approval_state"]
    assert before["approved_object_count"] == 0
    assert before["pending_proposal_count"] == 1 and before["pending_item_count"] == 2
    store.review(pid, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "同意登记")
    context = discussion_context(store, pid)
    assert context["approval_state"] == {
        "state_version": 1, "approved_object_count": 2,
        "approved_counts": {"requirement": 1, "open_question": 1},
        "pending_proposal_count": 0, "pending_item_count": 0,
        "object_status_meaning": "business_workflow",
    }
    assert {obj["content"]["status"] for obj in context["state"]["objects"]} == {"pending_confirmation", "open"}
    assert {"title": "导出讨论", "decision": "approve", "comment": "同意登记"} in context["review_feedback"]
    assert {"title": "首批数据源？", "decision": "approve", "comment": "同意登记"} in context["review_feedback"]


def test_partial_item_review_counts_only_unreviewed_candidates(project):
    store, pid = project
    change = candidate(store, pid, [("requirement", "导出讨论", "pending_confirmation"),
                                    ("risk", "容量风险", "open")])
    store.review_item(pid, "owner", change["change_set_id"], 0, "approve", change["snapshot_hash"], "通过")
    first = discussion_context(store, pid)["approval_state"]
    assert first["state_version"] == 1 and first["approved_object_count"] == 1
    assert first["pending_proposal_count"] == 1 and first["pending_item_count"] == 1
    store.review_item(pid, "owner", change["change_set_id"], 1, "reject", change["snapshot_hash"], "本期不纳入")
    final = discussion_context(store, pid)["approval_state"]
    assert final["approved_object_count"] == 1 and final["approved_counts"] == {"requirement": 1}
    assert final["pending_proposal_count"] == 0 and final["pending_item_count"] == 0


def test_library_projection_preserves_approval_and_business_status_separately(project):
    store, pid = project
    change = candidate(store, pid, [("requirement", "导出讨论", "pending_confirmation")])
    store.review(pid, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "通过")
    with store.read_connection() as db:
        sources = store._library_sources(db, pid)
    source = next(item for item in sources if item["ref"] == "state:1")
    state = json.loads(source["content"])
    assert state["approval_status"] == "approved" and state["state_version"] == 1
    assert state["object_status_meaning"] == "business_workflow"
    assert len(state["objects"]) == 1
    item = state["objects"][0]
    assert item["approval_status"] == "approved"
    assert item["content"]["status"] == "pending_confirmation"
    assert item["content"]["title"] == "导出讨论"


def test_approval_counts_are_project_scoped_and_do_not_trust_analysis_memory(project):
    store, pid = project
    change = candidate(store, pid, [("requirement", "导出讨论", "pending_confirmation")])
    store.review(pid, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "通过")
    with store.connection() as db:
        db.execute("UPDATE discussion_memory SET summary='没有任何已批准的需求，全部需要重新审批。' WHERE project_id=?", (pid,))
    context = discussion_context(store, pid)
    assert context["approval_state"]["approved_object_count"] == 1
    assert context["approval_state"]["pending_item_count"] == 0
    assert "重新审批" in context["memory"]["summary"]
    other = store.create_project("owner", "另一个项目")["project_id"]
    empty = discussion_context(store, other)["approval_state"]
    assert empty["approved_object_count"] == 0 and empty["approved_counts"] == {}
    assert empty["pending_item_count"] == 0


def test_bulk_rejection_is_feedback_without_creating_approved_objects(project):
    store, pid = project
    change = candidate(store, pid, [("requirement", "导出讨论", "pending_confirmation")])
    store.review(pid, "owner", change["change_set_id"], "reject", change["snapshot_hash"], "暂不纳入")
    context = discussion_context(store, pid)
    assert context["approval_state"]["approved_object_count"] == 0
    assert context["approval_state"]["pending_item_count"] == 0
    assert context["state"]["objects"] == []
    assert {"title": "导出讨论", "decision": "reject", "comment": "暂不纳入"} in context["review_feedback"]


def test_shared_progress_keeps_approved_objects_distinct_from_old_analysis(project):
    store, pid = project
    change = candidate(store, pid, [("requirement", "导出讨论", "pending_confirmation")])
    store.review(pid, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "通过")
    with store.read_connection() as db:
        snapshot = store._progress_snapshot(db, pid, "approval_check")
    snapshot["query"] = {"question": "为什么审批后还说没通过？"}
    snapshot["analysis"]["summary"] = "没有任何已批准的需求，全部需要重新审批。"
    context = progress_answer_context(snapshot)
    obj, = (source for ref, source in context["sources"].items() if ref.startswith("object:"))
    assert obj["approval_status"] == "approved" and obj["status"] == "pending_confirmation"
    assert snapshot["approved_objects"][0]["status"] == "pending_confirmation"
    assert "approval_status" not in snapshot["approved_objects"][0]
    analysis, = (source for ref, source in context["sources"].items() if ref.startswith("analysis:"))
    assert analysis["authority"] == "analysis_only" and "重新审批" in analysis["summary"]
