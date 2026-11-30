"""Native work views share records, permissions and durable versions."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from reqflow.gateway import deps
from reqflow.gateway.routes import project_collaboration, projects
from reqflow.projects.models import ProjectError
from reqflow.projects.service import ProjectService
from reqflow.projects.store import ProjectStore


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "governance.sqlite3")
    pid = store.create_project("owner", "协作项目")["project_id"]
    member = store.add_member(pid, "owner", {"display_name": "成员", "role": "member", "account_id": "member"})
    other = store.create_project("owner", "独立项目")["project_id"]
    feishu = store.feishu_project("owner", "app", "chat")["project_id"]
    service = ProjectService(store, SimpleNamespace())
    monkeypatch.setattr(deps, "project_service", service)
    monkeypatch.setattr(project_collaboration, "account", lambda request: request.headers.get("x-test-account", "owner"))
    app = FastAPI()

    @app.exception_handler(ProjectError)
    async def error(request: Request, exc: ProjectError):
        return JSONResponse({"detail": str(exc)}, exc.status)

    app.include_router(project_collaboration.router)
    app.include_router(projects.router)
    with TestClient(app) as client:
        yield SimpleNamespace(store=store, pid=pid, other=other, feishu=feishu,
                              member=member, client=client, url=f"/api/projects/{pid}")
    asyncio.run(service.close())


def test_task_versions_dates_and_project_assignees(workspace):
    w = workspace
    result = w.client.post(w.url + "/work-items", json={"title": "交付", "assignee": w.member["member_id"],
                                                        "start_date": "2026-11-25", "due_date": "2026-12-02"})
    assert result.status_code == 201, result.text
    item = result.json()
    path = w.url + "/work-items/" + item["item_id"]
    updated = w.client.put(path, json={"title": "交付", "status": "done", "version": 1})
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2
    assert w.client.put(path, json={"title": "旧编辑", "version": 1}).status_code == 409
    assert w.client.delete(path + "?version=1").status_code == 409
    assert w.client.post(w.url + "/work-items", json={"title": "日期倒序", "start_date": "2026-12-02", "due_date": "2026-11-25"}).status_code == 422
    foreign = w.store.detail(w.other, "owner")["members"][0]["member_id"]
    assert w.client.post(w.url + "/work-items", json={"title": "越界负责人", "assignee": foreign}).status_code == 400
    assert w.client.put(f"/api/projects/{w.other}/work-items/{item['item_id']}", json={"title": "越界", "version": 2}).status_code == 404
    assert ProjectStore(w.store.path).work_items(w.pid, "member")[0]["status"] == "done"
    assert w.client.delete(path + "?version=2").status_code == 200
    assert w.client.get(w.url + "/work-items").json()["items"] == []


def test_notes_templates_have_versions_scope_and_idempotency(workspace):
    w = workspace
    note = w.client.post(w.url + "/notes", json={"title": "目标", "body": "支持多人协作", "pinned": True}).json()
    task = w.client.post(w.url + "/work-items", json={"title": "已完成任务", "status": "done", "due_date": "2026-01-01"}).json()
    assert note["version"] == 1
    assert w.client.put(w.url + "/notes/" + note["note_id"], json={"title": "更新", "version": 1}).json()["version"] == 2
    assert w.client.put(w.url + "/notes/" + note["note_id"], json={"title": "旧编辑", "version": 1}).status_code == 409
    template = w.client.post(w.url + "/templates", json={"name": "本项目模板"}).json()
    assert w.client.post(w.url + "/templates", headers={"x-test-account": "member"}, json={"name": "成员模板"}).status_code == 403
    apply = {"template_id": template["template_id"], "idempotency_key": "apply-once"}
    assert w.client.post(w.url + "/templates/apply", json=apply).json() == {"tasks": 1, "notes": 1}
    assert w.client.post(w.url + "/templates/apply", json=apply).json() == {"tasks": 1, "notes": 1}
    assert len(w.store.work_items(w.pid, "owner")) == 2
    copied = next(t for t in w.store.work_items(w.pid, "owner") if t["item_id"] != task["item_id"])
    assert copied["status"] == "todo" and copied["due_date"] is None and copied["assignee"] is None
    assert w.client.post(f"/api/projects/{w.other}/templates/apply", json=apply).status_code == 404
    assert w.client.post(w.url + "/templates/apply", json={**apply, "template_id": "builtin:research"}).status_code == 409
    assert w.client.delete(w.url + f"/notes/{note['note_id']}?version=2").status_code == 200


@pytest.mark.parametrize("path", ["work-items", "dashboard", "notes", "documents", "wiki", "templates", "library/query"])
def test_collaboration_requires_current_membership_and_native_channel(workspace, path):
    w = workspace
    assert w.client.get(w.url + "/" + path, headers={"x-test-account": "stranger"}).status_code == 403
    assert w.client.get(f"/api/projects/{w.feishu}/{path}").status_code == 409
    w.store.remove_chat_member(w.pid, "owner", w.member["member_id"])
    assert w.client.get(w.url + "/" + path, headers={"x-test-account": "member"}).status_code == 403


def test_dashboard_counts_real_project_actions_without_other_projects(workspace):
    w = workspace
    w.store.post_chat(w.pid, "member", "参与讨论", "message")
    w.store.post_chat(w.other, "owner", "其他项目", "elsewhere")
    w.client.post(w.url + "/work-items", json={"title": "逾期", "due_date": "2026-01-01"})
    w.client.post(w.url + "/work-items", json={"title": "完成", "status": "done"})
    result = w.client.get(w.url + "/dashboard").json()
    assert result["total_tasks"] == 2 and result["tasks"] == {"todo": 1, "done": 1}
    assert result["overdue"] == 1 and result["messages"] == 1 and result["active_members"] == 2
    assert sum(d["count"] for d in result["daily"]) == 3
    assert next(m for m in result["members"] if m["member_id"] == w.member["member_id"])["messages"] == 1


def test_document_http_upload_download_limits_and_access(workspace, monkeypatch):
    w = workspace
    route = w.url + "/documents"
    response = w.client.post(route, files={"file": ("需求.txt", "项目需要导出".encode(), "text/plain")})
    assert response.status_code == 201, response.text
    document = response.json()
    assert "content" not in document and document["status"] == "pending"
    assert len(w.client.get(route).json()["documents"]) == 1
    download = route + "/" + document["document_id"] + "/download"
    assert w.client.get(download).content == "项目需要导出".encode()
    assert "attachment" in w.client.get(download).headers["content-disposition"]
    assert w.client.get(download, headers={"x-test-account": "stranger"}).status_code == 403
    assert w.client.get(f"/api/projects/{w.other}/documents/{document['document_id']}/download").status_code == 404
    assert w.client.post(route, files={"file": ("需求.txt", "项目需要导出".encode())}).json()["document_id"] == document["document_id"]
    assert w.client.post(route, files={"file": ("empty.txt", b"")}).status_code == 400
    assert w.client.post(route, files={"file": ("program.exe", b"bad")}).status_code == 400
    assert w.client.post(route, files={"file": ("../escape.txt", b"bad")}).status_code == 400
    monkeypatch.setattr(project_collaboration.settings, "upload_max_size_mb", 1)
    assert w.client.post(route, files={"file": ("large.txt", b"x" * (1024 * 1024 + 1))}).status_code == 413
    assert not list(w.store.library_root(w.pid).glob("*.upload"))
    assert w.client.delete(route + "/" + document["document_id"], headers={"x-test-account": "member"}).status_code == 403
    assert w.client.delete(route + "/" + document["document_id"]).status_code == 200
    assert not list((w.store.library_root(w.pid) / "raw/sources").iterdir())


def test_wiki_http_version_history_and_invalid_sources(workspace):
    w = workspace
    route = w.url + "/wiki/pages"
    created = w.client.post(route, json={"title": "项目概述", "content": "支持多人讨论"})
    assert created.status_code == 201, created.text
    page = created.json()
    assert w.client.put(route + "/" + page["page_id"], json={"title": "项目概述", "content": "更新后的概述", "version": 1}).status_code == 200
    assert w.client.get(route + "/" + page["page_id"] + "/revisions/1").json()["content"] == "支持多人讨论"
    assert w.client.get(f"/api/projects/{w.other}/wiki/pages/{page['page_id']}").status_code == 404
    assert w.client.post(route, json={"title": "伪造", "content": "错误", "source_refs": ["doc_other"]}).status_code == 400
    assert w.client.get(w.url + "/library/query", params={"action": "read", "path": "../outside"}).status_code == 403
    item = route + "/" + page["page_id"]
    assert w.client.delete(item, params={"version": 1}).status_code == 409
    assert w.client.delete(item, params={"version": 2}, headers={"x-test-account": "outsider"}).status_code == 403
    assert w.client.delete(item, params={"version": 2}).status_code == 200
    assert w.client.get(item).status_code == 404
    assert w.client.get(w.url + "/wiki").json()["pages"] == []
    assert w.client.get(item + "/revisions/1").json()["content"] == "支持多人讨论"


def test_knowledge_query_is_queued_persistently_and_returns_before_model_work(workspace):
    import asyncio

    from reqflow.projects.collaboration_models import WikiAnswer
    from reqflow.projects.library_worker import ProjectLibraryWorker

    w = workspace
    note = w.client.post(w.url + "/notes", json={"title": "决策依据", "body": "项目使用原生 Agent。"}).json()
    response = w.client.post(w.url + "/wiki/query", json={"question": "使用什么 Agent？"})
    assert response.status_code == 202 and response.json()["status"] == "pending"
    reopened = ProjectStore(w.store.path)
    query = reopened.claim_wiki_query()
    assert query["query_id"] == response.json()["query_id"]
    worker = ProjectLibraryWorker(reopened)
    async def answer(snapshot):
        assert snapshot["sources"][0]["title"] == "决策依据"
        return WikiAnswer(answer="项目使用原生 Agent。[1]", source_refs=[f"note:{note['note_id']}:1"])
    worker.query_runner = SimpleNamespace(answer=answer)
    asyncio.run(worker.answer(query))
    saved = w.client.get(w.url + "/wiki/queries").json()["queries"][0]
    assert saved["status"] == "succeeded" and saved["citations"][0]["title"] == "决策依据"
    with reopened.connection() as db:
        assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
    assert w.client.post(f"/api/projects/{w.feishu}/wiki/query", json={"question": "跨渠道读取"}).status_code != 202
    assert w.client.get(w.url + "/wiki/queries", headers={"x-test-account": "outsider"}).status_code == 403


def test_wiki_rule_updates_require_manager_and_queue_maintenance(workspace):
    w = workspace
    w.client.post(w.url + "/notes", json={"title": "资料", "body": "保留原话"})
    rule = {"purpose": "管理项目记忆", "schema": "按实体和概念分类", "version": 0}
    assert w.client.put(w.url + "/wiki/settings", json=rule, headers={"x-test-account": "member"}).status_code == 403
    response = w.client.put(w.url + "/wiki/settings", json=rule)
    assert response.status_code == 200 and response.json()["version"] == 1
    assert w.client.put(w.url + "/wiki/settings", json=rule).status_code == 409
    lint = w.client.post(w.url + "/wiki/lint", json={})
    assert lint.status_code == 202
    assert w.store.claim_wiki_job()["reason"] == "knowledge_lint"
