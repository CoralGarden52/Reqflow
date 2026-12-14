"""Feishu multi-member discussion -> isolated agents -> review -> durable state."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import auth, deps
from reqflow.gateway.channels.base import ChannelType, Message
from reqflow.gateway.channels.feishu import FeishuChannel
from reqflow.gateway.routes.projects import router
from reqflow.model.base import Model
from reqflow.model.message import Message as ModelMessage
from reqflow.model.response import ModelResponse
from reqflow.projects.governance import GovernanceRunner
from reqflow.projects.models import ProjectError, Proposal
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def store(tmp_path):
    return ProjectStore(tmp_path / "projects.sqlite3")


@pytest.fixture
def project(store):
    project = store.feishu_project("owner", "cli_test", "oc_group", "登录项目")
    pid = project["project_id"]
    for name, external in (("产品同学", "ou_product"), ("开发同学", "ou_dev"), ("测试同学", "ou_qa")):
        member = store.add_member(pid, "owner", {"display_name": name, "role": "member", "account_id": None})
        store.bind_identity(pid, "owner", member["member_id"], "cli_test", external)
    store.bind_identity(pid, "owner", project["members"][0]["member_id"], "cli_test", "ou_owner")
    return pid


def message(text, sender="ou_product", mid="om_1", chat="oc_group", mention=False):
    return Message(ChannelType.FEISHU, chat, sender, sender, text, mid, timestamp=1700000000,
                   metadata={"tenant_key": "cli_test", "chat_type": "group", "bot_mentioned": mention})


class FakeModel(Model):
    """Implements the production model response contract, without external requests."""
    instances = []

    @property
    def request_kwargs(self):
        return {}

    def __init__(self):
        super().__init__(id="governance-test-model")
        self.tools = None
        self.functions = {}
        self.run_tools = False
        self.instances.append(self)

    async def invoke(self, messages):
        raise NotImplementedError

    async def invoke_stream(self, messages):
        raise NotImplementedError

    async def response_stream(self, messages):
        response = await self.response(messages)
        messages.append(ModelMessage(role="assistant", content=response.content))
        yield ModelResponse(content=response.content, finish_reason="stop")

    async def response(self, messages):
        if "你是 ReqFlow 项目治理团队" not in messages[0].content:
            return SimpleNamespace(content='{"new":[],"update":[]}')
        if str(messages[-1].content).startswith("Write the session notes file"):
            return SimpleNamespace(content="Continue analyzing the current snapshot; preserve source references.")
        assert not self.tools
        assert not self.functions
        assert not self.run_tools
        content = next(m.content for m in reversed(messages) if m.role == "user")
        payload = None
        for offset, character in enumerate(content):
            if character != "{":
                continue
            try:
                candidate, _ = json.JSONDecoder().raw_decode(content[offset:])
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict) and "project_id" in candidate:
                payload = candidate
        assert payload is not None, content
        refs = [m["message_id"] for m in payload.get("messages", [])]
        if "discussion_summaries" in payload:
            grouped = {}
            for part in payload["discussion_summaries"]:
                for item in part["items"]:
                    if item["kind"] not in grouped:
                        grouped[item["kind"]] = item
                    else:
                        previous = grouped[item["kind"]]
                        previous["source_refs"] = list(dict.fromkeys(previous["source_refs"] + item["source_refs"]))
            items = list(grouped.values())
        elif "analyses" in payload:
            items = [item for part in payload["analyses"] for role in ("requirement", "dependency", "risk")
                     if part.get(role) is not None for item in part[role]["items"]]
        else:
            role = "risk" if "只提出 risk" in messages[0].content else (
                "dependency" if "只提出 dependency" in messages[0].content else "requirement")
            items = [{"kind": role, "after": {"title": {"requirement": "连续失败五次锁定账户",
                "dependency": "登录接口依赖风控服务", "risk": "锁定后的恢复流程待确认"}[role]},
                "reason": "成员讨论提出", "source_refs": refs}]
        return SimpleNamespace(content=json.dumps({"summary": "产品、开发、测试的意见已整理；锁定策略和恢复流程待审批。",
                                                    "items": items}, ensure_ascii=False))


async def drain(service):
    tasks = [*service._tasks.values(), *service._notifications]
    if tasks:
        await asyncio.gather(*tasks)


@pytest.mark.asyncio
async def test_three_members_full_flow_and_restart(store, project):
    manager = MagicMock(send=AsyncMock(return_value=True))
    service = ProjectService(store, manager, GovernanceRunner(store, FakeModel))
    for msg in [message("连续失败五次锁定账户"), message("接口需要接入风控服务", "ou_dev", "om_2"),
                message("补充恢复流程和边界测试", "ou_qa", "om_3")]:
        assert await service.handle(msg)
    assert store.collection(project, "owner", "runs") == []
    assert store.state(project, "owner")["objects"] == []
    trigger = message("/reqflow 整理大家的意见", "ou_owner", "om_4")
    await service.handle(trigger)
    await service.handle(trigger)
    await drain(service)
    runs = store.collection(project, "owner", "runs")
    assert len(runs) == 1
    assert runs[0]["status"] == "succeeded", runs[0]["error"]
    detail = store.get_run(project, "owner", runs[0]["run_id"])
    assert {call["role"] for call in detail["calls"]} == {"requirement", "dependency", "risk", "main"}
    assert all(call["status"] == "succeeded" for call in detail["calls"])
    context = json.loads(detail["context"])
    assert {m["sender_id"] for m in context["messages"]} == {"ou_owner", "ou_product", "ou_dev", "ou_qa"}
    assert len(store.inbox(project, "owner")["messages"]) == 4
    assert store.state(project, "owner")["version"] == 0
    change = store.collection(project, "owner", "change_sets")[0]
    assert change["status"] == "pending_review"
    result = store.review(project, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "确认")
    assert result["state_version"] == 1
    store.review(project, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "重投")
    reopened = ProjectStore(store.path)
    state = reopened.state(project, "owner")
    assert state["version"] == 1
    assert {o["kind"] for o in state["objects"]} == {"requirement", "dependency", "risk"}
    assert len(reopened.collection(project, "owner", "history")) == 3
    manager.send.assert_awaited_once()
    assert manager.send.call_args.kwargs["reply_to"] == "om_4"
    assert "尚未生效" in manager.send.call_args.args[2]


@pytest.mark.asyncio
async def test_removed_feishu_member_and_plain_at_text_cannot_start_agent(store, project):
    removed = store.add_member(project, "owner", {"display_name": "已停用", "role": "member", "account_id": None})
    store.bind_identity(project, "owner", removed["member_id"], "cli_test", "ou_stranger")
    store.remove_chat_member(project, "owner", removed["member_id"])
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    await service.handle(message("@ReqFlow 整理一下"))
    await service.handle(message("/reqflow 整理", "ou_stranger", "om_2"))
    await service.handle(message("另一个机器人被提及", "ou_product", "om_3"))
    await service.handle(message("/reqflowx 不是命令", mid="om_4"))
    assert len(store.inbox(project, "owner")["messages"]) == 4
    assert store.collection(project, "owner", "runs") == []
    assert store.inbox(project, "owner", unmapped=True)["messages"][0]["sender_id"] == "ou_stranger"


@pytest.mark.asyncio
async def test_failed_model_keeps_inbox_and_cursor_retryable(store, project):
    class FailingModel(FakeModel):
        async def response(self, messages):
            raise RuntimeError("provider unavailable")

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, FailingModel))
    await service.handle(message("/reqflow 整理", "ou_owner"))
    await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "failed"
    assert store.detail(project, "owner")["memory"] is None
    assert len(store.inbox(project, "owner")["messages"]) == 1
    service.runner = GovernanceRunner(store, FakeModel)
    service.retry(project, "owner", run["run_id"])
    await drain(service)
    assert store.get_run(project, "owner", run["run_id"])["status"] == "succeeded"
    assert len(store.collection(project, "owner", "change_sets")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("role", "invalid", "first_status"), [
    ("risk", '{"summary":"broken" "items":[]}', "partial"),
    ("risk", '{"summary":42}', "failed"),
    ("dependency", '{"summary":"wrong role","items":[{"kind":"task","after":{"title":"Build"},"reason":"requested","source_refs":["message"]}]}', "partial"),
    ("risk", '{"summary":"wrong role","items":[{"kind":"decision","after":{"title":"Choose"},"reason":"requested","source_refs":["message"]}]}', "partial"),
])
async def test_invalid_role_output_retries_only_affected_role(store, project, role, invalid, first_status):
    attempts = []

    class InvalidRoleModel(FakeModel):
        async def response(self, messages):
            if f"只提出 {role}" in messages[0].content:
                attempts.append(messages)
                if len(attempts) == 1:
                    return SimpleNamespace(content=invalid)
            return await super().response(messages)

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, InvalidRoleModel))
    await service.handle(message("/reqflow 整理", "ou_owner"))
    await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "succeeded", run["error"]
    calls = store.get_run(project, "owner", run["run_id"])["calls"]
    for other in {"requirement", "dependency", "risk", "main"} - {role}:
        assert len([call for call in calls if call["role"] == other]) == 1
    retried = [call for call in calls if call["role"] == role]
    assert [call["status"] for call in retried] == [first_status, "succeeded"]
    assert (retried[0]["output"] is not None) == (first_status == "partial")
    assert all(call["native_run_id"] for call in retried)
    assert len(attempts) == 2
    assert "output_correction" in next(m.content for m in reversed(attempts[1]) if m.role == "user")
    assert len(store.collection(project, "owner", "change_sets")) == 1
    assert store.state(project, "owner")["version"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["dependency", "risk"])
async def test_persistently_out_of_role_output_cannot_create_proposals(store, project, role):
    class InvalidRoleModel(FakeModel):
        async def response(self, messages):
            if f"只提出 {role}" in messages[0].content:
                return SimpleNamespace(content=json.dumps({"summary": "Wrong role.", "items": [{
                    "kind": "task", "after": {"title": "Build"}, "reason": "requested", "source_refs": ["message"]}]}))
            return await super().response(messages)

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, InvalidRoleModel))
    await service.handle(message("/reqflow 整理", "ou_owner"))
    await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "partial", run["error"]
    result = json.loads(run["result"])
    assert result["warnings"]
    assert all(item["kind"] != "task" for item in result["items"])
    assert store.detail(project, "owner")["memory"] is None
    calls = store.get_run(project, "owner", run["run_id"])["calls"]
    retried = [call for call in calls if call["role"] == role]
    assert len(retried) == 2
    assert all(call["status"] == "partial" and json.loads(call["output"])["summary"] == "Wrong role." for call in retried)
    assert all(json.loads(call["output"])["items"] == [] for call in retried)
    assert store.collection(project, "owner", "change_sets") == []
    assert store.state(project, "owner")["version"] == 0


@pytest.mark.asyncio
async def test_persistently_invalid_output_stops_after_one_retry(store, project):
    class InvalidModel(FakeModel):
        async def response(self, messages):
            return SimpleNamespace(content='{"summary":42,"items":[]}')

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, InvalidModel))
    await service.handle(message("/reqflow 整理", "ou_owner"))
    await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "failed"
    assert "自动重试" in run["error"]
    calls = store.get_run(project, "owner", run["run_id"])["calls"]
    assert len(calls) == 6
    assert {role: sum(call["role"] == role for call in calls)
            for role in ("requirement", "dependency", "risk")} == {"requirement": 2, "dependency": 2, "risk": 2}
    assert all(call["status"] == "failed" for call in calls)
    assert store.detail(project, "owner")["memory"] is None
    assert len(store.inbox(project, "owner")["messages"]) == 1
    assert store.collection(project, "owner", "change_sets") == []
    assert store.state(project, "owner")["version"] == 0


@pytest.mark.asyncio
async def test_wrapped_json_and_extra_model_metadata_do_not_require_retry(store, project):
    class WrappedModel(FakeModel):
        async def response(self, messages):
            response = await super().response(messages)
            if "你是 ReqFlow 项目治理团队" in messages[0].content:
                data = json.loads(response.content)
                data["confidence"] = 0.9
                for item in data["items"]:
                    item["explanation"] = "模型附加说明"
                    item["after"]["confidence"] = 0.8
                response.content = "分析如下：\n```json\n" + json.dumps(data) + "\n```\n请审阅。"
            return response

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, WrappedModel))
    await service.handle(message("/reqflow 整理", "ou_owner"))
    await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "succeeded", run["error"]
    assert len(store.get_run(project, "owner", run["run_id"])["calls"]) == 4
    assert len(store.collection(project, "owner", "change_sets")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_role", ["requirement", "dependency", "risk", "main"])
async def test_single_role_outage_retains_draft_and_retry_completes(store, project, failed_role):
    from reqflow.projects.governance import GovernanceAgent

    original = GovernanceAgent.analyze

    async def unavailable(agent, context):
        if agent.role == failed_role:
            raise asyncio.TimeoutError("injected model timeout")
        return await original(agent, context)

    manager = MagicMock(send=AsyncMock(return_value=True))
    service = ProjectService(store, manager, GovernanceRunner(store, FakeModel))
    with patch.object(GovernanceAgent, "analyze", unavailable):
        await service.handle(message("/reqflow 整理", "ou_owner"))
        await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "partial", run["error"]
    result = json.loads(run["result"])
    assert result["summary"] and result["items"] and result["warnings"]
    assert result["change_set_id"] is None
    assert store.collection(project, "owner", "change_sets") == []
    assert store.detail(project, "owner")["memory"] is None
    assert store.state(project, "owner")["version"] == 0
    assert "部分完成" in manager.send.call_args.args[2]
    reopened = ProjectStore(store.path)
    assert reopened.get_run(project, "owner", run["run_id"])["status"] == "partial"
    service.retry(project, "owner", run["run_id"])
    await drain(service)
    completed = store.get_run(project, "owner", run["run_id"])
    assert completed["status"] == "succeeded", completed["error"]
    assert completed["attempt"] == 2
    assert len(store.collection(project, "owner", "change_sets")) == 1
    assert store.detail(project, "owner")["memory"]["cursor"] == 1


@pytest.mark.asyncio
async def test_malformed_item_does_not_discard_other_valid_items(store, project):
    class MixedModel(FakeModel):
        async def response(self, messages):
            response = await super().response(messages)
            if "只提出 risk" in messages[0].content:
                data = json.loads(response.content)
                data["items"].append({"kind": "risk", "reason": "缺少标题和来源"})
                response.content = json.dumps(data)
            return response

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, MixedModel))
    await service.handle(message("/reqflow 整理", "ou_owner"))
    await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "partial", run["error"]
    result = json.loads(run["result"])
    assert {item["kind"] for item in result["items"]} == {"requirement", "dependency", "risk"}
    assert result["warnings"]
    risk_calls = [call for call in store.get_run(project, "owner", run["run_id"])["calls"] if call["role"] == "risk"]
    assert len(risk_calls) == 2
    assert all(call["status"] == "partial" and len(json.loads(call["output"])["items"]) == 1 for call in risk_calls)


@pytest.mark.asyncio
async def test_permission_error_cannot_be_treated_as_a_partial_result(store, project):
    from reqflow.projects.governance import GovernanceAgent

    original = GovernanceAgent.analyze

    async def revoked(agent, context):
        if agent.role == "risk":
            raise ProjectError("当前项目访问权限已撤销", 403)
        return await original(agent, context)

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, FakeModel))
    with patch.object(GovernanceAgent, "analyze", revoked):
        await service.handle(message("/reqflow 整理", "ou_owner"))
        await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "failed" and "权限已撤销" in run["error"]
    assert run["result"] is None
    assert store.detail(project, "owner")["memory"] is None
    assert store.collection(project, "owner", "change_sets") == []


@pytest.mark.asyncio
async def test_failed_later_batch_retains_prior_batch_without_advancing_cursor(store, project):
    from reqflow.projects.governance import GovernanceAgent

    original = GovernanceAgent.analyze

    async def fail_second_batch(agent, context):
        if context.get("batch") == 2:
            raise json.JSONDecodeError("injected invalid output", "bad", 0)
        return await original(agent, context)

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, FakeModel))
    await service.handle(message("第一批需求" * 1400, "ou_product", "first-batch"))
    with patch.object(GovernanceAgent, "analyze", fail_second_batch):
        await service.handle(message("/reqflow 整理" + "第二批需求" * 1400, "ou_owner", "second-batch"))
        await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "partial", run["error"]
    result = json.loads(run["result"])
    assert result["summary"] and result["items"]
    assert any("第 2 批" in warning for warning in result["warnings"])
    assert store.detail(project, "owner")["memory"] is None
    assert len(store.inbox(project, "owner")["messages"]) == 2


@pytest.mark.asyncio
async def test_partial_draft_cannot_bypass_source_validation(store, project):
    store.ingest(message("需要登录锁定"), "")
    run = store.enqueue(project, "owner", "整理", "unsafe-partial")
    context = store.begin_run(run["run_id"])
    context["analysis_warnings"] = ["风险分析未完成"]
    proposal = Proposal(summary="有效摘要", items=[{"kind": "requirement", "after": {"title": "登录锁定"},
                        "reason": "讨论提出", "source_refs": ["another-project-message"]}])
    with pytest.raises(ProjectError, match="不在本次上下文"):
        store.save_result(run["run_id"], context, proposal)
    saved = store.get_run(project, "owner", run["run_id"])
    assert saved["status"] == "running" and saved["result"] is None
    assert store.detail(project, "owner")["memory"] is None


def test_partial_delivery_can_be_recovered_but_cannot_be_retried_after_analysis_retry(store, project):
    store.ingest(message("/reqflow 整理", "ou_owner"), "command")
    run = store.collection(project, "owner", "runs")[0]
    context = store.begin_run(run["run_id"])
    context["analysis_warnings"] = ["风险分析未完成"]
    store.save_result(run["run_id"], context, Proposal(summary="已保留需求分析草稿。"))
    reopened = ProjectStore(store.path)
    with reopened.connection() as db:
        db.execute("DELETE FROM project_outbox WHERE run_id=?", (run["run_id"],))
    reopened.recover()
    delivery = reopened.outbox(project, "owner")[0]
    with reopened.read_connection() as db:
        body = db.execute("SELECT body FROM project_outbox WHERE outbox_id=?", (delivery["outbox_id"],)).fetchone()[0]
    assert "部分完成" in body and "游标未推进" in body
    reopened.requeue_run_reply(project, "owner", run["run_id"])
    assert len(reopened.outbox(project, "owner")) == 1
    reopened.retry(project, "owner", run["run_id"])
    assert reopened.outbox(project, "owner")[0]["status"] == "cancelled"
    with reopened.connection() as db:
        db.execute("UPDATE project_outbox SET status='dead' WHERE outbox_id=?", (delivery["outbox_id"],))
    with pytest.raises(ProjectError, match="已经重试"):
        reopened.retry_delivery(project, "owner", delivery["outbox_id"])


@pytest.mark.asyncio
async def test_knowledge_format_failure_retains_discussion_but_not_unvalidated_evidence(store, project, tmp_path):
    from reqflow.projects.knowledge_reader import ProjectKnowledgeReader
    from reqflow.projects.model_output import ModelOutputError

    store.bind_workspace(project, "owner", str(tmp_path))
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, FakeModel))
    with patch.object(ProjectKnowledgeReader, "retrieve", AsyncMock(side_effect=ModelOutputError("bad references"))):
        await service.handle(message("/reqflow 整理", "ou_owner"))
        await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "partial", run["error"]
    context = json.loads(store.get_run(project, "owner", run["run_id"])["context"])
    assert "knowledge_evidence" not in context
    assert "knowledge_unavailable" in context
    assert json.loads(run["result"])["summary"]
    assert store.detail(project, "owner")["memory"] is None


@pytest.mark.asyncio
async def test_role_correction_shares_the_initial_time_budget(store, project):
    from reqflow.projects.governance import GovernanceAgent

    store.ingest(message("需要登录锁定"), "")
    run = store.enqueue(project, "owner", "整理", "role-deadline")
    context = store.begin_run(run["run_id"])
    budgets = []

    async def analyze(agent, part):
        budgets.append(agent.timeout)
        await asyncio.sleep(0.01)
        if len(budgets) == 1:
            raise json.JSONDecodeError("bad output", "bad", 0)
        return Proposal(summary="已修正格式。")

    warnings = []
    with patch.object(GovernanceAgent, "analyze", analyze):
        result = await GovernanceRunner(store, FakeModel, timeout=30).call(run["run_id"], "requirement", context, warnings)
    assert result["summary"] == "已修正格式。" and not warnings
    assert len(budgets) == 2 and 0 < budgets[1] < budgets[0] <= 35


@pytest.mark.asyncio
async def test_cancelled_analysis_remains_recoverable_without_saving_a_partial_result(store, project):
    from reqflow.projects.governance import GovernanceAgent

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, FakeModel))
    with patch.object(GovernanceAgent, "analyze", AsyncMock(side_effect=asyncio.CancelledError)):
        await service.handle(message("/reqflow 整理", "ou_owner"))
        with pytest.raises(asyncio.CancelledError):
            await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "queued" and run["result"] is None
    assert store.detail(project, "owner")["memory"] is None
    assert store.collection(project, "owner", "change_sets") == []


@pytest.mark.asyncio
async def test_governance_openai_model_uses_json_mode():
    from reqflow.model.openai import OpenAIChat
    from reqflow.projects.governance import GovernanceAgent
    from reqflow.subagents.runtime import SubagentRegistry

    model = OpenAIChat(id="deepseek-chat", api_key="test-key")

    async def spawn(parent, **kwargs):
        child_model = SubagentRegistry._clone_parent_model(kwargs["model_override"])
        assert child_model.request_kwargs["response_format"] == {"type": "json_object"}
        assert not child_model.use_structured_outputs
        return {"status": "completed", "content": '{"summary":"valid","items":[]}'}

    with patch.object(SubagentRegistry, "spawn", side_effect=spawn):
        result = await GovernanceAgent("requirement", lambda: model).analyze({"project_id": "test", "request": "整理需求"})
    assert result.summary == "valid"


@pytest.mark.asyncio
async def test_messages_during_run_wait_for_next_cutoff(store, project):
    entered, proceed = asyncio.Event(), asyncio.Event()

    class PausingRunner:
        async def analyze(self, run_id, context):
            entered.set()
            await proceed.wait()
            return Proposal(summary="本次消息已整理")

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), PausingRunner())
    await service.handle(message("/reqflow 整理", "ou_owner"))
    await entered.wait()
    await service.handle(message("运行期间补充的新需求", "ou_dev", "om_later"))
    proceed.set()
    await drain(service)
    memory = store.detail(project, "owner")["memory"]
    assert memory["cursor"] == 1
    run = store.enqueue(project, "owner", "继续整理", "next")
    assert [m["content"] for m in store.begin_run(run["run_id"])["messages"]] == ["运行期间补充的新需求"]


def test_feishu_groups_route_to_independent_contexts(store, project):
    other = store.feishu_project("other", "cli_test", "oc_other")["project_id"]
    assert store.feishu_project("owner", "cli_test", "oc_group")["project_id"] == project
    assert store.detail(project, "owner")["external_chat"]["channel_id"] == "oc_group"
    assert other != project
    with pytest.raises(ProjectError):
        store.state(project, "other")


def create_proposal(store, project, key="test"):
    store.ingest(message("需要登录锁定", mid=key), "")
    run = store.enqueue(project, "owner", "整理", key)
    context = store.begin_run(run["run_id"])
    proposal = Proposal.model_validate({"summary": "待确认", "items": [{"kind": "requirement",
        "after": {"title": "登录锁定"}, "reason": "讨论提出", "source_refs": [context["messages"][0]["message_id"]]}]})
    result = store.save_result(run["run_id"], context, proposal)
    return next(c for c in store.collection(project, "owner", "change_sets") if c["change_set_id"] == result["change_set_id"])


def test_only_project_manager_can_approve_and_stale_proposals_rejected(store, project):
    store.add_member(project, "owner", {"display_name": "只读成员", "role": "member", "account_id": "viewer"})
    first = create_proposal(store, project)
    second = create_proposal(store, project, "second")
    with pytest.raises(ProjectError):
        store.review(project, "viewer", first["change_set_id"], "approve", first["snapshot_hash"], "")
    with pytest.raises(ProjectError):
        store.review(project, "outsider", first["change_set_id"], "approve", first["snapshot_hash"], "")
    with pytest.raises(ProjectError):
        store.review(project, "owner", first["change_set_id"], "approve", "0" * 64, "")
    store.review(project, "owner", first["change_set_id"], "approve", first["snapshot_hash"], "")
    with pytest.raises(ProjectError, match="过期"):
        store.review(project, "owner", second["change_set_id"], "approve", second["snapshot_hash"], "")
    assert store.state(project, "owner")["version"] == 1


def test_agent_cannot_forge_source_or_write_files(store, project):
    store.ingest(message("真实讨论"), "")
    run = store.enqueue(project, "owner", "整理", "once")
    context = store.begin_run(run["run_id"])
    bad = {"summary": "伪造", "items": [{"kind": "requirement", "after": {"title": "伪造"},
           "reason": "伪造", "source_refs": ["msg_outside_project"]}]}
    with pytest.raises(ProjectError, match="引用"):
        store.save_result(run["run_id"], context, Proposal.model_validate(bad))
    with pytest.raises(ValueError):
        Proposal.model_validate({"summary": "写文件", "file_patches": [{"path": "../../etc"}]})
    assert store.state(project, "owner")["objects"] == []
    assert store.detail(project, "owner")["memory"] is None


@pytest.mark.asyncio
async def test_project_group_does_not_reach_personal_agent_or_terminal(store, project, monkeypatch):
    from reqflow.gateway.main import _handle_channel_message

    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)))
    bridge = MagicMock(handle=AsyncMock())
    monkeypatch.setattr(deps, "project_service", service)
    monkeypatch.setattr(deps, "peer_bridge", bridge)
    await _handle_channel_message(message("@list 不是给终端的指令"))
    await _handle_channel_message(message("未绑定群里的普通消息", chat="oc_unbound"))
    bridge.handle.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_project_service_does_not_acknowledge_group_messages(monkeypatch):
    from reqflow.gateway.main import _handle_channel_message

    monkeypatch.setattr(deps, "project_service", None)
    with pytest.raises(RuntimeError, match="not acknowledged"):
        await _handle_channel_message(message("数据库还未就绪"))


def event(text="普通讨论", mention_id=None, user="ou_product", message_type="text"):
    mentions = [SimpleNamespace(key="@_user_1", name="ReqFlow", id=SimpleNamespace(open_id=mention_id))] if mention_id else []
    msg = SimpleNamespace(chat_type="group", chat_id="oc_group", message_id="om_event", message_type=message_type,
                          content=json.dumps({"text": text}), mentions=mentions, create_time="1700000000000")
    sender = SimpleNamespace(sender_type="user", sender_id=SimpleNamespace(open_id=user, user_id=None), tenant_key="tenant")
    return SimpleNamespace(event=SimpleNamespace(message=msg, sender=sender))


@pytest.mark.asyncio
async def test_feishu_native_mentions_open_id_allowlists_and_metadata():
    channel = FeishuChannel(app_id="cli_test", allowed_users=["ou_owner"], allowed_groups=["oc_group"])
    channel.bot_open_id = "ou_bot"
    channel._main_loop = asyncio.get_running_loop()
    handler = AsyncMock()
    channel.set_handler(handler)
    await asyncio.to_thread(channel._on_message, event("@_user_1 整理", "ou_bot"))
    msg = handler.call_args.args[0]
    assert msg.sender_id == "ou_product"
    assert msg.metadata["bot_mentioned"]
    assert not msg.metadata["trigger_allowed"]
    assert msg.metadata["tenant_key"] == "cli_test"
    assert msg.timestamp == 1700000000
    await asyncio.to_thread(channel._on_message, event("@_user_1 整理", "ou_other_bot", "ou_owner"))
    assert not handler.call_args.args[0].metadata["bot_mentioned"]
    handler.reset_mock()
    channel.allowed_groups = ["oc_other"]
    await asyncio.to_thread(channel._on_message, event())
    handler.assert_not_awaited()


def test_rich_text_preserves_member_content():
    assert FeishuChannel._message_text("post", {"zh_cn": {"title": "需求补充", "content": [[
        {"tag": "text", "text": "锁定30分钟"}, {"tag": "a", "text": "参考文档"}]]}}) == "需求补充\n锁定30分钟参考文档"


@pytest.fixture
def client(store, monkeypatch):
    service = ProjectService(store, MagicMock())
    monkeypatch.setattr(deps, "project_service", service)
    app = FastAPI()
    app.middleware("http")(auth.token_middleware)

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, exc.status)

    app.include_router(router)
    return TestClient(app)


def test_api_project_membership_validation_and_csrf_gate(client, store, monkeypatch):
    created = client.post("/api/projects", json={"name": "飞书项目"})
    assert created.status_code == 201
    pid = created.json()["project_id"]
    assert client.get(f"/api/projects/{pid}/state").json() == {"version": 0, "objects": []}
    assert client.post("/api/projects", json={"name": "   "}).status_code == 422
    other = store.create_project("other_account", "隔离项目")["project_id"]
    assert client.get(f"/api/projects/{other}").status_code == 403
    monkeypatch.setenv("GATEWAY_AUTH", "true")
    assert client.get(f"/api/projects/{pid}/inbox").status_code == 401


def test_communication_apis_enforce_membership_and_bilateral_management(client, store, monkeypatch):
    import reqflow.gateway.routes.projects as routes

    monkeypatch.setattr(routes, "account", lambda request: request.headers.get("x-test-account", "alice"))
    a = store.create_project("alice", "接口项目")["project_id"]
    b = store.create_project("bob", "客户端项目")["project_id"]
    store.add_member(a, "alice", {"display_name": "普通成员", "role": "member", "account_id": "reader"})
    paths = ["events", "outbox", "connections", "progress"]
    for path in paths:
        assert client.get(f"/api/projects/{b}/{path}").status_code == 403
        assert client.get(f"/api/projects/{a}/{path}", headers={"x-test-account": "reader"}).status_code == 200
    body = {"target_project_id": b}
    assert client.post(f"/api/projects/{a}/connections", json=body, headers={"x-test-account": "reader"}).status_code == 403
    response = client.post(f"/api/projects/{a}/connections", json=body)
    assert response.status_code == 201
    cid = response.json()["connection_id"]
    review_path = f"/api/projects/{b}/connections/{cid}/review"
    assert client.post(f"/api/projects/{a}/connections/{cid}/review", json={"decision": "accept"}).status_code == 403
    assert client.post(review_path, json={"decision": "accept"}).status_code == 403
    bob = {"x-test-account": "bob"}
    assert client.post(review_path, json={"decision": "accept"}, headers=bob).json()["status"] == "active"
    assert client.post(f"/api/projects/{a}/progress", json={"summary": "成员报告", "idempotency_key": "report"},
                       headers={"x-test-account": "reader"}).status_code == 202
    assert client.post(f"/api/projects/{a}/progress", json={"summary": " ", "idempotency_key": "bad"}).status_code == 422
    assert client.get(f"/api/projects/{a}/events?limit=201").status_code == 422
    assert client.post(f"/api/projects/{a}/outbox/unknown/retry", headers={"x-test-account": "reader"}).status_code == 403
    assert client.delete(f"/api/projects/{a}/connections/{cid}", headers={"x-test-account": "reader"}).status_code == 403
    assert client.delete(f"/api/projects/{b}/connections/{cid}", headers=bob).json()["status"] == "revoked"


def test_running_read_only_work_is_requeued_after_restart(store, project):
    store.ingest(message("/reqflow 整理", "ou_owner"), "command")
    run = store.collection(project, "owner", "runs")[0]
    store.begin_run(run["run_id"])
    reopened = ProjectStore(store.path)
    assert reopened.recover()[0]["run_id"] == run["run_id"]
    assert reopened.get_run(project, "owner", run["run_id"])["status"] == "queued"
    assert reopened.retry(project, "owner", run["run_id"])["status"] == "queued"


@pytest.mark.asyncio
async def test_long_discussion_is_chunked_and_merged_without_losing_messages(store, project):
    service = ProjectService(store, MagicMock(send=AsyncMock(return_value=True)), GovernanceRunner(store, FakeModel))
    for index in range(21):
        await service.handle(message(f"第{index}位成员的讨论：" + "补充验收" * 1800, mid=f"om_long_{index}"))
    await service.handle(message("/reqflow 整理全部讨论", "ou_owner", "om_trigger"))
    await drain(service)
    run = store.collection(project, "owner", "runs")[0]
    assert run["status"] == "succeeded", run["error"]
    trace = store.get_run(project, "owner", run["run_id"])
    assert len(trace["calls"]) > 4
    inbox_ids = {m["message_id"] for m in store.inbox(project, "owner")["messages"]}
    snapshot = json.loads(store.collection(project, "owner", "change_sets")[0]["snapshot"])
    assert {ref for item in snapshot["items"] for ref in item["source_refs"]} == inbox_ids
    assert store.detail(project, "owner")["memory"]["cursor"] == 22


def test_retry_of_old_run_cannot_overwrite_newer_discussion_memory(store, project):
    store.ingest(message("较早讨论"), "")
    old = store.enqueue(project, "owner", "先整理", "old")
    store.begin_run(old["run_id"])
    store.fail_run(old["run_id"], "暂时失败")
    store.ingest(message("较新讨论", mid="om_new"), "")
    new = store.enqueue(project, "owner", "新整理", "new")
    new_context = store.begin_run(new["run_id"])
    store.save_result(new["run_id"], new_context, Proposal(summary="较新的记忆"))
    store.retry(project, "owner", old["run_id"])
    old_context = store.begin_run(old["run_id"])
    assert [m["content"] for m in old_context["messages"]] == ["较早讨论"]
    assert old_context["memory"] is None
    store.save_result(old["run_id"], old_context, Proposal(summary="较早的记忆"))
    memory = store.detail(project, "owner")["memory"]
    assert memory["cursor"] == 2
    assert memory["summary"] == "较新的记忆"


def test_inbox_source_lookup_and_identity_mapping_are_idempotent(store, project):
    store.ingest(message("可定位的消息"), "")
    row = store.inbox(project, "owner")["messages"][0]
    assert store.inbox(project, "owner", search=row["message_id"])["messages"][0]["content"] == "可定位的消息"
    assert store.inbox(project, "owner", search="ou_product")["messages"][0]["message_id"] == row["message_id"]
    owner = store.detail(project, "owner")["members"][0]
    store.bind_identity(project, "owner", owner["member_id"], "cli_test", "ou_owner")
    store.bind_identity(project, "owner", owner["member_id"], "cli_test", "ou_owner")


@pytest.mark.asyncio
async def test_new_feishu_group_automatically_provisions_its_own_context(store):
    manager = MagicMock(send=AsyncMock(return_value=True))
    service = ProjectService(store, manager, GovernanceRunner(store, FakeModel))
    await service.handle(message("普通讨论", chat="oc_new"))
    pid = store.find_feishu_project("cli_test", "oc_new")["project_id"]
    assert store.collection(pid, "default", "runs") == []
    manager.send.assert_not_awaited()
    await service.handle(message("@_user_1 整理", chat="oc_new", mid="om_at", mention=True))
    await drain(service)
    manager.send.assert_awaited_once()
    assert manager.send.call_args.args[1] == "oc_new"
    assert store.collection(pid, "default", "runs")[0]["status"] == "succeeded"
    assert store.list_projects("default", "reqflow") == []
    assert len(store.inbox(pid, "default")["messages"]) == 2
    assert not service._tasks


@pytest.mark.asyncio
async def test_sdk_callback_propagates_durable_ingest_failures():
    channel = FeishuChannel(app_id="cli_test", allowed_users=[], allowed_groups=[])
    channel._main_loop = asyncio.get_running_loop()
    channel.set_handler(AsyncMock(side_effect=RuntimeError("database unavailable")))
    with pytest.raises(RuntimeError, match="database unavailable"):
        await asyncio.to_thread(channel._on_message, event())


@pytest.mark.asyncio
async def test_real_lark_sdk_reply_builder_targets_original_message():
    from reqflow.gateway.channels import feishu

    await asyncio.to_thread(feishu._ensure_lark_sdk)
    channel = FeishuChannel(app_id="cli_test", allowed_users=[], allowed_groups=[])
    client = MagicMock()
    client.im.v1.message.reply.return_value.success.return_value = True
    channel._client = client
    assert await channel.send("oc_group", "整理完成" * 1500, reply_to="om_original")
    assert client.im.v1.message.reply.call_count == 2
    for call in client.im.v1.message.reply.call_args_list:
        request = call.args[0]
        assert request.paths["message_id"] == "om_original"
        assert json.loads(request.body.content)["text"]
    client.im.v1.message.create.assert_not_called()


def test_update_and_delete_apply_only_approved_snapshots(store, project):
    change = create_proposal(store, project)
    store.review(project, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "")
    target = store.state(project, "owner")["objects"][0]["object_id"]
    for index, operation in enumerate(("update", "delete")):
        run = store.enqueue(project, "owner", operation, f"mutate-{index}")
        context = store.begin_run(run["run_id"])
        item = {"kind": "requirement", "operation": operation, "target_ref": target,
                "after": {"title": "更新后的登录锁定"} if operation == "update" else None,
                "reason": "已确认变更范围", "source_refs": [context["messages"][0]["message_id"]]}
        result = store.save_result(run["run_id"], context, Proposal.model_validate({"summary": "待审批", "items": [item]}))
        proposal = next(c for c in store.collection(project, "owner", "change_sets") if c["change_set_id"] == result["change_set_id"])
        assert len(store.state(project, "owner")["objects"]) == 1
        store.review(project, "owner", proposal["change_set_id"], "approve", proposal["snapshot_hash"], "")
    assert store.state(project, "owner") == {"version": 3, "objects": []}
    assert len(store.collection(project, "owner", "history")) == 3


def test_unconfirmed_group_reply_is_visible_after_restart(store, project):
    store.ingest(message("/reqflow 整理", "ou_owner"), "command")
    run = store.collection(project, "owner", "runs")[0]
    context = store.begin_run(run["run_id"])
    store.save_result(run["run_id"], context, Proposal(summary="分析已保存，回复还未确认"))
    reopened = ProjectStore(store.path)
    reopened.recover()
    saved = reopened.get_run(project, "owner", run["run_id"])
    assert saved["status"] == "succeeded"
    assert saved["delivery_status"] == "pending"
    assert reopened.outbox(project, "owner")[0]["status"] == "pending"
