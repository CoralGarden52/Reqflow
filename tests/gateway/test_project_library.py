"""Document ingestion and native Wiki compilation preserve project isolation."""
import hashlib
import json
from unittest.mock import MagicMock

import pytest
from openai.types.chat import ChatCompletion

from reqflow.model.openai import OpenAIChat
from reqflow.projects.collaboration_models import NoteInput, WikiAnalysis, WikiCompilation, WikiPageInput
from reqflow.projects.document_parser import extract_document
from reqflow.projects.knowledge_reader import ProjectKnowledgeReader
from reqflow.projects.library_tools import ProjectLibraryTools, query_library
from reqflow.projects.library_worker import ProjectLibraryWorker
from reqflow.projects.models import ProjectError, Proposal
from reqflow.projects.store import ProjectStore
from reqflow.projects.wiki_compiler import WikiCompiler


@pytest.fixture
def library(tmp_path):
    store = ProjectStore(tmp_path / "project.sqlite3")
    pid = store.create_project("owner", "项目知识库")["project_id"]
    return store, pid


def upload(store, pid, tmp_path, text="必须支持单点登录", name="需求.txt"):
    data = text.encode("utf-8")
    staged = tmp_path / "staged-upload"
    staged.write_bytes(data)
    result = store.register_document(pid, "owner", name, staged, hashlib.sha256(data).hexdigest(), len(data))
    staged.unlink(missing_ok=True)
    return result


def ready(store, pid, tmp_path, text="必须支持单点登录"):
    document = upload(store, pid, tmp_path, text)
    claimed = store.claim_document()
    store.finish_document(claimed["document_id"], content=text)
    return document


def compilation(ref, content="支持单点登录", key="authentication"):
    return WikiCompilation.model_validate({"summary": "更新身份认证说明", "pages": [
        {"key": key, "title": "身份认证", "content": content, "source_refs": [ref]}]})


@pytest.mark.asyncio
async def test_document_ingestion_native_glob_grep_read_and_projection_recovery(library, tmp_path):
    store, pid = library
    text = "\n".join(f"第{i}行 支持登录" for i in range(250))
    document = upload(store, pid, tmp_path, text)
    duplicate = upload(store, pid, tmp_path, text, "同样的需求.txt")
    assert duplicate["document_id"] == document["document_id"]
    await ProjectLibraryWorker(store).parse(store.claim_document())
    assert store.documents(pid, "owner")[0]["status"] == "ready"
    matches = await query_library(store, pid, "owner", "glob", ".", "raw/sources/*.md", 0, 100)
    assert document["document_id"] in matches["output"]
    result = await query_library(store, pid, "owner", "grep", ".", "第20行", 0, 100)
    assert "第20行 支持登录" in result["output"]
    result = await query_library(store, pid, "owner", "read", "raw/sources/" + document["document_id"] + ".extracted.md", "", 200, 10)
    assert "第190行" in result["output"] and "第0行" not in result["output"]
    root = store.export_library(pid)
    (root / "wiki/index.md").unlink()
    assert store.export_library(pid).joinpath("wiki/index.md").is_file()
    original, path = store.document_file(pid, "owner", document["document_id"])
    assert path.read_text(encoding="utf-8") == text and original["name"] == "需求.txt"


@pytest.mark.asyncio
async def test_native_library_tools_deny_path_workdir_glob_and_symlink_escape(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("other-project-secret", encoding="utf-8")
    (root / "safe.md").write_text("project-data", encoding="utf-8")
    tools = ProjectLibraryTools(root)
    assert set(tools.functions) == {"read_file", "glob", "grep"}
    assert "project-data" in await tools.read_file("safe.md")
    for read in (tools.read_file("../secret.txt"), tools.read_file(str(outside)),
                 tools.read_file("secret.txt", work_dir=str(tmp_path)),
                 tools.glob("../*.txt"), tools.glob(str(tmp_path / "*.txt")), tools.grep("secret", "..")):
        with pytest.raises(PermissionError):
            await read
    link = root / "outside-link"
    try:
        link.symlink_to(tmp_path / "another-project", target_is_directory=True)
    except OSError:
        pytest.skip("Creating symbolic links requires host privileges")
    for operation in (tools.read_file("outside-link/secret.txt"), tools.glob("**/*"), tools.grep("secret")):
        with pytest.raises(PermissionError):
            await operation


def test_wiki_versions_manual_protection_and_cross_project_sources(library, tmp_path):
    store, pid = library
    document = ready(store, pid, tmp_path)
    job = store.claim_wiki_job()
    store.finish_wiki_job(job["job_id"], compilation(document["document_id"]))
    page = store.wiki_pages(pid, "owner")["pages"][0]
    manual = store.save_wiki_page(pid, "owner", WikiPageInput(title="人工确认的内容", content="保留人工编辑", version=1,
                                                           source_refs=[document["document_id"]]).model_dump(), page["page_id"])
    assert manual["version"] == 2 and manual["origin"] == "manual"
    store.request_wiki(pid, "owner")
    store.finish_wiki_job(store.claim_wiki_job()["job_id"], compilation(document["document_id"], "不能覆盖"))
    assert store.wiki_page(pid, "owner", page["page_id"])["content"] == "保留人工编辑"
    assert store.wiki_revision(pid, "owner", page["page_id"], 1)["content"] == "支持单点登录"
    with pytest.raises(ProjectError) as conflict:
        store.save_wiki_page(pid, "owner", WikiPageInput(title="冲突", content="旧版本", version=1).model_dump(), page["page_id"])
    assert conflict.value.status == 409
    other = store.create_project("owner", "另一个项目")["project_id"]
    with pytest.raises(ProjectError):
        store.save_wiki_page(other, "owner", WikiPageInput(title="越界", content="错误引用", source_refs=[document["document_id"]]).model_dump())
    store.delete_document(pid, "owner", document["document_id"])
    assert store.wiki_page(pid, "owner", page["page_id"])["stale"] == 1


def test_wiki_compilation_rejects_fabricated_refs_and_discards_outdated_snapshot(library, tmp_path):
    store, pid = library
    document = ready(store, pid, tmp_path)
    job = store.claim_wiki_job()
    with pytest.raises(ProjectError):
        store.finish_wiki_job(job["job_id"], compilation("doc_nonexistent"))
    assert store.wiki_pages(pid, "owner")["pages"] == []
    store.save_note(pid, "owner", NoteInput(title="新约束", body="支持离线").model_dump())
    assert store.claim_wiki_job() is None
    store.finish_wiki_job(job["job_id"], compilation(document["document_id"]))
    assert store.wiki_job(pid, "owner", job["job_id"])["status"] == "superseded"
    assert store.wiki_pages(pid, "owner")["pages"] == []
    next_job = store.claim_wiki_job()
    assert len(next_job["sources"]) == 2


def test_restart_recovers_jobs_and_reuses_original_discussion_memory(library, tmp_path):
    store, pid = library
    upload(store, pid, tmp_path)
    document = store.claim_document()
    store.finish_document(document["document_id"], error="测试可恢复状态")
    run = store.post_chat(pid, "owner", "@reqflow 整理讨论", "request")["run"]
    context = store.begin_run(run["run_id"])
    store.save_result(run["run_id"], context, Proposal(summary="成员要求支持多人协作"))
    running = store.claim_wiki_job()
    assert any(s["path"] == "raw/sources/memory-discussion.extracted.md" and "多人协作" in s["content"] for s in running["sources"])
    store.retry_document(pid, "owner", document["document_id"])
    store.claim_document()
    reopened = ProjectStore(store.path)
    reopened.recover_library()
    recovered = reopened.claim_document()
    assert recovered["document_id"] == document["document_id"]
    reopened.finish_document(recovered["document_id"], content="恢复后的资料")
    assert reopened.wiki_job(pid, "owner", running["job_id"])["status"] == "interrupted"
    assert reopened.claim_wiki_job()["job_id"] != running["job_id"]


def test_wiki_waits_for_pending_documents_and_long_lines_remain_readable(library, tmp_path):
    store, pid = library
    document = ready(store, pid, tmp_path, "开头" + "测试" * 4000 + "最后一段")
    upload(store, pid, tmp_path, "另一份资料", "another.txt")
    assert store.claim_wiki_job() is None
    root = store.export_library(pid)
    text = (root / "raw/sources" / (document["document_id"] + ".extracted.md")).read_text(encoding="utf-8")
    assert max(map(len, text.splitlines())) <= 1500 and "最后一段" in text


def test_note_updates_mark_cited_wiki_stale(library):
    store, pid = library
    note = store.save_note(pid, "owner", NoteInput(title="约束", body="第一版").model_dump())
    ref = f"note:{note['note_id']}:1"
    store.finish_wiki_job(store.claim_wiki_job()["job_id"], compilation(ref))
    store.save_note(pid, "owner", NoteInput(title="约束", body="第二版", version=1).model_dump(), note["note_id"])
    assert store.wiki_pages(pid, "owner")["pages"][0]["stale"] == 1


def test_manual_wiki_alone_is_available_to_native_chat(library):
    store, pid = library
    page = store.save_wiki_page(pid, "owner", WikiPageInput(title="架构", content="API 使用 FastAPI").model_dump())
    run = store.post_chat(pid, "owner", "@reqflow 说明项目架构", "question")["run"]
    context = store.begin_run(run["run_id"])
    assert any(s["ref"] == f"wiki:{page['page_id']}:1" for s in context["knowledge_manifest"])
    assert any(s["content"] == "API 使用 FastAPI" for s in store.knowledge_snapshot(pid, context["knowledge_manifest"]))
    store.save_wiki_page(pid, "owner", WikiPageInput(title="架构", content="改用新版 API", version=1).model_dump(), page["page_id"])
    with pytest.raises(ProjectError):
        store.knowledge_snapshot(pid, context["knowledge_manifest"])


@pytest.mark.parametrize("suffix,encoding,body", [(".txt", "utf-8", "中文正文"), (".txt", "gb18030", "中文正文"),
                                                (".md", "utf-8-sig", "# 标题"), (".json", "utf-8", '{"标题":"内容"}')])
def test_text_document_parsers(tmp_path, suffix, encoding, body):
    path = tmp_path / ("file" + suffix)
    path.write_bytes(body.encode(encoding))
    assert ("内容" if suffix == ".json" else body) in extract_document(path)


@pytest.mark.parametrize("body", [b"", b"hello\x00binary", b"\x89\xff\xfeg"])
def test_text_document_parser_rejects_empty_or_binary(tmp_path, body):
    path = tmp_path / "file.txt"
    path.write_bytes(body)
    with pytest.raises(ProjectError):
        extract_document(path)


def completion(content=None, calls=None):
    return ChatCompletion(id="library-test", created=1, model="library-test", object="chat.completion", choices=[{
        "index": 0, "finish_reason": "tool_calls" if calls else "stop",
        "message": {"role": "assistant", "content": content, "tool_calls": calls}}])


def tool_call(name, arguments, number):
    return {"id": f"read-{number}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


@pytest.mark.asyncio
async def test_native_agent_compiles_wiki_by_actually_using_file_tools(library, tmp_path, monkeypatch):
    store, pid = library
    document = ready(store, pid, tmp_path)
    job = store.claim_wiki_job()
    output = compilation(document["document_id"])
    answers = iter([
        completion(calls=[tool_call("read_file", {"file_path": "index.md"}, 1)]),
        completion(calls=[tool_call("glob", {"pattern": "raw/sources/*.md"}, 2)]),
        completion(calls=[tool_call("grep", {"pattern": "单点登录"}, 3)]),
        completion(calls=[tool_call("read_file", {"file_path": f"raw/sources/{document['document_id']}.extracted.md"}, 4)]),
        completion(WikiAnalysis(summary="发现单点登录要求", topics=["身份认证"], source_refs=[document["document_id"]]).model_dump_json()),
        completion(calls=[tool_call("read_file", {"file_path": "index.md"}, 5), tool_call("read_file", {"file_path": "analysis.json"}, 6)]),
        completion(output.model_dump_json()),
    ])
    requests = []

    async def create(**kwargs):
        requests.append(kwargs)
        return next(answers)

    client = MagicMock()
    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    compiler = WikiCompiler(store, lambda: OpenAIChat(id="library-test", api_key="test", max_tokens=4000, context_window=32768))
    result = await compiler.compile(job)
    store.finish_wiki_job(job["job_id"], result)
    tool_messages = [message["content"] for message in requests[4]["messages"] if message["role"] == "tool"]
    assert "单点登录" in tool_messages[-1]
    assert len(requests) == 7
    assert {t["function"]["name"] for t in requests[0]["tools"]} == {"read_file", "glob", "grep"}
    completed = [t for t in store.wiki_job(pid, "owner", job["job_id"])["tools"] if t["type"] == "tool.completed"]
    assert len(completed) == 6 and all(t["ok"] for t in completed)
    assert "发现单点登录要求" in store.wiki_job(pid, "owner", job["job_id"])["analysis"]
    assert store.wiki_pages(pid, "owner")["pages"][0]["title"] == "身份认证"


@pytest.mark.asyncio
async def test_native_wiki_cannot_claim_unread_evidence(library, tmp_path, monkeypatch):
    store, pid = library
    document = ready(store, pid, tmp_path)
    output = compilation(document["document_id"])
    client = MagicMock()

    async def create(**kwargs):
        return completion(output.model_dump_json())

    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    compiler = WikiCompiler(store, lambda: OpenAIChat(id="library-test", api_key="test", max_tokens=4000, context_window=32768))
    with pytest.raises(ProjectError, match="未实际读取"):
        await compiler.compile(store.claim_wiki_job())


@pytest.mark.asyncio
async def test_group_knowledge_reader_uses_the_project_wiki_snapshot(library, monkeypatch):
    store, pid = library
    page = store.save_wiki_page(pid, "owner", WikiPageInput(title="架构", content="API 使用 FastAPI").model_dump())
    run = store.post_chat(pid, "owner", "@ReqFlow 说明架构", "ask")["run"]
    context = store.begin_run(run["run_id"])
    answers = iter([
        completion(calls=[tool_call("read_file", {"file_path": "index.md"}, 1)]),
        completion(calls=[tool_call("read_file", {"file_path": f"wiki/topics/{page['topic_key']}.md"}, 2)]),
        completion(json.dumps({"summary": "项目 API 使用 FastAPI", "source_refs": [f"wiki:{page['page_id']}:1"]})),
    ])
    client = MagicMock()

    async def create(**kwargs):
        return next(answers)

    client.chat.completions.create = create
    monkeypatch.setattr(OpenAIChat, "get_client", lambda _: client)
    reader = ProjectKnowledgeReader(store, lambda: OpenAIChat(id="library-test", api_key="test", max_tokens=4000, context_window=32768))
    evidence = await reader.retrieve(run["run_id"], context)
    assert evidence["source_refs"] == [f"wiki:{page['page_id']}:1"]
    trace = store.get_run(pid, "owner", run["run_id"])
    assert trace["calls"][0]["role"] == "knowledge" and trace["calls"][0]["status"] == "succeeded"


@pytest.mark.parametrize("extension", ["pdf", "docx", "xlsx", "pptx", "html"])
def test_markitdown_converts_real_documents(tmp_path, extension):
    pytest.importorskip("markitdown")
    phrase = "ReqFlow document extraction proof"
    path = tmp_path / ("source." + extension)
    if extension == "pdf":
        from reportlab.pdfgen import canvas
        pdf = canvas.Canvas(str(path))
        pdf.drawString(50, 750, phrase)
        pdf.save()
    elif extension == "docx":
        from docx import Document
        document = Document()
        document.add_paragraph(phrase)
        document.save(path)
    elif extension == "xlsx":
        from openpyxl import Workbook
        workbook = Workbook()
        workbook.active["A1"] = phrase
        workbook.save(path)
    elif extension == "pptx":
        from pptx import Presentation
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[0])
        slide.shapes.title.text = phrase
        presentation.save(path)
    else:
        path.write_text("<html><body><h1>" + phrase + "</h1></body></html>", encoding="utf-8")
    assert phrase in extract_document(path)
