"""Fact-note ingestion only generates useful pages; deletion removes active knowledge."""
import hashlib
import json
from unittest.mock import MagicMock

import pytest
from openai.types.chat import ChatCompletion

from reqflow.model.openai import OpenAIChat
from reqflow.projects.collaboration_models import WikiAnalysis, WikiCompilation, WikiPageInput
from reqflow.projects.models import ProjectError
from reqflow.projects.store import ProjectStore
from reqflow.projects.wiki_compiler import WikiCompiler


@pytest.fixture
def notes(tmp_path):
    store = ProjectStore(tmp_path / "projects.sqlite3")
    pid = store.create_project("owner", "事实记忆")["project_id"]
    path = tmp_path / "source.txt"
    data = "集团信息系统部负责信息系统建设，覆盖人事、财务、法务、采购和审批。".encode()
    path.write_bytes(data)
    doc = store.register_document(pid, "owner", path.name, path, hashlib.sha256(data).hexdigest(), len(data))
    store.finish_document(store.claim_document()["document_id"], content=data.decode())
    result = WikiCompilation(summary="记录部门职责", pages=[{
        "key": "information-systems", "title": "集团信息系统部", "content": data.decode(),
        "page_type": "entity", "source_refs": [doc["document_id"]],
    }])
    return store, pid, result


def test_delete_removes_page_from_graph_retrieval_and_vault_but_keeps_history(notes):
    store, pid, result = notes
    store.finish_wiki_job(store.claim_wiki_job()["job_id"], result)
    page = store.wiki_pages(pid, "owner")["pages"][0]
    root = store.export_library(pid)
    projected = root / "wiki/entities/information-systems.md"
    assert projected.is_file()
    other = store.create_project("owner", "另一个项目")["project_id"]
    with pytest.raises(ProjectError) as foreign:
        store.delete_wiki_page(other, "owner", page["page_id"], page["version"])
    assert foreign.value.status == 404
    with pytest.raises(ProjectError) as outsider:
        store.delete_wiki_page(pid, "outsider", page["page_id"], page["version"])
    assert outsider.value.status == 403
    with pytest.raises(ProjectError) as conflict:
        store.delete_wiki_page(pid, "owner", page["page_id"], 0)
    assert conflict.value.status == 409
    store.delete_wiki_page(pid, "owner", page["page_id"], page["version"])
    reopened = ProjectStore(store.path)
    active = reopened.wiki_pages(pid, "owner")
    assert active["pages"] == []
    assert all(node["id"] != page["page_id"] for node in active["graph"]["nodes"])
    assert not projected.exists()
    assert "information-systems" not in (root / "wiki/index.md").read_text(encoding="utf-8")
    query = reopened.begin_wiki_query(pid, "owner", "部门负责什么？", False)
    assert not any(s["ref"].startswith("wiki:") for s in query["sources"])
    assert query["pages"] == []
    assert reopened.wiki_revision(pid, "owner", page["page_id"], 1)["content"] == result.pages[0].content
    assert reopened.document_file(pid, "owner", result.pages[0].source_refs[0])[1].is_file()
    with pytest.raises(ProjectError) as removed:
        reopened.wiki_page(pid, "owner", page["page_id"])
    assert removed.value.status == 404


def test_delete_during_ingestion_cannot_restore_page(notes):
    store, pid, result = notes
    store.finish_wiki_job(store.claim_wiki_job()["job_id"], result)
    page = store.wiki_pages(pid, "owner")["pages"][0]
    store.request_wiki(pid, "owner")
    job = store.claim_wiki_job()
    store.delete_wiki_page(pid, "owner", page["page_id"], page["version"])
    store.finish_wiki_job(job["job_id"], result)
    assert store.wiki_job(pid, "owner", job["job_id"])["status"] == "superseded"
    rerun = store.claim_wiki_job()
    assert rerun["pages"] == []
    assert rerun["deleted_topics"] == [{"topic_key": "information-systems", "title": "集团信息系统部"}]
    with pytest.raises(ProjectError, match="不能.*恢复"):
        store.finish_wiki_job(rerun["job_id"], result)
    assert store.wiki_pages(pid, "owner")["pages"] == []


def completion(content=None, path=None, number=1):
    message = {"role": "assistant", "content": content}
    if path:
        message["tool_calls"] = [{"id": str(number), "type": "function", "function": {
            "name": "read_file", "arguments": json.dumps({"file_path": path}),
        }}]
    return ChatCompletion(id="fact-notes", created=1, model="test", object="chat.completion", choices=[{
        "index": 0, "finish_reason": "tool_calls" if path else "stop", "message": message,
    }])


@pytest.mark.asyncio
async def test_no_fact_topics_skips_editor_and_preserves_existing_notes(notes, monkeypatch):
    store, pid, result = notes
    store.finish_wiki_job(store.claim_wiki_job()["job_id"], result)
    page = store.wiki_pages(pid, "owner")["pages"][0]
    store.post_chat(pid, "owner", "@reqflow 整理需求", "repeat-request")
    job = store.claim_wiki_job()
    paths = ["index.md", "purpose.md", "schema.md", *job["snapshot"]["changed_paths"]]
    analysis = WikiAnalysis(summary="只有重复请求，没有新事实。", topics=[], source_refs=[])
    responses = iter([*[completion(path=path, number=i + 1) for i, path in enumerate(paths)],
                      completion(analysis.model_dump_json())])
    client = MagicMock()
    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        return next(responses)

    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    compiler = WikiCompiler(store, lambda: OpenAIChat(id="test", api_key="test", context_window=32768))
    output = await compiler.compile(job)
    assert len(calls) == len(paths) + 1
    assert output.pages == [] and output.reviews == []
    store.finish_wiki_job(job["job_id"], output)
    current = store.wiki_page(pid, "owner", page["page_id"])
    assert current["version"] == page["version"] and current["content"] == result.pages[0].content
    assert json.loads(store.wiki_job(pid, "owner", job["job_id"])["analysis"])["topics"] == []
    store.request_wiki(pid, "owner")
    unchanged = store.claim_wiki_job()
    assert unchanged["snapshot"]["changed_paths"] == []
    await compiler.compile(unchanged)
    assert len(calls) == len(paths) + 1


@pytest.mark.asyncio
async def test_policy_migration_rewrites_old_report_without_new_sources(notes, monkeypatch):
    store, pid, result = notes
    old = result.model_copy(deep=True)
    old.pages[0].content += "\n\n## 未确认\n缺少该部门与课题关系的书面依据。"
    store.finish_wiki_job(store.claim_wiki_job()["job_id"], old)
    page = store.wiki_pages(pid, "owner")["pages"][0]
    store.request_wiki(pid, "owner", reason="fact_notes_policy_updated")
    job = store.claim_wiki_job()
    assert job["snapshot"]["changed_paths"] == []
    paths = ["index.md", "purpose.md", "schema.md", "wiki/entities/information-systems.md", *[s["path"] for s in job["sources"]]]
    analysis = WikiAnalysis(summary="保留部门职责，去掉原笔记的审核段落。", topics=["集团信息系统部"], source_refs=result.pages[0].source_refs)
    responses = iter([*[completion(path=path, number=i + 1) for i, path in enumerate(paths)],
                      completion(analysis.model_dump_json()), completion(path="index.md"),
                      completion(path="analysis.json", number=2), completion(result.model_dump_json())])
    client = MagicMock()

    async def create(**kwargs):
        return next(responses)

    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    output = await WikiCompiler(store, lambda: OpenAIChat(id="test", api_key="test", context_window=32768)).compile(job)
    store.finish_wiki_job(job["job_id"], output)
    current = store.wiki_page(pid, "owner", page["page_id"])
    assert current["version"] == 2 and current["content"] == result.pages[0].content
    assert "未确认" in store.wiki_revision(pid, "owner", page["page_id"], 1)["content"]


def test_manual_notes_and_custom_rules_survive_migration(notes):
    store, pid, result = notes
    ref = result.pages[0].source_refs[0]
    page = store.save_wiki_page(pid, "owner", WikiPageInput(title="团队决定", content="人工确认的事实", source_refs=[ref]).model_dump())
    store.save_wiki_settings(pid, "owner", {"purpose": "团队知识", "schema": "保留团队用语", "version": 0})
    reopened = ProjectStore(store.path)
    assert reopened.wiki_pages(pid, "owner")["settings"]["schema"] == "保留团队用语"
    assert reopened.wiki_page(pid, "owner", page["page_id"])["origin"] == "manual"
    assert reopened.wiki_revision(pid, "owner", page["page_id"], 1)["content"] == "人工确认的事实"


def test_old_builtin_rules_are_upgraded_without_changing_custom_rules(notes):
    from reqflow.projects.wiki_knowledge import DEFAULT_SCHEMA, LEGACY_SCHEMA

    store, pid, _ = notes
    store.save_wiki_settings(pid, "owner", {"purpose": "保留目标", "schema": LEGACY_SCHEMA, "version": 0})
    settings = ProjectStore(store.path).wiki_pages(pid, "owner")["settings"]
    assert settings["schema"] == DEFAULT_SCHEMA and settings["purpose"] == "保留目标"
    assert settings["version"] == 1
