"""Native extraction, rollover and recall across project workflows and restarts."""
import copy
import json
import re
from pathlib import Path

import pytest

from reqflow.agent.config import PromptConfig, ToolConfig
from reqflow.model.message import Message
from reqflow.model.openai import OpenAIChat
from reqflow.model.response import ModelResponse
from reqflow.projects.context_tools import prepare_context
from reqflow.projects.governance import GovernanceAgent
from reqflow.projects.store import ProjectStore


class MemoryModel(OpenAIChat):
    def __init__(self):
        super().__init__(id="gpt-4o", api_key="test-only", context_window=8192)
        self.requests = []

    async def response(self, messages):
        system = str(messages[0].content)
        if "You are a memory extraction assistant" in system:
            assert self.response_format is None
            text = json.dumps([{"title": "release approval", "type": "project",
                "content": "The project requires two reviewers before a release. This is a recorded member request."}])
        elif "You select which long-term memories" in system:
            files = re.findall(r"^(.+?\.md):", messages[-1].content, re.MULTILINE)
            text = json.dumps({"files": files[:5]})
        elif "You keep a work log" in system:
            text = '{"new":[],"update":[]}'
        elif "Write the session notes file for the next context window" in str(messages[-1].content):
            text = "- Release requires two reviewers. Continue checking the current project snapshot."
        else:
            self.requests.append(copy.deepcopy(messages))
            text = "Reviewed the current project discussion. " * 10
        return ModelResponse(content=text)

    async def response_stream(self, messages):
        response = await self.response(messages)
        messages.append(Message(role="assistant", content=response.content))
        yield response


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr("reqflow.config.profiles.get_setting", lambda key, default=None: default)
    monkeypatch.setattr("reqflow.config.profiles.get_profile", lambda name: {})
    return ProjectStore(tmp_path / "projects.sqlite3")


def agent(store, project_id, role="main", scope="run-test", remember=False, model=None):
    return store.agent_runtime.create(project_id, role, scope=scope, remember=remember,
        model=model or MemoryModel(), tools=[],
        tool_config=ToolConfig(include_session_search=False),
        prompt_config=PromptConfig(system_prompt="Analyze only the current project. Memory is unverified context."))


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["main", "requirement"])
async def test_native_extraction_is_recalled_after_store_restart_without_approval(store, role):
    project = store.create_project("owner", "release")["project_id"]
    first = agent(store, project, remember=True)
    await first.run("The team requires two reviewers before a release. " * 8)
    await store.agent_runtime.commit(project, "run-test")
    candidates = first.workspace.list_memory_candidates()
    assert len(candidates) == 1
    assert candidates[0]["evidence_refs"]
    assert await first.workspace.list_memory_index_entries() == []
    assert store.state(project, "owner") == {"version": 0, "objects": []}

    reopened = ProjectStore(store.path)
    model = MemoryModel()
    second = agent(reopened, project, role=role, model=model)
    await second.run("What review policy did the team request for releases?")
    request = next(message.content for message in reversed(model.requests[-1]) if message.role == "user")
    assert "<memory_recall>" in request
    assert "two reviewers" in request
    assert "未经确认" in request
    assert str(Path(candidates[0]["path"]).parent.name) in request
    assert reopened.state(project, "owner") == {"version": 0, "objects": []}


@pytest.mark.asyncio
async def test_automatic_candidates_are_opt_in_and_cannot_be_read_outside_the_project(store):
    project = store.create_project("owner", "opt-in")["project_id"]
    first = agent(store, project, remember=True)
    await first.run("The team requires two reviewers before every release. " * 8)
    await store.agent_runtime.commit(project, "run-test")
    reader = agent(store, project, role="risk")
    reader.long_term_memory_config.recall_memory_candidates = False
    await reader.run("What review policy did the team request?")
    assert not any("<memory_recall>" in str(message.content) for message in reader.model.requests[-1])
    assert await reader.workspace.read_memory_candidate("../../outside.md") == ("", "")
    assert reader.workspace.list_memory_candidates()


@pytest.mark.asyncio
async def test_governance_uses_the_human_request_for_native_recall(store, monkeypatch):
    from reqflow.memory.session_index import SessionIndex

    queries = []
    search = SessionIndex.search_turns

    def record(index, query, **kwargs):
        queries.append(query)
        return search(index, query, **kwargs)

    class GovernanceModel(MemoryModel):
        async def response(self, messages):
            if "你是 ReqFlow 项目治理团队" in str(messages[0].content):
                return ModelResponse(content='{"summary":"The discussion is summarized.","items":[]}')
            return await super().response(messages)

    monkeypatch.setattr(SessionIndex, "search_turns", record)
    project = store.create_project("owner", "recall query")["project_id"]
    context = {"project_id": project, "request": "summarize releases", "messages": [
        {"message_id": "source-1", "content": "discussion detail " * 150}], "state": {"version": 0, "objects": []}}
    result = await GovernanceAgent("main", GovernanceModel, runtime=store.agent_runtime, scope="query-test").analyze(context)
    assert result.summary == "The discussion is summarized."
    assert queries and set(queries) == {"summarize releases"}
    await store.agent_runtime.discard("query-test")


@pytest.mark.asyncio
async def test_memory_extraction_does_not_inherit_the_governance_json_object_format(store):
    project = store.create_project("owner", "strict format")["project_id"]
    model = MemoryModel()
    model.response_format = {"type": "json_object"}
    first = agent(store, project, remember=True, model=model)
    await first.run("The team requires two reviewers before every release. " * 8)
    await store.agent_runtime.commit(project, "run-test")
    assert first.workspace.list_memory_candidates()
    assert model.response_format == {"type": "json_object"}


@pytest.mark.asyncio
async def test_automatic_window_rollover_authors_notes_and_resumes_after_restart(store):
    project = store.create_project("owner", "continuation")["project_id"]
    first = agent(store, project, remember=True)
    await first.run("Keep the two-reviewer release constraint. " * 8)
    first.tool_config.compact_token_limit = 50
    first.tool_config.compression_manager.compact_token_limit = 50
    events = []
    first._event_callback = events.append
    await first.run("Continue with the next release question.")
    assert any(event["type"] == "compact.auto" for event in events)
    notes = Path(first.session_log.path).with_suffix(".notes.md")
    assert "two reviewers" in notes.read_text(encoding="utf-8")
    records = [json.loads(line) for line in Path(first.session_log.path).read_text(encoding="utf-8").splitlines()]
    assert any(row.get("type") == "compact_boundary" for row in records)
    await store.agent_runtime.commit(project, "run-test")

    model = MemoryModel()
    resumed = agent(ProjectStore(store.path), project, model=model)
    assert resumed.session_log.path == first.session_log.path
    await resumed.run("Continue after restarting the service.")
    sent = "\n".join(str(message.content) for message in model.requests[-1])
    assert "two reviewers" in sent
    assert "Continue after restarting" in sent


@pytest.mark.asyncio
async def test_projects_and_roles_have_separate_transcripts_and_memory(store):
    a = store.create_project("owner", "A")["project_id"]
    b = store.create_project("owner", "B")["project_id"]
    first = agent(store, a, remember=True)
    await first.run("Project A has a private two-reviewer release policy. " * 8)
    await store.agent_runtime.commit(a, "run-test")
    other = agent(store, b)
    specialist = agent(store, a, role="risk")
    assert first.session_log.path != specialist.session_log.path
    assert first.session_log.path != other.session_log.path
    assert first.workspace.path != other.workspace.path
    assert other.workspace.list_memory_candidates() == []
    assert specialist.long_term_memory_config.auto_extract_memory is False
    assert first.long_term_memory_config.auto_extract_memory is True
    assert first.tool_config.include_memory_tools is False
    assert not first.tools
    await other.run("What release policy has this project agreed?")
    assert not any("<memory_recall>" in str(message.content) for message in other.model.requests[-1])


@pytest.mark.asyncio
async def test_failed_workflow_does_not_flush_memory_candidates(store):
    project = store.create_project("owner", "failed")["project_id"]
    failed = agent(store, project, remember=True)
    await failed.run("This output will fail the project result validation. " * 8)
    await store.agent_runtime.discard("run-test")
    await store.agent_runtime.commit(project, "run-test")
    assert failed.workspace.list_memory_candidates() == []


def test_large_governance_snapshot_can_be_read_completely_without_a_hard_size_failure():
    model = MemoryModel()
    context = {"project_id": "prj_test", "request": "analyze", "state": {"version": 0, "objects": []},
               "messages": [{"message_id": "last-source", "content": "x" * 150000 + "END-EVIDENCE"}]}
    request, tools = prepare_context(context, model)
    assert len(request) < 2000
    assert len(tools) == 1
    chunks, offset = [], 0
    while offset is not None:
        page = json.loads(tools[0].read_governance_context("messages", offset))
        chunks.append(page["content"])
        offset = page["next_offset"]
    assert json.loads("".join(chunks)) == context["messages"]
    with pytest.raises(ValueError):
        tools[0].read_governance_context("another_project")
