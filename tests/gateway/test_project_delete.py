"""Native group deletion removes all project data, files, and connections safely."""
import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import deps
from reqflow.gateway.routes.projects import router
from reqflow.projects.models import ProjectError
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def project_env(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    created = store.create_project("owner", "待删除群", "测试站内群删除")
    pid = created["project_id"]
    for role in ("manager", "member"):
        store.add_member(pid, "owner", {"display_name": role, "role": role, "account_id": role})
    monkeypatch.setattr(deps, "project_service", SimpleNamespace(store=store))
    monkeypatch.setattr(deps, "document_collaboration", None)
    monkeypatch.setattr("reqflow.gateway.routes.projects.account", lambda request: request.headers.get("x-test-account", "owner"))
    app = FastAPI()

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    app.include_router(router)
    with TestClient(app) as client:
        yield store, pid, client


def test_delete_native_group_cleans_db_files_and_connections(project_env, tmp_path):
    store, pid, client = project_env
    other = store.create_project("owner", "保留群")["project_id"]
    store.post_chat(pid, "owner", "第一条群消息", "msg-1")
    store.save_work_item(
        pid, "owner",
        {"title": "任务一", "description": "", "status": "todo", "priority": "medium",
         "assignee": None, "start_date": None, "due_date": None},
    )
    store.save_note(pid, "owner", {"title": "记事", "body": "内容", "color": "amber", "pinned": False})
    page = store.create_document_page(pid, "owner", {"title": "文档一", "content": "正文"})
    root_comment = store.add_document_comment(
        pid, "owner", page["page_id"],
        {"body": "主评论", "quote": "正文", "version": 1, "parent_id": None},
    )
    store.add_document_comment(
        pid, "member", page["page_id"],
        {"body": "回复评论", "quote": "正文", "version": 1, "parent_id": root_comment["comment_id"]},
    )
    store.create_document_public_link(pid, "owner", page["page_id"])
    staged = tmp_path / "sample.txt"
    staged.write_text("hello", encoding="utf-8")
    store.register_document(pid, "owner", "sample.txt", staged, "a" * 64, 5)
    (store.agent_runtime.root / pid / "sessions").mkdir(parents=True, exist_ok=True)
    (store.agent_runtime.root / pid / "sessions" / "main.json").write_text("{}", encoding="utf-8")
    store.request_connection(pid, "owner", other)

    response = client.delete(f"/api/projects/{pid}", headers={"x-test-account": "owner"})
    assert response.status_code == 200
    assert response.json() == {"deleted": True, "project_id": pid}
    assert [p["project_id"] for p in store.list_projects("owner", "reqflow")] == [other]
    assert not store.library_root(pid).exists()
    assert not (store.agent_runtime.root / pid).exists()
    with store.read_connection() as db:
        assert db.execute("SELECT 1 FROM projects WHERE project_id=?", (pid,)).fetchone() is None
        assert db.execute("SELECT 1 FROM project_connections WHERE project_a=? OR project_b=?", (pid, pid)).fetchone() is None
        revoked = db.execute("SELECT 1 FROM project_events WHERE project_id=? AND kind='connection_revoked'", (other,)).fetchone()
        assert revoked is not None


def test_delete_rejects_unauthorized_roles_non_native_channels_and_busy_workers(project_env):
    store, pid, client = project_env
    for account in ("member", "stranger"):
        assert client.delete(f"/api/projects/{pid}", headers={"x-test-account": account}).status_code == 403
    assert client.delete("/api/projects/missing").status_code == 403

    with store.connection() as db:
        db.execute("UPDATE members SET active=0 WHERE project_id=? AND account_id='manager'", (pid,))
    assert client.delete(f"/api/projects/{pid}", headers={"x-test-account": "manager"}).status_code == 403

    with store.connection() as db:
        db.execute("UPDATE members SET active=1 WHERE project_id=? AND account_id='manager'", (pid,))
        db.execute(
            "INSERT INTO project_worker_jobs(job_id,kind,source_id,project_id,generation,status,available_at,owner,lease_until,created_at) "
            "VALUES('job_1','governance','run_1',?,'0','running',0,'worker',?,0)",
            (pid, time.time() + 60),
        )
    assert client.delete(f"/api/projects/{pid}", headers={"x-test-account": "manager"}).status_code == 409

    with store.connection() as db:
        db.execute("DELETE FROM project_worker_jobs WHERE project_id=?", (pid,))
    assert client.delete(f"/api/projects/{pid}", headers={"x-test-account": "manager"}).status_code == 200

    feishu_pid = store.feishu_project("owner", "tenant", "chat_1")["project_id"]
    assert client.delete(f"/api/projects/{feishu_pid}", headers={"x-test-account": "owner"}).status_code == 409
    with store.connection() as db:
        db.execute("UPDATE projects SET channel='archived' WHERE project_id=?", (feishu_pid,))
    assert client.delete(f"/api/projects/{feishu_pid}", headers={"x-test-account": "owner"}).status_code == 409


def test_service_delete_project_cancels_inflight_tasks(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    svc = ProjectService(store, channel_manager=SimpleNamespace())
    pid = store.create_project("owner", "运行中群")["project_id"]
    run = store.post_chat(pid, "owner", "@ReqFlow 整理一下", "run-1")["run"]

    async def scenario():
        cancelled = asyncio.Event()

        async def running():
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        svc._tasks[run["run_id"]] = asyncio.create_task(running())
        await asyncio.sleep(0)
        result = await svc.delete_project(pid, "owner")
        assert result == {"deleted": True, "project_id": pid}
        assert cancelled.is_set()
        assert store.list_projects("owner", "reqflow") == []

    asyncio.run(scenario())
