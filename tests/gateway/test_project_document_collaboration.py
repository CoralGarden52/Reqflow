"""Contracts for document ACLs, live review metadata and public read links."""
import asyncio
import base64
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pycrdt import Doc, Text
from starlette.websockets import WebSocketDisconnected

from reqflow.gateway import deps
from reqflow.gateway.document_collaboration import DocumentCollaborationService, ProjectDocumentChannel
from reqflow.gateway.routes import document_collaboration, project_collaboration
from reqflow.projects.models import ProjectError
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def collaboration(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    project = store.create_project("owner", "文档评审") ["project_id"]
    member = store.add_member(project, "owner", {"display_name": "评审者", "role": "member", "account_id": "member"})
    service = ProjectService(store, SimpleNamespace())
    monkeypatch.setattr(deps, "project_service", service)
    monkeypatch.setattr(project_collaboration, "account", lambda request: request.headers.get("x-test-account", "owner"))
    monkeypatch.setattr(document_collaboration, "account", lambda request: request.headers.get("x-test-account", "owner"))
    app = FastAPI()

    @app.exception_handler(ProjectError)
    async def handle_project_error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, exc.status)

    app.include_router(project_collaboration.router)
    app.include_router(document_collaboration.router)
    app.include_router(document_collaboration.public_router)
    with TestClient(app) as client:
        yield SimpleNamespace(store=store, client=client, project=project, member=member,
                              documents=f"/api/projects/{project}/document-pages")


def test_acl_anchors_mentions_suggestions_and_notifications(collaboration):
    w = collaboration
    page = w.client.post(w.documents, json={"title": "方案", "content": "需要确认接口"}).json()
    path = f"{w.documents}/{page['page_id']}"
    response = w.client.put(path + "/acl", json={"assignments": [{"member_id": w.member["member_id"], "access": "suggest"}]})
    assert response.status_code == 200, response.text
    acl = {item["member_id"]: item for item in response.json()["members"]}
    assert acl[w.member["member_id"]]["access"] == "suggest"
    assert acl[w.member["member_id"]]["can_change"] == 1
    assert acl["mem_owner"]["can_change"] == 0 if "mem_owner" in acl else any(not item["can_change"] for item in acl.values())

    member_headers = {"x-test-account": "member"}
    comment = w.client.post(path + "/comments", headers=member_headers, json={
        "body": "请确认负责人", "quote": "确认接口", "version": 1,
        "anchor_from": "AQID", "anchor_to": "BAUG", "mentions": ["owner"],
    })
    assert comment.status_code == 201, comment.text
    comment_row = next(item for item in w.client.get(path + "/comments").json()["comments"]
                       if item["comment_id"] == comment.json()["comment_id"])
    assert comment_row["anchor_from"] == "AQID" and comment_row["anchor_to"] == "BAUG"
    suggestions = w.client.post(path + "/suggestions", headers=member_headers, json={
        "anchor_from": "AQID", "anchor_to": "BAUG", "quote": "确认接口", "replacement": "定义接口负责人",
    })
    assert suggestions.status_code == 201, suggestions.text
    assert w.client.get(path + "/suggestions").json()["suggestions"][0]["status"] == "pending"
    notices = w.client.get(path + "/notifications").json()["notifications"]
    assert {notice["kind"] for notice in notices} >= {"comment", "suggestion"}
    assert all(notice["page_id"] == page["page_id"] for notice in notices)


def test_public_links_are_read_only_revocable_and_scoped_to_one_document(collaboration):
    w = collaboration
    page = w.client.post(w.documents, json={"title": "公开方案", "content": "可公开阅读"}).json()
    other = w.client.post(w.documents, json={"title": "内部方案", "content": "不可通过同一链接读取"}).json()
    path = f"{w.documents}/{page['page_id']}"
    created = w.client.post(path + "/public-link", json={})
    assert created.status_code == 201, created.text
    token = created.json()["url_token"]
    public = w.client.get(f"/api/public-documents/{token}")
    assert public.status_code == 200 and public.json()["content"] == "可公开阅读"
    assert w.client.get(f"/api/public-documents/{token}/attachments/unknown").status_code == 404
    assert w.client.get("/api/public-documents/not-a-token").status_code == 404
    assert w.client.delete(path + "/public-link").status_code == 200
    assert w.client.get(f"/api/public-documents/{token}").status_code == 404
    assert w.client.get(f"{w.documents}/{other['page_id']}").json()["content"] == "不可通过同一链接读取"


def test_document_tree_rejects_cycles_and_body_put_stops_after_yjs_init(collaboration):
    w = collaboration
    parent = w.client.post(w.documents, json={"title": "目录"}).json()
    child = w.client.post(w.documents, json={"title": "子文档"}).json()
    parent_path = f"{w.documents}/{parent['page_id']}"
    child_path = f"{w.documents}/{child['page_id']}"
    assert w.client.post(child_path + "/move", json={"parent_page_id": parent["page_id"]}).status_code == 200
    assert w.client.post(parent_path + "/move", json={"parent_page_id": child["page_id"]}).status_code == 422
    w.store.mark_document_initialized(w.project, "owner", parent["page_id"])
    blocked = w.client.put(parent_path, json={"title": "目录", "content": "绕过协作", "version": 1})
    assert blocked.status_code == 409


def test_yjs_updates_survive_room_cleanup_and_gateway_restart(tmp_path):
    async def run():
        store = ProjectStore(tmp_path / "projects.sqlite3")
        project = store.create_project("owner", "Yjs 持久化")["project_id"]
        page = store.create_document_page(project, "owner", {"title": "正文", "content": "旧内容"})
        service = DocumentCollaborationService(ProjectService(store, SimpleNamespace()))
        await service.start()
        client = Doc()
        text = client.get("default", type=Text)
        text.insert(0, "共同内容")
        first_update = client.get_update()
        initialized = await service.initialize(project, "owner", page["page_id"], base64.b64encode(first_update).decode())
        assert initialized["accepted"] is True
        previous_state = client.get_state()
        text.insert(len(text), " 已同步")
        update = client.get_update(previous_state)
        current_state = client.get_state()
        await service.project(project, "owner", page["page_id"], "共同内容 已同步",
                              base64.b64encode(update).decode(), base64.b64encode(current_state).decode())
        await service.close()

        restarted = DocumentCollaborationService(ProjectService(store, SimpleNamespace()))
        await restarted.start()
        room = await restarted.rooms.get_room(restarted._room_name(project, page["page_id"]))
        assert str(room.ydoc.get("default", type=Text)) == "共同内容 已同步"
        await restarted.close()

    asyncio.run(run())


def test_yjs_storage_does_not_change_project_database_schema_version(tmp_path):
    database = tmp_path / "governance.sqlite3"
    store = ProjectStore(database)
    project = store.create_project("owner", "Project", "")
    page = store.create_document_page(project["project_id"], "owner", {
        "title": "Page", "content": "# Persistent project schema",
    })

    async def run():
        service = DocumentCollaborationService(SimpleNamespace(store=store))
        await service.start()
        try:
            document = Doc()
            document.get("default", type=Text).insert(0, "Yjs update")
            initialized = await service.initialize(
                project["project_id"], "owner", page["page_id"],
                base64.b64encode(document.get_update()).decode(),
            )
            assert initialized["accepted"] is True
            assert store.document_page(project["project_id"], "owner", page["page_id"])["content"] == "# Persistent project schema"
        finally:
            await service.close()

    asyncio.run(run())
    with sqlite3.connect(database) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 8
        assert db.execute("SELECT 1 FROM projects WHERE project_id=?", (project["project_id"],)).fetchone()
    assert (tmp_path / "document-collaboration.sqlite3").exists()


def test_yjs_projection_accepts_yjs_state_vector_order(tmp_path):
    async def run():
        store = ProjectStore(tmp_path / "projects.sqlite3")
        project = store.create_project("owner", "Yjs 状态向量")["project_id"]
        page = store.create_document_page(project, "owner", {"title": "正文", "content": ""})
        service = DocumentCollaborationService(ProjectService(store, SimpleNamespace()))
        await service.start()
        try:
            editor = Doc(client_id=1)
            text = editor.get("default", type=Text)
            text.insert(0, "A")
            initial_update = editor.get_update()
            initialized = await service.initialize(
                project, "owner", page["page_id"], base64.b64encode(initial_update).decode(),
            )
            assert initialized["accepted"] is True

            room = await service.rooms.get_room(service._room_name(project, page["page_id"]))
            peer = Doc(client_id=2)
            peer.apply_update(initial_update)
            peer_text = peer.get("default", type=Text)
            peer_text.insert(len(peer_text), "B")
            peer_update = peer.get_update(editor.get_state())
            await room.ystore.write(peer_update)
            room.ydoc.apply_update(peer_update)
            editor.apply_update(peer_update)

            text.insert(len(text), "C")
            update = editor.get_update(room.ydoc.get_state())
            yjs_state_vector = b"\x02\x02\x01\x01\x02"
            assert editor.get_state() != yjs_state_vector
            await service.project(
                project, "owner", page["page_id"], str(text),
                base64.b64encode(update).decode(), base64.b64encode(yjs_state_vector).decode(),
            )
            assert store.document_page(project, "owner", page["page_id"])["content"] == "ABC"
        finally:
            await service.close()

    asyncio.run(run())


def test_read_only_member_cannot_initialize_or_mutate_yjs_state(tmp_path):
    async def run():
        store = ProjectStore(tmp_path / "projects.sqlite3")
        project = store.create_project("owner", "只读协作")["project_id"]
        member = store.add_member(project, "owner", {
            "display_name": "只读成员", "role": "member", "account_id": "viewer",
        })
        page = store.create_document_page(project, "owner", {"title": "正文", "content": "原始正文"})
        store.set_document_acl(project, "owner", page["page_id"], [
            {"member_id": member["member_id"], "access": "view"},
        ])
        service = DocumentCollaborationService(ProjectService(store, SimpleNamespace()))
        await service.start()
        try:
            malicious = Doc()
            malicious.get("default", type=Text).insert(0, "未经授权")
            denied = await service.initialize(
                project, "viewer", page["page_id"], base64.b64encode(malicious.get_update()).decode(),
            )
            assert denied == {"accepted": False, "initialized": False}

            owner_doc = Doc()
            owner_doc.get("default", type=Text).insert(0, "已授权内容")
            initialized = await service.initialize(
                project, "owner", page["page_id"], base64.b64encode(owner_doc.get_update()).decode(),
            )
            assert initialized["accepted"] is True

            readonly = await service.initialize(
                project, "viewer", page["page_id"], base64.b64encode(malicious.get_update()).decode(),
            )
            assert readonly["accepted"] is False and readonly["initialized"] is True
            shared = Doc()
            shared.apply_update(base64.b64decode(readonly["state_update"]))
            assert str(shared.get("default", type=Text)) == "已授权内容"
        finally:
            await service.close()

    asyncio.run(run())


def test_read_only_websocket_drops_sync_step2_and_rejects_document_updates():
    async def run():
        class FakeWebSocket:
            def __init__(self):
                self.messages = [
                    {"type": "websocket.receive", "bytes": b"\x00\x01\x02\x00\x00"},
                    {"type": "websocket.receive", "bytes": b"\x00\x02\x00\x00"},
                ]
                self.closed = None

            async def receive(self):
                return self.messages.pop(0)

            async def close(self, code, reason):
                self.closed = (code, reason)

            async def send_bytes(self, data):
                raise WebSocketDisconnected("socket already closed")

        websocket = FakeWebSocket()
        store = SimpleNamespace(document_page=lambda *args: {"can_edit": False})
        service = SimpleNamespace(store=store)
        channel = ProjectDocumentChannel(websocket, service, "project", "page", "viewer", "room", False)
        try:
            await channel.__anext__()
        except StopAsyncIteration:
            pass
        else:
            raise AssertionError("Read-only channel accepted a Yjs update")
        assert websocket.closed == (4403, "Document edit access revoked")
        await channel.send(b"late broadcast")

    asyncio.run(run())


def test_active_editor_websocket_closes_immediately_after_document_acl_revocation():
    async def run():
        class FakeWebSocket:
            def __init__(self):
                self.messages = [{"type": "websocket.receive", "bytes": b"\x00\x01\x02\x00\x00"}]
                self.closed = None

            async def receive(self):
                return self.messages.pop(0)

            async def close(self, code, reason):
                self.closed = (code, reason)

        access = iter((False, True))
        store = SimpleNamespace(document_page=lambda *args: {"can_edit": next(access)})
        service = SimpleNamespace(store=store)
        websocket = FakeWebSocket()
        channel = ProjectDocumentChannel(websocket, service, "project", "page", "editor", "room", True)
        try:
            await channel.__anext__()
        except StopAsyncIteration:
            pass
        else:
            raise AssertionError("An editor kept using the room after edit access was revoked")
        assert websocket.closed == (4403, "Document edit access revoked")

    asyncio.run(run())
