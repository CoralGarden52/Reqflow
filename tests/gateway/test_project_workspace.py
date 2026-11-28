"""Bound directories use native tools without conflating execution and governance."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from openai.types.chat import ChatCompletion

from reqflow.gateway import deps
from reqflow.gateway.routes.projects import router
from reqflow.model.openai import OpenAIChat
from reqflow.projects.execution import ProjectExecutor
from reqflow.projects.models import ProjectError
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def bound(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    pid = store.create_project("owner", "研发群")["project_id"]
    store.add_member(pid, "owner", {"display_name": "同事", "role": "member", "account_id": "member"})
    root = tmp_path / "code"
    root.mkdir()
    store.bind_workspace(pid, "owner", str(root))
    return store, pid, root


def test_directory_binding_is_persistent_and_management_only(bound, tmp_path):
    store, pid, root = bound
    assert ProjectStore(store.path).detail(pid, "member")["workspace_path"] == str(root.resolve())
    for account in ("member", "stranger"):
        with pytest.raises(ProjectError) as denied:
            store.bind_workspace(pid, account, str(root))
        assert denied.value.status == 403
        with pytest.raises(ProjectError):
            store.post_chat(pid, account, "修改", "denied", mode="execute")
    for path in ("relative", str(tmp_path / "missing"), str(store.path), root.anchor):
        with pytest.raises(ProjectError):
            store.bind_workspace(pid, "owner", path)
    feishu = store.feishu_project("owner", "app", "chat")["project_id"]
    store.bind_workspace(feishu, "owner", str(root))
    assert store.detail(feishu, "owner")["workspace_path"] == str(root.resolve())
    store.bind_workspace(pid, "owner", None)
    assert store.detail(pid, "owner")["workspace_path"] is None
    assert store.detail(feishu, "owner")["workspace_path"] == str(root.resolve())
    with pytest.raises(ProjectError):
        store.post_chat(pid, "owner", "修改", "unbound", mode="execute")
    assert not store.inbox(pid, "owner")["messages"]


def test_execution_is_durable_and_idempotent_without_a_governance_run(bound):
    store, pid, _ = bound
    first = store.post_chat(pid, "owner", "@ReqFlow 修改代码", "request", mode="execute")
    assert first["execution"]["status"] == "queued"
    assert first["run"] is None
    second = store.post_chat(pid, "owner", "@ReqFlow 修改代码", "request", mode="execute")
    assert second["duplicate"]
    assert second["execution"]["execution_id"] == first["execution"]["execution_id"]
    with pytest.raises(ProjectError):
        store.post_chat(pid, "owner", "@ReqFlow 修改代码", "request")
    with pytest.raises(ProjectError):
        store.bind_workspace(pid, "owner", None)
    assert len(store.inbox(pid, "owner")["messages"]) == 1
    assert not store.collection(pid, "owner", "runs")
    assert len(ProjectStore(store.path).executions(pid, "member")) == 1


def test_start_rechecks_role_and_recovery_never_replays_running_writes(bound):
    store, pid, _ = bound
    manager = store.add_member(pid, "owner", {"display_name": "管理", "role": "manager", "account_id": "manager"})
    denied = store.post_chat(pid, "manager", "修改代码", "denied", mode="execute")["execution"]
    store.remove_chat_member(pid, "owner", manager["member_id"])
    with pytest.raises(ProjectError):
        store.begin_execution(denied["execution_id"])
    store.finish_execution(denied["execution_id"], error="管理权限已撤销")
    running = store.post_chat(pid, "owner", "执行一", "one", mode="execute")["execution"]
    queued = store.post_chat(pid, "owner", "执行二", "two", mode="execute")["execution"]
    store.begin_execution(running["execution_id"])
    restored = ProjectStore(store.path)
    assert [item["execution_id"] for item in restored.recover_executions()] == [queued["execution_id"]]
    result = next(item for item in restored.executions(pid, "owner") if item["execution_id"] == running["execution_id"])
    assert result["status"] == "failed"
    assert "中断" in result["error"]
    assert len(restored.recover_executions()) == 1


def completion(content=None, calls=None):
    return ChatCompletion.model_validate({
        "id": "test", "object": "chat.completion", "created": 0, "model": "project-test",
        "choices": [{"index": 0, "finish_reason": "tool_calls" if calls else "stop",
                     "message": {"role": "assistant", "content": content, "tool_calls": calls}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    })


def call(name, arguments, number):
    return {"id": str(number), "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


@pytest.mark.asyncio
async def test_real_agent_tools_modify_only_bound_directory_and_reply_via_outbox(bound, tmp_path, monkeypatch):
    store, pid, root = bound
    store.bind_workspace(pid, "owner", str(root), network_access=True)
    outside = tmp_path / "outside.txt"
    answers = iter([
        completion(calls=[call("write_file", {"file_path": str(root / "hello.txt"), "content": "修改成功"}, 1)]),
        completion(calls=[call("write_file", {"file_path": str(outside), "content": "禁止写出"}, 2)]),
        completion(calls=[call("execute", {"command": "echo workspace-command-ok"}, 3)]),
        completion("已创建 hello.txt，目录外写入已被沙箱拒绝。"),
    ])
    requests = []

    async def create(**kwargs):
        requests.append(kwargs)
        return next(answers)

    client = MagicMock()
    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda self: client)
    executor = ProjectExecutor(store, model_factory=lambda: OpenAIChat(
        id="project-test", api_key="test-only", max_tokens=2000, context_window=32768))
    channels = MagicMock(send=AsyncMock())
    svc = ProjectService(store, channels, executor=executor)
    response = svc.post_chat(pid, "owner", "创建 hello.txt", "native", mode="execute")
    duplicate = svc.post_chat(pid, "owner", "创建 hello.txt", "native", mode="execute")
    assert duplicate["execution"]["execution_id"] == response["execution"]["execution_id"]
    assert len(svc._tasks) == 1
    await asyncio.gather(*list(svc._tasks.values()))
    record = store.executions(pid, "member")[0]
    assert record["status"] == "succeeded", record["error"]
    assert (root / "hello.txt").read_text(encoding="utf-8") == "修改成功"
    assert not outside.exists()
    assert record["native_run_id"] and record["agent_id"]
    completed = [tool for tool in record["tools"] if tool["type"] == "tool.completed"]
    assert len(completed) == 3
    assert completed[0]["ok"] and not completed[1]["ok"]
    assert completed[2]["ok"], completed[2]
    tool_requests = [request for request in requests if request.get("tools")]
    assert "workspace-command-ok" in tool_requests[-1]["messages"][-1]["content"]
    assert len(tool_requests) == 4
    assert store.outbox(pid, "owner")[0]["status"] == "sent"
    bot = [item for item in store.chat_feed(pid, "member")["messages"] if item["kind"] == "assistant"]
    assert len(bot) == 1 and "hello.txt" in bot[0]["content"]
    assert store.state(pid, "owner")["version"] == 0
    channels.send.assert_not_awaited()
    await svc.close()


def test_workspace_api_validates_roles_and_returns_execution_records(bound, monkeypatch):
    store, pid, root = bound
    svc = ProjectService(store, MagicMock())
    monkeypatch.setattr(deps, "project_service", svc)
    monkeypatch.setattr("reqflow.gateway.routes.projects.account", lambda request: request.headers.get("x-test-account", "owner"))
    app = FastAPI()

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    app.include_router(router)
    with TestClient(app) as client:
        path = f"/api/projects/{pid}"
        assert client.put(path + "/workspace", json={"path": str(root)}).json()["workspace_path"] == str(root.resolve())
        assert client.put(path + "/workspace", json={"path": str(root)}, headers={"x-test-account": "member"}).status_code == 403
        assert client.get(path + "/executions", headers={"x-test-account": "stranger"}).status_code == 403
        assert client.post(path + "/chat/messages", json={"content": "修改", "idempotency_key": "x", "mode": "unknown"}).status_code == 422
        store.post_chat(pid, "owner", "修改", "record", mode="execute")
        assert len(client.get(path + "/executions", headers={"x-test-account": "member"}).json()["executions"]) == 1


@pytest.mark.asyncio
async def test_shared_directory_executions_are_serial_and_failure_reaches_group(bound):
    store, first, root = bound
    second = store.create_project("owner", "另一项目群")["project_id"]
    store.bind_workspace(second, "owner", str(root))
    active = 0

    async def execute(context):
        nonlocal active
        active += 1
        assert active == 1
        await asyncio.sleep(.01)
        active -= 1
        raise RuntimeError("验证失败")

    svc = ProjectService(store, MagicMock(), executor=SimpleNamespace(execute=execute))
    for pid in (first, second):
        svc.post_chat(pid, "owner", "验证项目", pid, mode="execute")
    await asyncio.gather(*list(svc._tasks.values()))
    for pid in (first, second):
        assert store.executions(pid, "owner")[0]["status"] == "failed"
        assert "验证失败" in store.chat_feed(pid, "owner")["messages"][-1]["content"]
    await svc.close()
