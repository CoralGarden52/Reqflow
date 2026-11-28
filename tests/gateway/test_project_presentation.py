"""Human-facing replies keep evidence in storage instead of displaying its keys."""
import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from reqflow.projects.models import Proposal
from reqflow.projects.presentation import public_text, render_result
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore

MESSAGE = "msg_aaead124814545beb0b45a06608bd877"
WIKI = "wiki:wiki_5ba631380919411eae2ad36c54f1ccbc:3"
CHANGE = "cs_dc41ba961f6c430dae1dc89231d7c448"


def test_result_uses_business_labels_and_keeps_structured_evidence():
    proposal = Proposal(summary=f"需要补充实现证据（{MESSAGE}）。", items=[{
        "kind": "dependency", "after": {"title": "缺少仓库和演示环境"},
        "reason": "尚未提供实现证据", "source_refs": [MESSAGE, WIKI],
    }])
    before = copy.deepcopy(proposal.model_dump())
    result = {"summary": proposal.summary, "change_set_id": CHANGE, "change_set_status": "pending_review"}
    text = render_result({"messages": [{"message_id": MESSAGE}]}, proposal, result)
    assert "需要补充实现证据。" in text
    assert "• 依赖：缺少仓库和演示环境" in text
    assert "待审批" in text
    for value in (MESSAGE, WIKI, CHANGE, "[dependency/create]", "来源：", "提案："):
        assert value not in text
    assert proposal.model_dump() == before
    assert result["change_set_id"] == CHANGE


def test_deleted_object_is_named_instead_of_showing_its_target_reference():
    target = "requirement_d581f7ff25be4602b6469996ef85bc76"
    proposal = Proposal(summary="移除已取消的功能。", items=[{
        "kind": "requirement", "operation": "delete", "target_ref": target,
        "reason": "已明确取消", "source_refs": [MESSAGE],
    }])
    context = {"messages": [], "state": {"objects": [{"object_id": target, "content": {"title": "短信登录"}}]}}
    text = render_result(context, proposal, {"summary": proposal.summary, "change_set_status": "stale"})
    assert "删除需求：短信登录" in text
    assert "提案已过期" in text
    assert target not in text


@pytest.mark.parametrize(("raw", "expected"), [
    ("ReqFlow 提案 cs_45839635d59049ef9d49a1e5cefb9e30 已由 default 批准，正式状态已更新。", "ReqFlow 提案已由 default 批准，正式状态已更新。"),
    (f"已整理。\n来源：{MESSAGE}, {WIKI}\n提案：{CHANGE}", "已整理。"),
    (f"已确定登录范围（{MESSAGE}，Owner，seq 1）。", "已确定登录范围。"),
    ("`requirement_d581f7ff25be4602b6469996ef85bc76`\n**来源：** msg_27d56045ce…", ""),
    (f"已整理。\n- **source_refs**: [{MESSAGE}]\n**change_set_id**：{CHANGE}\n\n- 等待确认负责人。", "已整理。\n\n- 等待确认负责人。"),
    ("• [requirement/update] 补充验收条件\n• [risk/delete] 解除阻塞", "• 更新需求： 补充验收条件\n• 删除风险： 解除阻塞"),
    ("登录失败 5 次后锁定 30 分钟；实现见 `src/login.py`，使用 OAuth 2.0。", "登录失败 5 次后锁定 30 分钟；实现见 `src/login.py`，使用 OAuth 2.0。"),
    ("```python\nuser_id = account.id\n```\n\n---", "```python\nuser_id = account.id\n```\n\n---"),
])
def test_public_text_removes_metadata_without_removing_business_content(raw, expected):
    assert public_text(raw) == expected
    assert public_text(expected) == expected


@pytest.mark.asyncio
async def test_notifications_and_legacy_retries_hide_ids_but_keep_stored_evidence(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    project = store.feishu_project("owner", "cli_test", "oc_group", "测试项目")
    pid = project["project_id"]
    store.bind_identity(pid, "owner", project["members"][0]["member_id"], "cli_test", "ou_owner")
    store.ingest(SimpleNamespace(metadata={"tenant_key": "cli_test"}, channel_id="oc_group",
        message_id="om_trigger", sender_id="ou_owner", sender_name="负责人", content="整理需求",
        timestamp=1700000000), "command")
    run = store.collection(pid, "owner", "runs")[0]
    context = store.begin_run(run["run_id"])
    ref = context["messages"][0]["message_id"]
    proposal = Proposal(summary=f"需要提供代码仓库。\n来源：{ref}", items=[{
        "kind": "task", "after": {"title": "提供代码仓库"}, "reason": "需要核验实现",
        "source_refs": [ref],
    }])
    store.save_result(run["run_id"], context, proposal)
    change = store.collection(pid, "owner", "change_sets")[0]
    store.review(pid, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "确认")
    assert json.loads(change["snapshot"])["items"][0]["source_refs"] == [ref]
    assert store.state(pid, "owner")["objects"][0]["source_refs"] == [ref]
    with store.connection() as db:
        bodies = [item[0] for item in db.execute("SELECT body FROM project_outbox WHERE project_id=?", (pid,))]
    assert all(ref not in body and change["change_set_id"] not in body for body in bodies)
    # A pending reply written by the old version is cleaned at delivery, too.
    with store.connection() as db:
        db.execute("UPDATE project_outbox SET body=body || ?", (f"\n来源：{ref}\n提案：{change['change_set_id']}",))
    manager = MagicMock(send=AsyncMock(return_value=True))
    service = ProjectService(store, manager)
    await service.flush_outbox()
    assert manager.send.await_count == 2
    for call in manager.send.await_args_list:
        assert ref not in call.args[2]
        assert change["change_set_id"] not in call.args[2]
        assert "来源：" not in call.args[2]
    assert {"message_received", "run_succeeded", "review_completed"} <= {
        event["kind"] for event in store.events(pid, "owner")["events"]}
