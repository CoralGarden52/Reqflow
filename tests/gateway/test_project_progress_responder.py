"""The production Agent/model path summarizes bounded project evidence only."""
import asyncio
import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from reqflow.model.message import Message
from reqflow.model.openai import OpenAIChat
from reqflow.model.response import ModelResponse
from reqflow.projects.models import ProjectError
from reqflow.projects.progress_responder import ProjectProgressResponder


class SummaryModel(OpenAIChat):
    def __init__(self, content):
        super().__init__(id="gpt-4o", api_key="local-test-only", context_window=128000)
        self.result = content
        self.requests = []
        self.closed = False

    async def response(self, messages):
        self.requests.append(copy.deepcopy(messages))
        assert not self.tools and not self.functions and not self.run_tools
        return ModelResponse(content=self.result)

    async def response_stream(self, messages):
        response = await self.response(messages)
        messages.append(Message(role="assistant", content=response.content))
        yield response

    async def close_client(self):
        self.closed = True


@pytest.fixture
def context():
    return {"project_id": "target-project", "request": "接口项目目前进度如何？",
            "generated_at": 1796137800,
            "sources": {"project": {"name": "接口项目", "state_version": 0},
                        "work:task-1": {"title": "接口联调", "status": "blocked"},
                        "member_report": {"summary": "等待测试环境", "authority": "unapproved_member_report"}}}


@pytest.mark.asyncio
async def test_native_agent_summarizes_evidence_with_live_provider_contract(context):
    answer = {"summary": "接口联调受阻，成员报告称仍在等待测试环境，尚未审批。",
              "source_refs": ["work:task-1", "member_report"]}
    model = SummaryModel(json.dumps(answer, ensure_ascii=False))
    result = await ProjectProgressResponder(model_factory=lambda: model).summarize(context)
    assert result == answer
    assert len(model.requests) == 1 and model.closed
    system = model.requests[0][0].content
    assert "只读进度答复" in system and "不能编造" in system
    task = next(message.content for message in model.requests[0] if message.role == "user")
    assert "接口联调" in task and "等待测试环境" in task
    assert model.response_format == {"type": "json_object"}


@pytest.mark.asyncio
@pytest.mark.parametrize("content,error", [
    ("not json", json.JSONDecodeError),
    ('{"summary":"伪造依据","source_refs":["other-project"]}', ProjectError),
    ("", ProjectError),
])
async def test_invalid_model_output_fails_and_closes_client(context, content, error):
    model = SummaryModel(content)
    with pytest.raises(error):
        await ProjectProgressResponder(model_factory=lambda: model).summarize(context)
    assert model.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("large", [False, True])
async def test_no_history_memory_or_mutating_tools_are_available(context, monkeypatch, large):
    captured = {}
    model = SimpleNamespace(id="test", context_window=1200 if large else 128000, close_client=AsyncMock())
    if large:
        context["sources"]["member_report"]["summary"] *= 5000

    def agent(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(
            content='{"summary":"记录不足以确认完成","source_refs":["project"]}', break_reason=None)))

    monkeypatch.setattr("reqflow.agent.Agent", agent)
    await ProjectProgressResponder(model_factory=lambda: model).summarize(context)
    assert captured["user_id"] == "target-project"
    assert not captured["enable_session_log"] and not captured["enable_long_term_memory"]
    assert not captured["add_history_to_context"]
    tools = captured["tool_config"]
    assert not tools.include_session_search and not tools.include_memory_tools and not tools.auto_load_mcp
    if large:
        tool, = captured["tools"]
        evidence = json.loads(tool.read_governance_context("sources", limit=100))
        assert evidence["total"] > 100 and evidence["next_offset"] == 100
        with pytest.raises(ValueError):
            tool.read_governance_context("other-project")
    else:
        assert captured["tools"] == []
    model.close_client.assert_awaited_once()


@pytest.mark.asyncio
async def test_model_timeout_propagates_for_durable_retry_and_closes_client(context, monkeypatch):
    model = SimpleNamespace(id="test", context_window=128000, close_client=AsyncMock())
    monkeypatch.setattr("reqflow.agent.Agent", lambda **kwargs: SimpleNamespace(
        run=AsyncMock(side_effect=asyncio.TimeoutError("summary timeout"))))
    with pytest.raises(asyncio.TimeoutError):
        await ProjectProgressResponder(model_factory=lambda: model).summarize(context)
    model.close_client.assert_awaited_once()


@pytest.mark.asyncio
async def test_wrapped_json_is_recovered_without_a_second_model_call(context):
    answer = {"summary": "接口联调受阻，等待测试环境。", "source_refs": ["work:task-1", "member_report"]}
    model = SummaryModel("以下为总结：\n```json\n" + json.dumps(answer) + "\n```\n以上。")
    result = await ProjectProgressResponder(model_factory=lambda: model).summarize(context)
    assert result == answer
    assert len(model.requests) == 1 and model.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["not json", '{"summary":"错误来源","source_refs":["other-project"]}'])
async def test_invalid_progress_output_is_corrected_within_original_deadline(context, monkeypatch, invalid):
    model = SimpleNamespace(id="test", context_window=128000, close_client=AsyncMock())
    configs, tasks = [], []

    async def run(task, *, config):
        configs.append(config.run_timeout)
        tasks.append(task)
        await asyncio.sleep(0.01)
        return SimpleNamespace(break_reason=None, content=invalid if len(tasks) == 1 else
                               '{"summary":"成员报告联调受阻，尚未审批。","source_refs":["member_report"]}')

    monkeypatch.setattr("reqflow.agent.Agent", lambda **kwargs: SimpleNamespace(run=run))
    result = await ProjectProgressResponder(model_factory=lambda: model, timeout=30).summarize(context)
    assert result["source_refs"] == ["member_report"]
    assert len(tasks) == 2 and "校验错误" in tasks[1]
    assert 0 < configs[1] < configs[0] <= 30
    model.close_client.assert_awaited_once()
