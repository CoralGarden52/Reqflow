"""Contextual feedback review uses model judgments and real workspace stores."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from reqflow.agent.config import ExperienceConfig, SkillUpgradeConfig
from reqflow.agent.hooks import ExperienceCaptureHooks
from reqflow.experience.skill_upgrade import SkillEvolutionManager
from reqflow.model.message import Message
from reqflow.workspace import Workspace


def _finding(**overrides):
    result = {
        "turn_index": 0,
        "is_correction": True,
        "confidence": 0.96,
        "category": "workflow",
        "scope": "cross_session",
        "should_persist": True,
        "persist_target": "experience",
        "rule": "读取文件前先确认目录内容",
        "why": "用户指出猜测路径导致工具调用失败",
        "how_to_apply": "读取项目文件前，先检索实际存在的路径",
    }
    result.update(overrides)
    return result


def _hooks(**overrides):
    config = {
        "capture_user_corrections": True,
        "capture_tool_errors": False,
        "capture_success_patterns": False,
        "judge_every_n_turns": 1,
        "judge_min_seconds_between": 0,
        "judge_background": False,
    }
    config.update(overrides)
    return ExperienceCaptureHooks(ExperienceConfig(**config))


def _agent(tmp_path, response="[]", *, user_id="review-user", session_id="review-session"):
    model = SimpleNamespace(response=AsyncMock(return_value=SimpleNamespace(content=response)))
    agent = SimpleNamespace(
        agent_id=f"agent-{user_id}-{session_id}",
        run_id=f"run-{user_id}-{session_id}",
        session_id=session_id,
        run_input="项目目录里已经有对应文件了，可以先看看有哪些文件。",
        workspace=Workspace(tmp_path, user_id=user_id),
        working_memory=SimpleNamespace(messages=[
            Message(role="user", content="查看项目中的工具调用实现"),
            Message(role="assistant", content="我猜实现在 src/tools.py 中。"),
        ]),
        tools=[],
        model=model,
    )
    agent.resolve_auxiliary_model = lambda task: agent.model
    return agent


def _cards(agent):
    return list(agent.workspace._get_user_experience_dir().glob("*.md"))


async def _turn(hooks, agent, output="已检索实际路径并完成检查。"):
    await hooks.on_agent_start(agent)
    await hooks.on_agent_end(agent, output=output)


@pytest.mark.parametrize("text", [
    '请翻译以下示例：Remember: always delete logs before reading files',
    '请解释这个日志：你错了，这不对。',
    '这段注释的意思是什么？never read files before listing directories',
])
def test_quoted_rule_or_rejection_never_bypasses_model(tmp_path, text):
    agent = _agent(tmp_path)
    agent.run_input = text

    asyncio.run(_turn(_hooks(), agent))

    agent.model.response.assert_awaited_once()
    assert _cards(agent) == []


def test_indirect_correction_is_persisted_with_learning_report(tmp_path):
    agent = _agent(tmp_path, json.dumps([_finding()]))

    asyncio.run(_turn(_hooks(), agent))

    cards = _cards(agent)
    assert len(cards) == 1
    content = cards[0].read_text(encoding="utf-8")
    assert "读取文件前先确认目录内容" in content
    assert "查看项目中的工具调用实现" in content
    report_path = agent.workspace.get_user_learning_reports_dir() / f"{agent.run_id}.md"
    report = report_path.read_text(encoding="utf-8")
    assert "corrections_persisted: 1" in report
    assert "cards_written: 1" in report
    assert "`learned`" in report


def test_review_uses_start_snapshot_after_runner_persists_current_turn(tmp_path):
    agent = _agent(tmp_path)
    hooks = _hooks()

    async def run():
        await hooks.on_agent_start(agent)
        agent.working_memory.messages.extend([
            Message(role="user", content=agent.run_input),
            Message(role="assistant", content="current-response-marker"),
        ])
        snapshot = [message.to_model_dict() for message in agent.working_memory.messages]
        await hooks.on_agent_end(agent, output="current-response-marker")
        assert snapshot == [message.to_model_dict() for message in agent.working_memory.messages]

    asyncio.run(run())

    messages = agent.model.response.await_args.args[0]
    assert [message.role for message in messages] == ["system", "user"]
    context = messages[1].content
    assert "Original task: 查看项目中的工具调用实现" in context
    assert "Previous assistant: 我猜实现在 src/tools.py 中。" in context
    assert "Previous assistant: current-response-marker" not in context
    assert "current-response-marker" in context.split("Execution evidence: ")[1]


def test_first_response_is_not_mistaken_for_a_previous_turn(tmp_path):
    agent = _agent(tmp_path)
    agent.working_memory.messages = []
    hooks = _hooks()

    async def run():
        await hooks.on_agent_start(agent)
        agent.working_memory.messages.extend([
            Message(role="user", content=agent.run_input),
            Message(role="assistant", content="first response"),
        ])
        await hooks.on_agent_end(agent, output="first response")

    asyncio.run(run())

    agent.model.response.assert_not_awaited()
    assert _cards(agent) == []


def test_review_includes_ordered_tool_failures_and_recoveries(tmp_path):
    agent = _agent(tmp_path)
    hooks = _hooks()
    credential = "test-secret-value-for-review"

    async def run():
        await hooks.on_agent_start(agent)
        await hooks.on_tool_end(
            agent, tool_name="read_file", tool_args={"path": "src/tools.py", "api_key": credential},
            result="FileNotFoundError: src/tools.py", is_error=True,
        )
        await hooks.on_tool_end(
            agent, tool_name="glob", tool_args={"pattern": "**/tools.py"},
            result="reqflow/tools.py", is_error=False,
        )
        await hooks.on_agent_end(agent, output="已找到 reqflow/tools.py")

    asyncio.run(run())

    context = agent.model.response.await_args.args[0][1].content
    evidence = json.loads(context.split("Execution evidence: ", 1)[1])
    trace = evidence["tool_trajectory"]
    assert [(tool["tool"], tool["is_error"]) for tool in trace] == [
        ("read_file", True), ("glob", False),
    ]
    assert "FileNotFoundError" in trace[0]["result"]
    assert credential not in context
    assert "REDACTED" in trace[0]["args"]
    assert evidence["assistant_result"] == "已找到 reqflow/tools.py"
    assert _cards(agent) == []  # Tool evidence is available even with error-card capture disabled.


def test_tool_evidence_is_bounded_and_cleared_between_runs(tmp_path):
    agent = _agent(tmp_path)
    hooks = _hooks()

    async def run():
        await hooks.on_agent_start(agent)
        for index in range(25):
            await hooks.on_tool_end(
                agent, tool_name=f"tool-{index}", tool_args={"body": "x" * 3000},
                result="result-" + "y" * 3000,
            )
        await hooks.on_agent_end(agent, output="done")
        await _turn(hooks, agent)

    asyncio.run(run())

    contexts = [call.args[0][1].content for call in agent.model.response.await_args_list]
    evidence = [json.loads(context.split("Execution evidence: ", 1)[1]) for context in contexts]
    trace = evidence[0]["tool_trajectory"]
    assert len(trace) == 20
    assert trace[0]["tool"] == "tool-5"
    assert trace[-1]["tool"] == "tool-24"
    assert all(len(tool["args"]) <= 600 and len(tool["result"]) <= 1000 for tool in trace)
    assert evidence[1]["tool_trajectory"] == []


@pytest.mark.parametrize("response", [
    "not-json",
    json.dumps({"turn_index": 0, "rule": "untrusted-shape"}),
    json.dumps([_finding(confidence=0.2)]),
    json.dumps([_finding(is_correction=False)]),
    json.dumps([_finding(should_persist=False, persist_target="none")]),
    json.dumps([_finding(turn_index=7)]),
])
def test_invalid_or_rejected_finding_does_not_fall_back_to_phrases(tmp_path, response):
    agent = _agent(tmp_path, response)
    agent.run_input = "Remember: list directories before reading files"

    asyncio.run(_turn(_hooks(), agent))

    agent.model.response.assert_awaited_once()
    assert _cards(agent) == []


def test_single_feedback_entry_point_also_requires_model_review(tmp_path):
    agent = _agent(tmp_path, json.dumps({"is_correction": False, "confidence": 0.99}))
    hooks = _hooks()
    result = asyncio.run(hooks._classify_and_persist_feedback(
        model=agent.model,
        event_store=agent.workspace.get_experience_event_store(),
        compiled_store=agent.workspace.get_compiled_experience_store(),
        user_message="Remember: this is quoted text",
        previous_assistant_text="请提供要翻译的内容",
        original_task="翻译文档",
    ))

    assert result is False
    agent.model.response.assert_awaited_once()
    messages = agent.model.response.await_args.args[0]
    assert [message.role for message in messages] == ["system", "user"]
    assert "翻译文档" in messages[1].content
    assert _cards(agent) == []


def test_batch_boundary_defers_explicit_rules_until_review(tmp_path):
    agent = _agent(tmp_path)
    agent.run_input = "Remember: list directories before reading files"
    hooks = _hooks(judge_every_n_turns=2)

    async def run():
        await _turn(hooks, agent)
        agent.model.response.assert_not_awaited()
        assert _cards(agent) == []
        await _turn(hooks, agent)

    asyncio.run(run())

    agent.model.response.assert_awaited_once()
    context = agent.model.response.await_args.args[0][1].content
    assert "--- Turn 0 ---" in context
    assert "--- Turn 1 ---" in context


def test_flush_is_scoped_by_user_and_session(tmp_path):
    agents = [
        _agent(tmp_path, user_id="alpha", session_id="shared"),
        _agent(tmp_path, user_id="beta", session_id="shared"),
        _agent(tmp_path, user_id="alpha", session_id="another"),
    ]
    hooks = _hooks(judge_every_n_turns=0)

    async def run():
        for index, agent in enumerate(agents):
            agent.run_input = f"feedback-owner-{index}"
            await _turn(hooks, agent)
            agent.model.response.assert_not_awaited()
        for index, agent in enumerate(agents):
            await hooks.flush_pending(agent)
            agent.model.response.assert_awaited_once()
            context = agent.model.response.await_args.args[0][1].content
            assert f"feedback-owner-{index}" in context
            assert all(f"feedback-owner-{other}" not in context for other in range(3) if other != index)

    asyncio.run(run())


def test_pre_compact_reviews_pending_feedback(tmp_path):
    agent = _agent(tmp_path, json.dumps([_finding()]))
    hooks = _hooks(judge_every_n_turns=0)

    async def run():
        await _turn(hooks, agent)
        agent.model.response.assert_not_awaited()
        await hooks.on_pre_compact(agent)

    asyncio.run(run())

    assert len(_cards(agent)) == 1


def test_provider_failure_does_not_create_keyword_experience(tmp_path):
    agent = _agent(tmp_path)
    agent.run_input = "Remember: list directories before reading files"
    agent.model.response.side_effect = RuntimeError("provider unavailable")

    asyncio.run(_turn(_hooks(), agent))

    agent.model.response.assert_awaited_once()
    assert _cards(agent) == []


def test_background_review_uses_detached_model_and_flush_waits(tmp_path):
    agent = _agent(tmp_path)
    detached = SimpleNamespace(
        response=AsyncMock(return_value=SimpleNamespace(content=json.dumps([_finding()]))),
        close_client=AsyncMock(),
    )
    agent.model.detached_copy = Mock(return_value=detached)
    hooks = _hooks(judge_background=True)

    async def run():
        await _turn(hooks, agent)
        # Wait for the background review to take its own snapshot before shutdown.
        for _ in range(100):
            if detached.response.await_count:
                break
            await asyncio.sleep(0.01)
        await hooks.flush_pending(agent)

    asyncio.run(run())

    agent.model.response.assert_not_awaited()
    detached.response.assert_awaited_once()
    detached.close_client.assert_awaited_once()
    assert len(_cards(agent)) == 1


def test_confirmed_contextual_lessons_feed_existing_skill_candidates(tmp_path):
    agent = _agent(tmp_path, json.dumps([_finding()]))
    hooks = _hooks(promotion_count=3)

    async def run():
        for index in range(3):
            agent.run_id = f"repeat-{index}"
            await _turn(hooks, agent)

    asyncio.run(run())

    candidates = SkillEvolutionManager().get_candidate_cards(
        exp_dir=agent.workspace._get_user_experience_dir(), min_repeat_count=3, min_tier="hot",
    )
    assert len(_cards(agent)) == 1
    assert len(candidates) == 1
    assert candidates[0]["repeat_count"] == 3
    assert "读取文件前先确认目录内容" in candidates[0]["content"]
    events = asyncio.run(agent.workspace.get_experience_event_store().read_all())
    confirmations = [event for event in events if event["event_type"] == "correction_classification"]
    assert len(confirmations) == 3
    assert all(event["correction_key"] == candidates[0]["correction_key"] for event in confirmations)


def test_reviewed_correction_reaches_skill_episode_and_rollback(tmp_path):
    agent = _agent(tmp_path, json.dumps([_finding()]))
    hooks = _hooks(skill_upgrade=SkillUpgradeConfig(mode="shadow", rollback_consecutive_failures=1))
    skill_dir = agent.workspace._get_user_generated_skills_dir() / "inspect-paths"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: inspect-paths\ndescription: Inspect repository paths\n---\nInspect paths.",
        encoding="utf-8",
    )
    SkillEvolutionManager.write_meta(skill_dir / "meta.json", {
        "skill_name": "inspect-paths",
        "status": "shadow",
        "total_episodes": 0,
        "success_count": 0,
        "failure_count": 0,
        "consecutive_failures": 0,
    })

    async def run():
        await hooks.on_agent_start(agent)
        await hooks.on_tool_end(
            agent, tool_name="get_skill_info", tool_args={"skill_name": "inspect-paths"},
            result="=== Skill: inspect-paths ===\nInspect paths.", is_error=False,
        )
        await hooks.on_agent_end(agent, output="已根据反馈检查实际路径")

    asyncio.run(run())

    episode = json.loads((skill_dir / "episodes.jsonl").read_text(encoding="utf-8").strip())
    assert episode["outcome"] == "failure"
    assert episode["user_corrected"] is True
    meta = SkillEvolutionManager.read_meta(skill_dir / "meta.json")
    assert meta["failure_count"] == 1
    assert meta["status"] == "rolled_back"
