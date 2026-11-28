"""Stable group numbers grant registered users member access to one channel."""
import re
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import accounts, auth, deps
from reqflow.gateway.routes import projects as routes
from reqflow.projects.models import ProjectError
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def groups(tmp_path):
    store = ProjectStore(tmp_path / "groups.sqlite3")
    native = store.create_project("owner", "研发群")
    feishu = store.feishu_project("owner", "app", "external-chat")
    return store, native, feishu


def test_group_numbers_are_unique_stable_and_backfilled(groups):
    store, native, feishu = groups
    assert all(re.fullmatch(r"[1-9][0-9]{7}", group["group_code"]) for group in (native, feishu))
    assert native["group_code"] != feishu["group_code"]
    with store.connection() as db:
        db.execute("DROP INDEX project_group_code")
        db.execute("ALTER TABLE projects DROP COLUMN group_code")
    migrated = ProjectStore(store.path)
    codes = {group["project_id"]: group["group_code"] for group in migrated.list_projects("owner")}
    assert len(set(codes.values())) == 2
    assert all(re.fullmatch(r"[1-9][0-9]{7}", code) for code in codes.values())
    assert codes == {group["project_id"]: group["group_code"] for group in ProjectStore(store.path).list_projects("owner")}


def test_join_is_idempotent_and_removed_members_cannot_rejoin(groups):
    store, native, feishu = groups
    with ThreadPoolExecutor(max_workers=2) as pool:
        joined = list(pool.map(lambda _: store.join_group("member", native["group_code"]), range(2)))
    assert all(group["role"] == "member" for group in joined)
    pid = native["project_id"]
    member = next(row for row in store.detail(pid, "owner")["members"] if row["account_id"] == "member")
    store.post_chat(pid, "member", "通过群号加入后发言", "first")
    with pytest.raises(ProjectError) as denied:
        store.detail(feishu["project_id"], "member")
    assert denied.value.status == 403
    store.remove_chat_member(pid, "owner", member["member_id"])
    with pytest.raises(ProjectError, match="移出"):
        store.join_group("member", native["group_code"])
    with store.connection() as db:
        db.execute("UPDATE projects SET channel='archived' WHERE project_id=?", (pid,))
    with pytest.raises(ProjectError) as archived:
        store.join_group("another", native["group_code"])
    assert archived.value.status == 404


def test_join_route_requires_registered_identity_and_cannot_escalate(groups, monkeypatch):
    store, native, feishu = groups
    accounts.store().create_account("joiner", "test-password")
    monkeypatch.setattr(deps, "project_service", ProjectService(store, MagicMock()))
    monkeypatch.setattr(routes, "account", lambda request: request.headers.get("x-test-account", "joiner"))
    app = FastAPI()
    app.middleware("http")(auth.token_middleware)

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, exc.status)

    app.include_router(routes.router)
    with TestClient(app) as client:
        body = {"group_code": native["group_code"]}
        assert client.post("/api/projects/join", json={**body, "role": "owner"}).status_code == 422
        assert client.post("/api/projects/join", json=body, headers={"x-test-account": "unregistered"}).status_code == 403
        assert client.post("/api/projects/join", json={"group_code": "not-a-code"}).status_code == 422
        unknown = next(str(n) for n in range(10000000, 10000100) if str(n) not in (native["group_code"], feishu["group_code"]))
        assert client.post("/api/projects/join", json={"group_code": unknown}).status_code == 404
        joined = client.post("/api/projects/join", json=body)
        assert joined.status_code == 200 and joined.json()["role"] == "member"
        assert client.post("/api/projects/join", json=body).status_code == 200
        assert client.get(f"/api/projects/{native['project_id']}/chat/messages").status_code == 200
        assert client.put(f"/api/projects/{native['project_id']}/workspace", json={"path": None}).status_code == 403
        external = client.post("/api/projects/join", json={"group_code": feishu["group_code"]})
        assert external.status_code == 200 and external.json()["channel"] == "feishu"
        assert client.get(f"/api/projects/{feishu['project_id']}/chat/messages").status_code == 409
        monkeypatch.setenv("GATEWAY_AUTH", "true")
        assert client.post("/api/projects/join", json=body).status_code == 401
