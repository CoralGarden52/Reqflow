"""Online documents preserve edits, history and project-scoped collaboration."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import deps
from reqflow.gateway.routes import project_collaboration
from reqflow.projects.models import ProjectError
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def documents(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    project = store.create_project("owner", "文档协作")["project_id"]
    member = store.add_member(project, "owner", {"display_name": "编辑者", "role": "member", "account_id": "member"})
    other = store.create_project("owner", "另一项目")["project_id"]
    service = ProjectService(store, SimpleNamespace())
    monkeypatch.setattr(deps, "project_service", service)
    monkeypatch.setattr(project_collaboration, "account", lambda request: request.headers.get("x-test-account", "owner"))
    app = FastAPI()

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, exc.status)

    app.include_router(project_collaboration.router)
    with TestClient(app) as client:
        yield SimpleNamespace(store=store, client=client, project=project, other=other, member=member,
                              url=f"/api/projects/{project}/document-pages")
    asyncio.run(service.close())


def test_edits_conflict_without_overwriting_and_restore_creates_new_history(documents):
    w = documents
    created = w.client.post(w.url, json={"title": "需求说明", "content": "# 初始内容\n\n需要评审。"})
    assert created.status_code == 201, created.text
    page = created.json()
    path = w.url + "/" + page["page_id"]
    body = {"title": "需求说明", "content": "成员已确认范围", "version": 1}
    assert w.client.put(path, json=body, headers={"x-test-account": "member"}).json()["version"] == 2
    assert w.client.put(path, json={**body, "content": "过期的本地修改"}).status_code == 409
    assert w.client.get(path).json()["content"] == "成员已确认范围"
    assert w.client.put(path, json={**body, "version": 2}).json()["version"] == 2
    old = w.client.get(path + "/revisions/1").json()
    assert old["content"] == "# 初始内容\n\n需要评审。"
    assert w.client.post(path + "/restore", json={"revision": 1, "version": 1}).status_code == 409
    restored = w.client.post(path + "/restore", json={"revision": 1, "version": 2})
    assert restored.status_code == 200, restored.text
    assert restored.json()["version"] == 3 and restored.json()["content"] == old["content"]
    assert w.client.get(path + "/revisions/2").json()["content"] == "成员已确认范围"
    reopened = ProjectStore(w.store.path)
    assert reopened.document_page(w.project, "owner", page["page_id"])["version"] == 3
    exported = w.client.get(path + "/export")
    assert exported.status_code == 200 and "初始内容" in exported.text
    assert "attachment" in exported.headers["content-disposition"]
    assert w.client.put(path, json={"title": "", "content": "", "version": 3}).status_code == 422


def test_permissions_threads_and_revisions_are_checked_on_every_request(documents):
    w = documents
    member = {"x-test-account": "member"}
    page = w.client.post(w.url, json={"title": "评审", "content": "需要确认接口"}).json()
    path = w.url + "/" + page["page_id"]
    access = w.client.put(path + "/access", json={"member_access": "comment", "version": 1})
    assert access.status_code == 200, access.text
    assert not w.client.get(path, headers=member).json()["can_edit"]
    assert w.client.put(path, headers=member, json={"title": "覆盖", "content": "", "version": 2}).status_code == 403
    assert w.client.put(path + "/access", headers=member, json={"member_access": "edit", "version": 2}).status_code == 403
    comment = w.client.post(path + "/comments", headers=member,
                            json={"body": "这个接口的负责人是谁？", "quote": "确认接口", "version": 1})
    assert comment.status_code == 201, comment.text
    thread = comment.json()
    reply = {"body": "由后端团队负责", "parent_id": thread["comment_id"], "version": 2}
    assert w.client.post(path + "/comments", json=reply).status_code == 201
    resolved = path + "/comments/" + thread["comment_id"]
    assert w.client.patch(resolved, json={"resolved": True}).status_code == 200
    assert w.client.post(path + "/comments", json=reply).status_code == 409
    assert w.client.patch(resolved, headers=member, json={"resolved": False}).status_code == 200
    assert len(w.client.get(path + "/comments").json()["comments"]) == 2
    w.client.put(path + "/access", json={"member_access": "view", "version": 2})
    assert w.client.post(path + "/comments", headers=member, json={"body": "不能评论", "version": 3}).status_code == 403
    assert w.client.patch(resolved, headers=member, json={"resolved": True}).status_code == 403
    foreign = f"/api/projects/{w.other}/document-pages/{page['page_id']}"
    for suffix in ("", "/comments", "/revisions/1", "/export"):
        assert w.client.get(foreign + suffix).status_code == 404
        assert w.client.get(path + suffix, headers={"x-test-account": "stranger"}).status_code == 403
    other_page = w.client.post(w.url, json={"title": "另一文档"}).json()
    assert w.client.post(w.url + "/" + other_page["page_id"] + "/comments", json=reply).status_code == 404
    w.store.remove_chat_member(w.project, "owner", w.member["member_id"])
    assert w.client.get(path, headers=member).status_code == 403


def test_archive_and_knowledge_sources_keep_document_versions(documents):
    w = documents
    page = w.client.post(w.url, json={"title": "产品方案", "content": "产品采用按量计费"}).json()
    path = w.url + "/" + page["page_id"]
    assert len(w.client.get(w.url).json()["pages"]) == 1
    assert w.store.collaboration_dashboard(w.project, "owner")["documents"] == 1
    with w.store.read_connection() as db:
        sources = w.store._library_sources(db, w.project)
        source = next(s for s in sources if s["ref"] == f"document:{page['page_id']}:1")
        assert source["content"] == "产品采用按量计费"
        assert not w.store._library_sources(db, w.other)
        assert db.execute("SELECT count(*) FROM project_wiki_jobs").fetchone()[0] == 0
    assert w.client.delete(path + "?version=1", headers={"x-test-account": "member"}).status_code == 403
    assert w.client.delete(path + "?version=2").status_code == 409
    assert w.client.delete(path + "?version=1").status_code == 200
    assert w.client.get(w.url).json()["pages"] == []
    assert w.store.collaboration_dashboard(w.project, "owner")["documents"] == 0
    assert w.client.get(path).status_code == 404
    assert w.client.get(path + "/revisions/1").json()["content"] == "产品采用按量计费"
    with w.store.read_connection() as db:
        assert not w.store._library_sources(db, w.project)


def test_saving_invalidates_knowledge_citations_without_starting_model_work(documents):
    w = documents
    page = w.client.post(w.url, json={"title": "计费规则", "content": "采用按量计费"}).json()
    ref = f"document:{page['page_id']}:1"
    wiki = w.client.post(f"/api/projects/{w.project}/wiki/pages",
                         json={"title": "计费", "content": "按量计费", "source_refs": [ref]}).json()
    changed = w.client.put(w.url + "/" + page["page_id"],
                           json={"title": "计费规则", "content": "改为订阅制", "version": 1})
    assert changed.status_code == 200 and changed.json()["viewer_account_id"] == "owner"
    assert w.store.wiki_page(w.project, "owner", wiki["page_id"])["stale"] == 1
    with w.store.read_connection() as db:
        assert db.execute("SELECT count(*) FROM project_wiki_jobs").fetchone()[0] == 0
    w.store.export_library(w.project)
    projection = w.store.library_root(w.project) / "raw" / "sources" / (page["page_id"] + ".extracted.md")
    assert "改为订阅制" in projection.read_text(encoding="utf-8")


def test_simultaneous_writers_cannot_both_commit_the_same_base_version(documents):
    w = documents
    page = w.client.post(w.url, json={"title": "共同编辑", "content": "初始内容"}).json()

    def save(content):
        try:
            value = w.store.update_document_page(w.project, "owner", page["page_id"],
                                                 {"title": "共同编辑", "content": content, "version": 1})
            return value["content"]
        except ProjectError as error:
            assert error.status == 409
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save, ["成员 A 的修改", "成员 B 的修改"]))
    successful = [result for result in results if result is not None]
    assert len(successful) == 1
    current = w.store.document_page(w.project, "owner", page["page_id"])
    assert current["version"] == 2 and current["content"] == successful[0]
    assert len(current["revisions"]) == 2


def test_document_review_activity_is_scoped_to_its_project(documents):
    w = documents
    page = w.client.post(w.url, json={"title": "评审活动"}).json()
    w.client.post(w.url + "/" + page["page_id"] + "/comments", headers={"x-test-account": "member"},
                  json={"body": "参与评审", "version": 1})
    dashboard = w.store.collaboration_dashboard(w.project, "owner")
    assert dashboard["active_members"] == 2
    assert sum(day["count"] for day in dashboard["daily"]) == 2
    assert w.store.collaboration_dashboard(w.other, "owner")["documents"] == 0
    assert w.store.collaboration_dashboard(w.other, "owner")["active_members"] == 0
