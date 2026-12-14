"""Discussion questions inspect bound code without enabling project modification."""
import json
import os
import subprocess
from unittest.mock import AsyncMock, MagicMock

import pytest
from openai.types.chat import ChatCompletion

from reqflow.gateway.channels.base import ChannelType, Message
from reqflow.model.openai import OpenAIChat
from reqflow.projects.governance import GovernanceRunner
from reqflow.projects.knowledge_reader import ProjectKnowledgeReader
from reqflow.projects.models import ProjectError, Proposal
from reqflow.projects.store import ProjectStore
from reqflow.projects.workspace_reader import ProjectWorkspaceTools


@pytest.fixture
def repository(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    pid = store.create_project("owner", "代码问答")["project_id"]
    root = tmp_path / "code"
    root.mkdir()
    (root / "README.md").write_text("规划提供完整商城，但现在只有健康检查", encoding="utf-8")
    (root / "app.py").write_text("def health():\n    return {'status': 'ok'}\n", encoding="utf-8")
    store.bind_workspace(pid, "owner", str(root))
    return store, pid, root


def completion(content=None, name=None, arguments=None):
    message = {"role": "assistant", "content": content}
    if name:
        message["tool_calls"] = [{"id": name, "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments)}}]
    return ChatCompletion.model_validate({"id": "test", "object": "chat.completion", "created": 0,
        "model": "test", "choices": [{"index": 0, "finish_reason": "tool_calls" if name else "stop", "message": message}]})


@pytest.mark.asyncio
@pytest.mark.parametrize("channel", ["reqflow", "feishu"])
async def test_bare_mention_reads_bound_source_before_governance_with_empty_approved_state(repository, monkeypatch, channel):
    store, pid, root = repository
    if channel == "feishu":
        pid = store.feishu_project("owner", "app", "external-chat")["project_id"]
        store.bind_workspace(pid, "owner", str(root))
        store.ingest(Message(ChannelType.FEISHU, "external-chat", "ou_member", "成员", "说明现在绑定的项目实现了什么",
                             "question", metadata={"tenant_key": "app"}), "")
        run = store.ingest(Message(ChannelType.FEISHU, "external-chat", "ou_member", "成员", "@ReqFlow",
                                   "mention", metadata={"tenant_key": "app"}), "mention")["run"]
    else:
        store.post_chat(pid, "owner", "说明现在绑定的项目实现了什么", "question")
        run = store.post_chat(pid, "owner", "@ReqFlow", "mention")["run"]
    context = store.begin_run(run["run_id"])
    assert context["workspace"]["path"] == str(root.resolve())
    assert context["state"]["objects"] == []
    requests, refs = [], []
    calls = [("read_file", {"file_path": "index.md"}), ("glob_project", {"pattern": "*"}),
             ("read_project_file", {"file_path": "README.md"}),
             ("grep_project", {"pattern": "def health", "file_path": "app.py"}),
             ("read_project_file", {"file_path": "app.py"})]

    async def create(**kwargs):
        requests.append(kwargs)
        if len(requests) <= len(calls):
            name, arguments = calls[len(requests) - 1]
            return completion(name=name, arguments=arguments)
        refs.append(json.loads(kwargs["messages"][-1]["content"])["ref"])
        return completion(json.dumps({"summary": "app.py 已实现健康检查。README 的商城功能仅为规划，未验证运行。", "source_refs": refs}))

    client = MagicMock()
    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    runner = GovernanceRunner(store, lambda: OpenAIChat(id="test", api_key="test", max_tokens=2000, context_window=32768))
    async def analyze_role(run_id, role, part, warnings):
        return {"summary": "已实现健康检查，依据 " + part["knowledge_evidence"]["source_refs"][0], "items": [], "uncertainties": []}

    runner.call = AsyncMock(side_effect=analyze_role)
    proposal = await runner.analyze(run["run_id"], context)
    store.save_result(run["run_id"], context, proposal)
    evidence = context["knowledge_evidence"]
    assert evidence["source_refs"] == refs and refs[0].startswith("code:app.py:")
    assert "app.py" in proposal.summary and "code:" not in proposal.summary
    assert {source["path"] for source in evidence["workspace_sources"]} == {"README.md", "app.py"}
    assert "说明现在绑定的项目实现了什么" in requests[0]["messages"][-1]["content"]
    names = {tool["function"]["name"] for tool in requests[0]["tools"]}
    assert {"read_project_file", "glob_project", "grep_project"} <= names
    assert not names & {"write_file", "apply_patch", "execute"}
    assert runner.call.await_args_list[-1].args[2]["knowledge_evidence"] == evidence
    assert store.get_run(pid, "owner", run["run_id"])["status"] == "succeeded"
    assert store.state(pid, "owner")["version"] == 0
    assert (root / "app.py").read_text(encoding="utf-8").startswith("def health")


@pytest.mark.asyncio
async def test_unread_code_cannot_be_cited(repository, monkeypatch):
    store, pid, _ = repository
    run = store.post_chat(pid, "owner", "@ReqFlow 说明代码", "ask")["run"]
    invalid = completion(json.dumps({"summary": "编造依据", "source_refs": ["code:app.py:invented"]}))
    answers = iter([completion(name="read_file", arguments={"file_path": "index.md"}), invalid, invalid])
    requests = []
    client = MagicMock()

    async def create(**kwargs):
        requests.append(kwargs)
        return next(answers)

    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    reader = ProjectKnowledgeReader(store, lambda: OpenAIChat(id="test", api_key="test", max_tokens=2000, context_window=32768))
    with pytest.raises(ProjectError, match="自动修正 1 次后仍未通过校验.*来源标识无效"):
        await reader.retrieve(run["run_id"], store.begin_run(run["run_id"]))
    assert len(requests) == 3
    trace = store.get_run(pid, "owner", run["run_id"])
    assert trace["calls"][0]["status"] == "failed"
    assert trace["calls"][0]["output"] is None


@pytest.mark.asyncio
async def test_history_code_citation_is_reread_after_repository_changes(repository, monkeypatch):
    store, pid, root = repository
    run = store.post_chat(pid, "owner", "@ReqFlow 说明代码", "ask")["run"]
    context = store.begin_run(run["run_id"])
    requests, refs = [], []
    client = MagicMock()

    async def create(**kwargs):
        requests.append(kwargs)
        step = len(requests)
        if step in (1, 5):
            return completion(name="read_file", arguments={"file_path": "index.md"})
        if step in (2, 6):
            return completion(name="read_project_file", arguments={"file_path": "app.py"})
        if step == 4:
            return completion(json.dumps({"summary": "Old code.", "source_refs": [refs[0]]}))
        refs.append(json.loads(kwargs["messages"][-1]["content"])["ref"])
        return completion(json.dumps({"summary": "Current code.", "source_refs": [refs[-1]]}))

    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    reader = ProjectKnowledgeReader(store, lambda: OpenAIChat(id="test", api_key="test", max_tokens=2000, context_window=32768))
    await reader.retrieve(run["run_id"], context)
    (root / "app.py").write_text("def health():\n    return {'status': 'ready'}\n", encoding="utf-8")
    result = await reader.retrieve(run["run_id"], context)
    correction = requests[4]["messages"][-1]["content"]
    assert refs[0] in correction
    assert refs[0] != refs[1]
    assert result["source_refs"] == [refs[1]]
    assert [source["ref"] for source in result["workspace_sources"]] == [refs[1]]
    assert len(requests) == 7


@pytest.mark.asyncio
async def test_workspace_reads_reject_secrets_outside_paths_and_rebinding(repository, tmp_path):
    store, pid, root = repository
    for name in (".env", ".env.local", ".ENV.production", "private.pem"):
        (root / name).write_text("private-value", encoding="utf-8")
    (tmp_path / "outside.py").write_text("outside", encoding="utf-8")
    run = store.post_chat(pid, "owner", "@ReqFlow 读取代码", "ask")["run"]
    context = store.begin_run(run["run_id"])
    tools = ProjectWorkspaceTools(root, lambda: store.workspace_for_run(run["run_id"], context["workspace"]))
    assert set(json.loads(await tools.glob_project("*"))) == {"README.md", "app.py"}
    for path in (".env", ".env.local", ".ENV.production", "private.pem", "../outside.py"):
        with pytest.raises(PermissionError):
            await tools.read_project_file(path)
    assert "def health" in await tools.grep_project("def health", "app.py")
    context["knowledge_evidence"] = {"workspace_sources": [json.loads(await tools.read_project_file("app.py"))]}
    with pytest.raises(ValueError, match="具体文件"):
        await tools.grep_project("private-value", ".")
    store.bind_workspace(pid, "owner", None)
    with pytest.raises(ProjectError, match="已变化"):
        await tools.read_project_file("app.py")
    with pytest.raises(ProjectError, match="已变化"):
        store.save_result(run["run_id"], context, Proposal(summary="旧目录读取结果"))


@pytest.mark.asyncio
async def test_directory_links_cannot_escape_the_bound_repository(repository, tmp_path):
    _, _, root = repository
    outside = tmp_path / "other-project"
    outside.mkdir()
    (outside / "secret.py").write_text("outside-secret", encoding="utf-8")
    link = root / "linked-project"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                       check=True, stdout=subprocess.DEVNULL)
    else:
        link.symlink_to(outside, target_is_directory=True)
    tools = ProjectWorkspaceTools(root, lambda: None)
    with pytest.raises(PermissionError):
        await tools.read_project_file("linked-project/secret.py")
    assert "linked-project" not in json.loads(await tools.glob_project("*"))


@pytest.mark.asyncio
async def test_member_revocation_stops_bound_code_reads(repository):
    store, pid, root = repository
    member = store.add_member(pid, "owner", {"display_name": "成员", "role": "member", "account_id": "member"})
    run = store.post_chat(pid, "member", "@ReqFlow 说明源码", "ask")["run"]
    context = store.begin_run(run["run_id"])
    tools = ProjectWorkspaceTools(root, lambda: store.workspace_for_run(run["run_id"], context["workspace"]))
    assert "def health" in await tools.read_project_file("app.py")
    store.remove_chat_member(pid, "owner", member["member_id"])
    with pytest.raises(ProjectError, match="权限已撤销"):
        await tools.glob_project()
