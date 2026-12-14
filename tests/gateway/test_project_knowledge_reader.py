"""Knowledge retrieval repairs missing reads before fixed governance roles run."""
import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from openai.types.chat import ChatCompletion

from reqflow.model.openai import OpenAIChat
from reqflow.projects.collaboration_models import WikiPageInput
from reqflow.projects.governance import GovernanceRunner
from reqflow.projects.knowledge_reader import ProjectKnowledgeReader
from reqflow.projects.models import ProjectError
from reqflow.projects.store import ProjectStore


@pytest.fixture
def retrieval(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    pid = store.create_project("owner", "Knowledge recovery")["project_id"]
    pages = [store.save_wiki_page(pid, "owner", WikiPageInput(
        title=title, content=content).model_dump()) for title, content in (
            ("Authentication", "The API supports single sign-on."),
            ("Storage", "The API uses SQLite."))]
    run = store.post_chat(pid, "owner", "@ReqFlow 整理需求", "ask")["run"]
    context = store.begin_run(run["run_id"])
    sources = [source for source in context["knowledge_manifest"]
               if any(source["ref"] == f"wiki:{page['page_id']}:1" for page in pages)]
    client = MagicMock()
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    def factory():
        return OpenAIChat(id="test", api_key="test", max_tokens=2000, context_window=32768)

    return store, pid, run["run_id"], context, sources, client, factory


def completion(content=None, path=None):
    message = {"role": "assistant", "content": content}
    if path:
        message["tool_calls"] = [{"id": path, "type": "function", "function": {
            "name": "read_file", "arguments": json.dumps({"file_path": path})}}]
    return ChatCompletion.model_validate({"id": "test", "object": "chat.completion", "created": 0,
        "model": "test", "choices": [{"index": 0, "finish_reason": "tool_calls" if path else "stop",
                                     "message": message}]})


@pytest.mark.asyncio
async def test_unread_citation_is_repaired_before_governance_continues(retrieval):
    store, pid, run_id, context, sources, client, factory = retrieval
    evidence = json.dumps({"summary": "The API supports SSO and uses SQLite.",
                           "source_refs": [source["ref"] for source in sources]})
    responses = iter([completion(path="index.md"), completion(path=sources[0]["path"]),
                      completion(evidence), completion(path=sources[1]["path"]), completion(evidence)])
    requests = []

    async def create(**kwargs):
        requests.append(kwargs)
        await asyncio.sleep(0.01)
        return next(responses)

    client.chat.completions.create = create
    runner = GovernanceRunner(store, factory)
    runner.call = AsyncMock(return_value={"summary": "The API supports SSO and uses SQLite.",
                                          "items": [], "uncertainties": []})
    proposal = await runner.analyze(run_id, context)
    store.save_result(run_id, context, proposal)
    correction = requests[3]["messages"][-1]["content"]
    assert sources[1]["path"] in correction
    assert "补读" in correction
    assert any(message.get("role") == "assistant" and message.get("content") == evidence
               for message in requests[3]["messages"])
    assert any(message.get("role") == "tool" and "# " in message.get("content", "")
               for message in requests[3]["messages"])
    assert context["knowledge_evidence"]["source_refs"] == [source["ref"] for source in sources]
    assert [call.args[1] for call in runner.call.await_args_list] == ["requirement", "dependency", "risk", "main"]
    trace = store.get_run(pid, "owner", run_id)
    assert trace["status"] == "succeeded"
    assert len(trace["calls"]) == 1
    assert trace["calls"][0]["status"] == "succeeded"
    assert trace["calls"][0]["elapsed"] >= 0.04
    assert store.state(pid, "owner")["version"] == 0


@pytest.mark.asyncio
async def test_missing_index_is_repaired(retrieval):
    store, _, run_id, context, _, client, factory = retrieval
    evidence = json.dumps({"summary": "No relevant sources.", "source_refs": []})
    responses = iter([completion(evidence), completion(path="index.md"), completion(evidence)])
    requests = []

    async def create(**kwargs):
        requests.append(kwargs)
        return next(responses)

    client.chat.completions.create = create
    result = await ProjectKnowledgeReader(store, factory).retrieve(run_id, context)
    assert result["source_refs"] == []
    assert "index.md" in requests[1]["messages"][-1]["content"]


@pytest.mark.asyncio
async def test_repeated_unread_citation_still_fails_with_paths_and_elapsed(retrieval):
    store, pid, run_id, context, sources, client, factory = retrieval
    evidence = json.dumps({"summary": "Unsupported summary.", "source_refs": [sources[0]["ref"]]})
    responses = iter([completion(path="index.md"), completion(evidence), completion(evidence)])
    requests = []

    async def create(**kwargs):
        requests.append(kwargs)
        await asyncio.sleep(0.01)
        return next(responses)

    client.chat.completions.create = create
    with pytest.raises(ProjectError, match="未实际读取") as error:
        await ProjectKnowledgeReader(store, factory).retrieve(run_id, context)
    assert sources[0]["path"] in str(error.value)
    assert len(requests) == 3
    trace = store.get_run(pid, "owner", run_id)
    assert trace["calls"][0]["status"] == "failed"
    assert trace["calls"][0]["elapsed"] >= 0.02
    assert trace["calls"][0]["output"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ['{"summary":"broken"', '{"summary":"", "source_refs": []}'])
async def test_invalid_structured_output_is_corrected(retrieval, invalid):
    store, _, run_id, context, _, client, factory = retrieval
    responses = iter([completion(path="index.md"), completion(invalid),
                      completion(json.dumps({"summary": "No relevant sources.", "source_refs": []}))])

    async def create(**kwargs):
        return next(responses)

    client.chat.completions.create = create
    result = await ProjectKnowledgeReader(store, factory).retrieve(run_id, context)
    assert result["summary"] == "No relevant sources."


@pytest.mark.asyncio
@pytest.mark.parametrize("unknown", ["wiki:other-project:1", "index.md"])
async def test_unknown_citation_is_corrected_using_current_sources(retrieval, unknown):
    store, _, run_id, context, sources, client, factory = retrieval
    source = sources[0]
    responses = iter([completion(path="index.md"),
                      completion(json.dumps({"summary": "The API supports SSO.", "source_refs": [unknown]})),
                      completion(path=source["path"]),
                      completion(json.dumps({"summary": "The API supports SSO.", "source_refs": [source["ref"]]}))])
    requests = []

    async def create(**kwargs):
        requests.append(kwargs)
        return next(responses)

    client.chat.completions.create = create
    result = await ProjectKnowledgeReader(store, factory).retrieve(run_id, context)
    correction = requests[2]["messages"][-1]["content"]
    assert unknown in correction and source["ref"] in correction
    assert result["source_refs"] == [source["ref"]]
    assert len(requests) == 4


@pytest.mark.asyncio
async def test_unbinding_during_correction_rejects_the_result(retrieval, tmp_path):
    store, pid, _, _, _, client, factory = retrieval
    root = tmp_path / "code"
    root.mkdir()
    store.bind_workspace(pid, "owner", str(root))
    run_id = store.post_chat(pid, "owner", "@ReqFlow 说明源码", "workspace")["run"]["run_id"]
    context = store.begin_run(run_id)
    requests = []

    async def create(**kwargs):
        requests.append(kwargs)
        if len(requests) == 1:
            return completion(path="index.md")
        if len(requests) == 2:
            return completion('{"summary":"broken"')
        store.bind_workspace(pid, "owner", None)
        return completion(json.dumps({"summary": "Unbound repository.", "source_refs": []}))

    client.chat.completions.create = create
    with pytest.raises(ProjectError, match="绑定项目目录已变化"):
        await ProjectKnowledgeReader(store, factory).retrieve(run_id, context)
    assert len(requests) == 3
    trace = store.get_run(pid, "owner", run_id)
    assert trace["calls"][0]["status"] == "failed"
    assert trace["calls"][0]["output"] is None


@pytest.mark.asyncio
async def test_correction_uses_the_remaining_timeout(retrieval, monkeypatch):
    from reqflow.agent import Agent

    store, _, run_id, context, _, client, factory = retrieval
    responses = iter([completion(path="index.md"), completion('{"summary":"broken"'),
                      completion(json.dumps({"summary": "No relevant sources.", "source_refs": []}))])
    run = Agent.run
    timeouts = []

    async def record_timeout(agent, request, *, config, **kwargs):
        timeouts.append(config.run_timeout)
        return await run(agent, request, config=config, **kwargs)

    async def create(**kwargs):
        await asyncio.sleep(0.01)
        return next(responses)

    monkeypatch.setattr(Agent, "run", record_timeout)
    client.chat.completions.create = create
    await ProjectKnowledgeReader(store, factory, timeout=30).retrieve(run_id, context)
    assert 0 < timeouts[1] < timeouts[0] <= 30
