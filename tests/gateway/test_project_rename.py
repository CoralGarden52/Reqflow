"""Project names persist independently of approved state and retain management checks."""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import deps
from reqflow.gateway.routes.projects import router
from reqflow.projects.models import ProjectError
from reqflow.projects.store import ProjectStore


@pytest.fixture
def project(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    pid = store.create_project("owner", "原名称", "保留项目说明")["project_id"]
    for role in ("manager", "member"):
        store.add_member(pid, "owner", {"display_name": role, "role": role, "account_id": role})
    monkeypatch.setattr(deps, "project_service", SimpleNamespace(store=store))
    monkeypatch.setattr("reqflow.gateway.routes.projects.account", lambda request: request.headers.get("x-test-account", "owner"))
    app = FastAPI()

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    app.include_router(router)
    with TestClient(app) as client:
        yield store, pid, client


def test_rename_persists_for_members_and_updates_the_live_cursor(project):
    store, pid, client = project
    before = store.update_cursor(pid, "member")
    for role, name in (("owner", "研发项目"), ("manager", "竞品分析")):
        response = client.patch(f"/api/projects/{pid}", json={"name": f"  {name}  "}, headers={"x-test-account": role})
        assert response.status_code == 200
        assert response.json()["name"] == name
        assert response.json()["description"] == "保留项目说明"
    restored = ProjectStore(store.path)
    assert restored.detail(pid, "member")["name"] == "竞品分析"
    assert restored.list_projects("member")[0]["name"] == "竞品分析"
    assert restored.state(pid, "owner") == {"version": 0, "objects": []}
    after = store.update_cursor(pid, "member")
    assert after["event_seq"] > before["event_seq"]
    assert after["chat_seq"] == before["chat_seq"]
    with store.connection() as db:
        events = db.execute("SELECT payload FROM project_events WHERE project_id=? AND kind='project_renamed' ORDER BY seq", (pid,)).fetchall()
    assert [json.loads(row[0])["previous_name"] for row in events] == ["原名称", "研发项目"]


def test_rename_rejects_invalid_names_and_unauthorized_accounts(project):
    store, pid, client = project
    path = f"/api/projects/{pid}"
    for body in ({}, {"name": ""}, {"name": "   "}, {"name": "a" * 121}, {"name": None}, {"name": "新名称", "channel": "feishu"}):
        assert client.patch(path, json=body).status_code == 422
    for account in ("member", "stranger"):
        assert client.patch(path, json={"name": "越权"}, headers={"x-test-account": account}).status_code == 403
    assert client.patch("/api/projects/missing", json={"name": "新名称"}).status_code == 403
    assert store.detail(pid, "owner")["name"] == "原名称"
    with store.connection() as db:
        db.execute("UPDATE members SET active=0 WHERE project_id=? AND account_id='manager'", (pid,))
    assert client.patch(path, json={"name": "越权"}, headers={"x-test-account": "manager"}).status_code == 403
    with store.connection() as db:
        db.execute("UPDATE projects SET channel='archived' WHERE project_id=?", (pid,))
    assert client.patch(path, json={"name": "归档不能改"}).status_code == 409
    assert store.detail(pid, "owner")["name"] == "原名称"
