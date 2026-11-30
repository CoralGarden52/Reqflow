"""Agent work changes require explicit user execution or snapshot approval."""
import pytest

from reqflow.projects.collaboration_models import WorkItemInput
from reqflow.projects.models import ProjectError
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
