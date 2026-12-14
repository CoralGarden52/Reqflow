"""Behavior contracts for persistent, evolving project knowledge."""
import hashlib
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from openai.types.chat import ChatCompletion

from reqflow.model.openai import OpenAIChat
from reqflow.projects.collaboration_models import WikiAnswer, WikiCompilation, WikiPageInput
from reqflow.projects.models import ProjectError, Proposal
from reqflow.projects.store import ProjectStore
from reqflow.projects.wiki_compiler import WikiCompiler
from reqflow.projects.wiki_query import WikiQueryRunner, retrieve_sources


@pytest.fixture
def knowledge(tmp_path):
    store = ProjectStore(tmp_path / "project.sqlite3")
    pid = store.create_project("owner", "项目记忆")["project_id"]
    return SimpleNamespace(store=store, pid=pid, root=tmp_path)


def document(w, title, content):
    path = w.root / "upload"
    data = content.encode()
    path.write_bytes(data)
    record = w.store.register_document(w.pid, "owner", title, path, hashlib.sha256(data).hexdigest(), len(data))
    w.store.finish_document(w.store.claim_document()["document_id"], content=content)
    return record["document_id"]


def compile_result(refs, conflict=False):
    return WikiCompilation.model_validate({"summary": "更新身份知识", "overview": "项目采用身份认证，登录方式尚待确认。",
        "pages": [{"key": "authentication", "title": "身份认证", "content": "需要认证，参见 [[sso|单点登录]]。", "page_type": "concept", "tags": ["身份"], "source_refs": refs},
                  {"key": "sso", "title": "单点登录", "content": "两份资料对是否使用单点登录存在分歧。" if conflict else "使用单点登录。", "page_type": "requirement", "source_refs": refs}],
        "relations": [{"from_key": "authentication", "to_key": "sso", "kind": "defines", "description": "认证包含单点登录能力。", "source_refs": refs}],
        "reviews": [{"kind": "conflict", "title": "登录方式存在分歧", "detail": "最初要求单点登录，新增资料要求仅密码登录，需要负责人确认。", "page_keys": ["sso"], "source_refs": refs}] if conflict else []})


@pytest.mark.asyncio
async def test_new_evidence_updates_same_nodes_and_preserves_conflict_across_restart(knowledge):
    w = knowledge
    first = document(w, "产品需求.txt", "使用单点登录")
    job = w.store.claim_wiki_job()
    w.store.finish_wiki_job(job["job_id"], compile_result([first]))
    original = {p["topic_key"]: p for p in w.store.wiki_pages(w.pid, "owner")["pages"]}
    second = document(w, "现场反馈.txt", "只使用密码登录，不支持单点登录")
    next_job = w.store.claim_wiki_job()
    assert next_job["snapshot"]["changed_paths"] == [f"raw/sources/{second}.extracted.md"]
    w.store.finish_wiki_job(next_job["job_id"], compile_result([first, second], conflict=True))
    reopened = ProjectStore(w.store.path)
    data = reopened.wiki_pages(w.pid, "owner")
    assert len(data["pages"]) == 2
    assert all(p["version"] == 2 and p["page_id"] == original[p["topic_key"]]["page_id"] for p in data["pages"])
    assert data["reviews"][0]["status"] == "open"
    assert {edge["kind"] for edge in data["graph"]["edges"]} >= {"defines", "cites"}
    page = reopened.wiki_page(w.pid, "owner", original["sso"]["page_id"])
    assert "分歧" in page["content"] and page["backlinks"] and page["related"]
    assert reopened.wiki_revision(w.pid, "owner", page["page_id"], 1)["content"] == "使用单点登录。"
    reopened.resolve_wiki_review(w.pid, "owner", data["reviews"][0]["review_id"], {"status": "resolved", "comment": "已记录，等待单独确认业务方案"})
    assert reopened.wiki_pages(w.pid, "owner")["reviews"][0]["comment"].startswith("已记录")
    reopened.request_wiki(w.pid, "owner")
    unchanged = reopened.claim_wiki_job()
    def no_model():
        raise AssertionError("Unchanged sources must not spend a model call")
    result = await WikiCompiler(reopened, no_model).compile(unchanged)
    reopened.finish_wiki_job(unchanged["job_id"], result)
    assert result.pages == [] and len(reopened.wiki_pages(w.pid, "owner")["pages"]) == 2


def test_vault_has_typed_pages_yaml_raw_inputs_query_assets_and_rebuildable_indexes(knowledge):
    w = knowledge
    ref = document(w, "需求.md", "# 需求\n\n支持单点登录")
    w.store.finish_wiki_job(w.store.claim_wiki_job()["job_id"], compile_result([ref]))
    query = w.store.begin_wiki_query(w.pid, "owner", "采用什么认证？", False)
    w.store.finish_wiki_query(query, WikiAnswer(answer="资料要求单点登录。[1]", source_refs=[ref]))
    vault = w.store.export_library(w.pid)
    assert vault.joinpath("raw/sources", ref + ".md").read_text(encoding="utf-8").startswith("# 需求")
    assert vault.joinpath("raw/sources", ref + ".extracted.md").is_file()
    for directory in ("entities", "concepts", "sources", "queries", "synthesis", "comparisons"):
        assert vault.joinpath("wiki", directory).is_dir()
    for file in ("purpose.md", "schema.md", "wiki/index.md", "wiki/log.md", "wiki/overview.md", ".llm-wiki/graph.json", ".llm-wiki/reviews.json", ".obsidian/app.json"):
        assert vault.joinpath(file).is_file()
    content = vault.joinpath("wiki/concepts/authentication.md").read_text(encoding="utf-8")
    assert content.startswith("---\n") and 'type: "concept"' in content and 'sources: [' in content and "[[sso" in content
    answer = vault.joinpath(f"wiki/queries/{query['query_id']}.md").read_text(encoding="utf-8")
    assert "单点登录" in answer and ref in answer
    vault.joinpath("wiki/index.md").unlink()
    own_file = vault / "wiki/concepts/private-note.md"
    own_file.write_text("keep external file", encoding="utf-8")
    assert w.store.export_library(w.pid).joinpath("wiki/index.md").is_file() and own_file.exists()
    w.store.request_wiki(w.pid, "owner")
    assert all(not s["ref"].startswith("query:") for s in w.store.claim_wiki_job()["sources"])


def test_graph_lint_and_manual_protection_survive_new_sources_and_deletion(knowledge):
    w = knowledge
    first = document(w, "一.txt", "认证")
    w.store.finish_wiki_job(w.store.claim_wiki_job()["job_id"], compile_result([first]))
    page = w.store.wiki_pages(w.pid, "owner")["pages"][0]
    updated = w.store.save_wiki_page(w.pid, "owner", WikiPageInput(title="人工知识", content="保持此内容。[[missing-node]]\n`[[not-a-link]]`",
        version=page["version"], source_refs=[first]).model_dump(), page["page_id"])
    second = document(w, "二.txt", "新增说明")
    w.store.finish_wiki_job(w.store.claim_wiki_job()["job_id"], compile_result([first, second]))
    assert w.store.wiki_page(w.pid, "owner", updated["page_id"])["content"] == updated["content"]
    w.store.save_wiki_page(w.pid, "owner", WikiPageInput(title="人工知识", content="另一条同名记录").model_dump())
    data = w.store.wiki_pages(w.pid, "owner")
    assert any(r["kind"] == "manual_update" for r in data["reviews"])
    assert {issue["kind"] for issue in data["issues"]} >= {"duplicate", "no_source", "broken_link"}
    assert not any("not-a-link" in issue["detail"] for issue in data["issues"])
    w.store.delete_document(w.pid, "owner", first)
    data = w.store.wiki_pages(w.pid, "owner")
    assert any(edge["stale"] for edge in data["graph"]["edges"] if edge["kind"] == "defines")
    assert any(issue["kind"] == "stale" for issue in data["issues"])


def test_invalid_relation_rolls_back_and_project_membership_is_enforced(knowledge):
    w = knowledge
    ref = document(w, "一.txt", "认证")
    job = w.store.claim_wiki_job()
    result = compile_result([ref])
    result.relations[0].to_key = "foreign-project-node"
    with pytest.raises(ProjectError, match="端点"):
        w.store.finish_wiki_job(job["job_id"], result)
    assert not w.store.wiki_pages(w.pid, "owner")["pages"]
    for operation in (lambda: w.store.wiki_pages(w.pid, "outsider"),
                      lambda: w.store.begin_wiki_query(w.pid, "outsider", "问题", False),
                      lambda: w.store.resolve_wiki_review(w.pid, "outsider", "unknown", {"status": "resolved", "comment": "x"})):
        with pytest.raises(ProjectError) as error:
            operation()
        assert error.value.status == 403
    feishu = w.store.feishu_project("owner", "app", "chat")["project_id"]
    with pytest.raises(ProjectError):
        w.store.wiki_pages(feishu, "owner")


def test_rules_change_discards_running_snapshot_and_rebuilds_source_cache(knowledge):
    w = knowledge
    ref = document(w, "一.txt", "认证")
    job = w.store.claim_wiki_job()
    settings = w.store.save_wiki_settings(w.pid, "owner", {"purpose": "聚焦身份", "schema": "概念与实体", "version": 0})
    with pytest.raises(ProjectError) as conflict:
        w.store.save_wiki_settings(w.pid, "owner", {"purpose": "旧版本", "schema": "旧规则", "version": 0})
    assert conflict.value.status == 409
    w.store.finish_wiki_job(job["job_id"], compile_result([ref]))
    assert w.store.wiki_job(w.pid, "owner", job["job_id"])["status"] == "superseded"
    rerun = w.store.claim_wiki_job()
    assert rerun["settings"]["version"] == settings["version"] and len(rerun["snapshot"]["changed_paths"]) == 1


def test_original_chat_and_native_extracted_memory_are_distinct_sources(knowledge):
    w = knowledge
    message = w.store.post_chat(w.pid, "owner", "必须支持多人协作", "message")
    job = w.store.claim_wiki_job()
    assert any(s["ref"].startswith("chat:") and message["message"]["inbox_message_id"] in s["content"] for s in job["sources"])
    w.store.finish_wiki_job(job["job_id"], WikiCompilation(summary="记录本次讨论"))
    run = w.store.post_chat(w.pid, "owner", "@reqflow 整理需求", "request")["run"]
    context = w.store.begin_run(run["run_id"])
    w.store.save_result(run["run_id"], context, Proposal(summary="成员要求多人协作"))
    sources = w.store.claim_wiki_job()["sources"]
    assert any(s["ref"].startswith("memory:discussion:") for s in sources)
    assert any(s["ref"].startswith("chat:") for s in sources)


def completion(content=None, path=None, number=1):
    message = {"role": "assistant", "content": content}
    if path:
        message["tool_calls"] = [{"id": str(number), "type": "function", "function": {"name": "read_file", "arguments": json.dumps({"file_path": path})}}]
    return ChatCompletion(id="wiki-query-test", created=1, model="test", object="chat.completion", choices=[{
        "index": 0, "finish_reason": "tool_calls" if path else "stop", "message": message}])


@pytest.mark.asyncio
async def test_native_query_reads_persistent_knowledge_then_sources_and_keeps_citations(knowledge, monkeypatch):
    w = knowledge
    a = document(w, "一.txt", "需要单点登录")
    b = document(w, "二.txt", "只支持密码登录")
    w.store.finish_wiki_job(w.store.claim_wiki_job()["job_id"], compile_result([a, b], conflict=True))
    query = w.store.begin_wiki_query(w.pid, "owner", "认证有哪些分歧？", False)
    selected = retrieve_sources(query)
    assert selected[0]["path"].startswith("wiki/")
    paths = [s["path"] for s in selected]
    output = WikiAnswer(answer="两份资料对登录方式存在分歧，需要项目负责人确认。[1][2]", source_refs=[a, b])
    answers = iter([completion(path="index.md"), *[completion(path=path, number=i + 2) for i, path in enumerate(paths)], completion(output.model_dump_json())])
    client = MagicMock()
    async def create(**kwargs):
        return next(answers)
    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    result = await WikiQueryRunner(w.store, lambda: OpenAIChat(id="test", api_key="test", max_tokens=4000, context_window=32768), embedding_factory=lambda path: None).answer(query)
    w.store.finish_wiki_query(query, result)
    history = ProjectStore(w.store.path).wiki_queries(w.pid, "owner")
    assert history[0]["status"] == "succeeded" and len(history[0]["citations"]) == 2
    assert history[0]["citations"][0]["excerpt"] == "需要单点登录"
    sources_only = w.store.begin_wiki_query(w.pid, "owner", "原文怎么说", True)
    assert all(not s["path"].startswith("wiki/") for s in sources_only["sources"])
    w.store.recover_library()
    assert w.store.wiki_queries(w.pid, "owner")[0]["status"] == "pending"
    claimed = w.store.claim_wiki_query()
    assert claimed["query_id"] == sources_only["query_id"] and claimed["account_id"] == "owner"
    with w.store.connection() as db:
        assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ['{"answer":"缺少分隔符" "source_refs":[]}', '{"answer":"错误引用","source_refs":["index.md"]}'])
async def test_native_query_repairs_invalid_json_or_refs_before_persisting(knowledge, monkeypatch, invalid):
    w = knowledge
    ref = document(w, "来源.txt", "项目使用原生 Agent")
    query = w.store.begin_wiki_query(w.pid, "owner", "使用什么 Agent？", True)
    responses = iter([completion(path="index.md"), completion(path=f"raw/sources/{ref}.extracted.md", number=2),
                      completion(invalid), completion(WikiAnswer(answer="项目使用原生 Agent。[1]", source_refs=[ref]).model_dump_json())])
    client = MagicMock()
    requests = []
    async def create(**kwargs):
        requests.append(kwargs)
        return next(responses)
    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    answer = await WikiQueryRunner(w.store, lambda: OpenAIChat(id="test", api_key="test", context_window=32768), embedding_factory=lambda path: None).answer(query)
    assert answer.source_refs == [ref] and len(requests) == 4
    assert any("校验错误" in str(message.get("content")) for message in requests[-1]["messages"])
    assert requests[0]["messages"][0]["content"] == requests[-1]["messages"][0]["content"]


def test_schema_six_existing_pages_and_originals_migrate_without_losing_history(knowledge):
    w = knowledge
    ref = document(w, "一.txt", "旧资料")
    w.store.finish_wiki_job(w.store.claim_wiki_job()["job_id"], compile_result([ref]))
    root = w.store.library_root(w.pid)
    (root / "originals").mkdir()
    (root / "raw/sources" / (ref + ".txt")).replace(root / "originals" / (ref + ".txt"))
    with sqlite3.connect(w.store.path) as db:
        for table in ("project_wiki_pages", "project_wiki_revisions"):
            db.execute(f"ALTER TABLE {table} DROP COLUMN page_type")
            db.execute(f"ALTER TABLE {table} DROP COLUMN tags")
        db.execute("PRAGMA user_version=6")
    reopened = ProjectStore(w.store.path)
    page = reopened.wiki_pages(w.pid, "owner")["pages"][0]
    assert reopened.wiki_revision(w.pid, "owner", page["page_id"], 1)["content"]
    assert reopened.document_file(w.pid, "owner", ref)[1].read_text(encoding="utf-8") == "旧资料"
    reopened.export_library(w.pid)
    assert (root / "raw/sources" / (ref + ".txt")).read_text(encoding="utf-8") == "旧资料"
    with reopened.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 7
    job = reopened.claim_wiki_job()
    reopened.finish_wiki_job(job["job_id"], compile_result([ref]))
    page = reopened.wiki_page(w.pid, "owner", page["page_id"])
    revision = reopened.wiki_revision(w.pid, "owner", page["page_id"], 2)
    assert revision["page_type"] == page["page_type"]
    assert revision["tags"] == page["tags"]
    assert revision["content"] == page["content"]
    reopened.save_wiki_page(w.pid, "owner", {
        "version": 2, "title": page["title"], "content": "人工更新旧知识", "source_refs": [ref],
        "page_type": "concept", "tags": ["升级验证"],
    }, page["page_id"])
    revision = reopened.wiki_revision(w.pid, "owner", page["page_id"], 3)
    assert revision["content"] == "人工更新旧知识"
    assert revision["page_type"] == "concept" and revision["tags"] == ["升级验证"]
    assert reopened.wiki_revision(w.pid, "owner", page["page_id"], 1)["content"]
