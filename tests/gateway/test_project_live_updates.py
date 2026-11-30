"""Live project invalidations follow durable commits and preserve access control."""
import asyncio
import json
import threading
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import auth, deps
from reqflow.gateway.channels.base import ChannelType, Message
from reqflow.gateway.routes.projects import router
from reqflow.projects.models import ProjectError
from reqflow.projects.store import ProjectStore
from reqflow.projects.updates import project_update_stream


@pytest.fixture
def project(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    project_id = store.create_project("owner", "实时项目")["project_id"]
    return store, project_id


class Connected:
    async def is_disconnected(self):
        return False


def data(event):
    return json.loads(next(line[6:] for line in event.splitlines() if line.startswith("data: ")))


@pytest.mark.asyncio
async def test_only_committed_writes_wake_listeners(project):
    store, pid = project
    with store.updates.listen() as changed:
        store.post_chat(pid, "owner", "已提交", "one")
        await asyncio.wait_for(changed.wait(), 1)
        changed.clear()
        store.chat_feed(pid, "owner")
        with pytest.raises(RuntimeError):
            with store.connection() as db:
                db.execute("UPDATE projects SET name='rolled back' WHERE project_id=?", (pid,))
                raise RuntimeError("rollback")
        await asyncio.sleep(0)
        assert not changed.is_set()
        assert store.detail(pid, "owner")["name"] == "实时项目"


@pytest.mark.asyncio
async def test_feishu_commit_cannot_push_native_group_content(project):
    store, pid = project
    stream = project_update_stream(Connected(), store, pid, "owner")
    assert (await anext(stream)).startswith("retry:")
    initial = data(await anext(stream))
    pending = asyncio.create_task(anext(stream))
    try:
        other = store.create_project("owner", "其他项目")["project_id"]
        store.post_chat(other, "owner", "其他项目不能泄露", "other")
        await asyncio.sleep(0)
        assert not pending.done()
        await asyncio.to_thread(store.ingest, Message(
            ChannelType.FEISHU, "oc_qa", "ou_test", "飞书成员", "来自飞书的新讨论", "om_live",
            metadata={"tenant_key": "cli_qa"}), "")
        await asyncio.sleep(.02)
        assert not pending.done()
        await asyncio.to_thread(store.post_chat, pid, "owner", "本站内群的新讨论", "native")
        event = await asyncio.wait_for(pending, 1)
        assert "event: project.updated" in event
        assert data(event)["chat_seq"] > initial["chat_seq"]
        assert set(data(event)) == {"chat_seq", "event_seq"}
        assert "来自飞书" not in event and "其他项目" not in event
        assert store.chat_feed(pid, "owner")["messages"][0]["source_channel"] == "reqflow"
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await stream.aclose()


@pytest.mark.asyncio
async def test_resume_and_heartbeat_recover_external_writes_without_replaying_old_cursor(project, monkeypatch):
    store, pid = project
    cursor = store.update_cursor(pid, "owner")
    stream = project_update_stream(Connected(), store, pid, "owner",
                                   after=f"{cursor['event_seq']}:{cursor['chat_seq']}", heartbeat=.02)
    await anext(stream)
    peer = ProjectStore(store.path)
    checked = threading.Event()
    read_cursor = store.update_cursor

    def observed_cursor(*args):
        result = read_cursor(*args)
        checked.set()
        return result

    monkeypatch.setattr(store, "update_cursor", observed_cursor)
    waiting = asyncio.create_task(anext(stream))
    assert await asyncio.to_thread(checked.wait, 1)
    peer.post_chat(pid, "owner", "另一个进程写入", "external")
    assert (await asyncio.wait_for(waiting, 1)).startswith(": keepalive")
    assert "project.updated" in await asyncio.wait_for(anext(stream), 1)
    await stream.aclose()


@pytest.mark.asyncio
async def test_member_removal_closes_stream_without_pushing_new_content(project):
    store, pid = project
    member = store.add_member(pid, "owner", {"account_id": "member", "display_name": "成员", "role": "member"})
    stream = project_update_stream(Connected(), store, pid, "member")
    await anext(stream)
    await anext(stream)
    store.remove_chat_member(pid, "owner", member["member_id"])
    assert "event: access_revoked" in await asyncio.wait_for(anext(stream), 1)
    with pytest.raises(StopAsyncIteration):
        await anext(stream)


def test_stream_endpoint_rejects_nonmembers_and_unauthenticated_users(project, monkeypatch):
    store, pid = project
    import reqflow.gateway.routes.projects as routes
    monkeypatch.setattr(deps, "project_service", SimpleNamespace(store=store))
    monkeypatch.setattr(routes, "account", lambda request: "outsider")
    app = FastAPI()
    app.middleware("http")(auth.token_middleware)

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, exc.status)

    app.include_router(router)
    with TestClient(app) as client:
        assert client.get(f"/api/projects/{pid}/events/stream").status_code == 403
        monkeypatch.setenv("GATEWAY_AUTH", "true")
        assert client.get(f"/api/projects/{pid}/events/stream").status_code == 401
