"""Authenticated APIs for native group project views and documents."""
import hashlib
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import ValidationError

from reqflow.projects.collaboration_models import (
    NoteInput,
    TemplateApply,
    TemplateInput,
    WikiPageInput,
    WikiQuestion,
    WikiReviewDecision,
    WikiSettingsInput,
    WorkItemInput,
)
from reqflow.projects.document_models import (
    DocumentAccess,
    DocumentComment,
    DocumentCommentState,
    DocumentCreate,
    DocumentRestore,
    DocumentUpdate,
)
from reqflow.projects.library import FORMATS
from reqflow.projects.library_tools import query_library
from reqflow.projects.models import ProjectError
from reqflow.projects.work_agent_models import WorkAgentRequest, WorkPlanReview
from reqflow.projects.work_scheduling import AnalysisScheduleRequest, build_work_schedule

from ..config import settings
from .projects import ProjectDependency, account

router = APIRouter(prefix="/api/projects/{project_id}", tags=["project-collaboration"])


@router.get("/analysis-schedule")
async def analysis_schedule_status(project_id: str, request: Request, svc: ProjectDependency):
    return svc.store.analysis_schedule_status(project_id, account(request))


@router.post("/analysis-schedule", status_code=201)
async def schedule_pending_analyses(project_id: str, body: AnalysisScheduleRequest,
                                    request: Request, svc: ProjectDependency):
    actor = account(request)
    if body.start_date < datetime.now(ZoneInfo(body.timezone)).date():
        raise ProjectError("排期开始日期不能早于当前日期。")
    context = svc.store.batch_schedule_context(project_id, actor, body.start_date.isoformat(), body.timezone)
    run_ids = context["analysis"]["run_ids"]
    instruction = f"按尚未排期的分析结果（{', '.join(run_ids)}）中的任务排期，从 {body.start_date}（{body.timezone}）开始，写入协作任务。"
    raw = await svc.work_agent.schedule(project_id, instruction, context)
    try:
        draft = build_work_schedule(context, raw)
    except ValidationError as exc:
        raise ProjectError("Agent 排期未通过字段校验：" + str(exc)) from exc
    return svc.store.save_work_plan(project_id, actor,
        {"instruction": instruction, "idempotency_key": "analysis-schedule:" + uuid4().hex, "apply": True}, draft, context)


@router.post("/governance-runs/{run_id}/schedule", status_code=201)
async def schedule_analysis(project_id: str, run_id: str, body: AnalysisScheduleRequest,
                            request: Request, svc: ProjectDependency):
    actor = account(request)
    existing = svc.store.find_analysis_schedule(project_id, actor, run_id)
    if existing is not None:
        return existing
    if body.start_date < datetime.now(ZoneInfo(body.timezone)).date():
        raise ProjectError("排期开始日期不能早于当前日期。")
    context = svc.store.analysis_schedule_context(project_id, actor, run_id, body.start_date.isoformat(), body.timezone)
    instruction = f"按分析 {run_id} 中的任务排期，从 {body.start_date}（{body.timezone}）开始，写入协作任务。"
    raw = await svc.work_agent.schedule(project_id, instruction, context)
    try:
        draft = build_work_schedule(context, raw)
    except ValidationError as exc:
        raise ProjectError("Agent 排期未通过字段校验：" + str(exc)) from exc
    return svc.store.save_work_plan(project_id, actor,
        {"instruction": instruction, "idempotency_key": "analysis-schedule:" + uuid4().hex, "apply": True}, draft, context)


@router.get("/work-plans")
async def work_plans(project_id: str, request: Request, svc: ProjectDependency):
    return {"plans": svc.store.work_plans(project_id, account(request))}


@router.post("/work-plans", status_code=201)
async def create_work_plan(project_id: str, body: WorkAgentRequest, request: Request, svc: ProjectDependency):
    actor, payload = account(request), body.model_dump()
    existing = svc.store.find_work_plan(project_id, actor, payload)
    if existing is not None:
        return existing
    context = svc.store.work_agent_context(project_id, actor)
    draft = await svc.work_agent.plan(project_id, body.instruction, context)
    return svc.store.save_work_plan(project_id, actor, payload, draft, context)


@router.post("/work-plans/{plan_id}/review")
async def review_work_plan(project_id: str, plan_id: str, body: WorkPlanReview, request: Request, svc: ProjectDependency):
    return svc.store.review_work_plan(project_id, account(request), plan_id, body.decision, body.snapshot_hash)


@router.get("/work-items")
async def work_items(project_id: str, request: Request, svc: ProjectDependency):
    return {"items": svc.store.work_items(project_id, account(request))}


@router.post("/work-items", status_code=201)
async def create_work_item(project_id: str, body: WorkItemInput, request: Request, svc: ProjectDependency):
    return svc.store.save_work_item(project_id, account(request), body.model_dump(mode="json"))


@router.post("/work-items/import-approved")
async def import_work_items(project_id: str, request: Request, svc: ProjectDependency):
    return svc.store.import_approved_work(project_id, account(request))


@router.put("/work-items/{item_id}")
async def update_work_item(project_id: str, item_id: str, body: WorkItemInput, request: Request, svc: ProjectDependency):
    return svc.store.save_work_item(project_id, account(request), body.model_dump(mode="json"), item_id)


@router.delete("/work-items/{item_id}")
async def delete_work_item(project_id: str, item_id: str, request: Request, svc: ProjectDependency, version: int = Query(ge=1)):
    return svc.store.delete_work_item(project_id, account(request), item_id, version)


@router.get("/dashboard")
async def dashboard(project_id: str, request: Request, svc: ProjectDependency):
    return await svc.cached_read(svc.store.collaboration_dashboard, project_id, account(request))


@router.get("/notes")
async def notes(project_id: str, request: Request, svc: ProjectDependency):
    return {"notes": svc.store.notes(project_id, account(request))}


@router.post("/notes", status_code=201)
async def create_note(project_id: str, body: NoteInput, request: Request, svc: ProjectDependency):
    return svc.store.save_note(project_id, account(request), body.model_dump())


@router.put("/notes/{note_id}")
async def update_note(project_id: str, note_id: str, body: NoteInput, request: Request, svc: ProjectDependency):
    return svc.store.save_note(project_id, account(request), body.model_dump(), note_id)


@router.delete("/notes/{note_id}")
async def delete_note(project_id: str, note_id: str, request: Request, svc: ProjectDependency, version: int = Query(ge=1)):
    return svc.store.delete_note(project_id, account(request), note_id, version)


@router.get("/templates")
async def templates(project_id: str, request: Request, svc: ProjectDependency):
    return {"templates": svc.store.templates(project_id, account(request))}


@router.post("/templates", status_code=201)
async def save_template(project_id: str, body: TemplateInput, request: Request, svc: ProjectDependency):
    return svc.store.save_template(project_id, account(request), body.name)


@router.post("/templates/apply")
async def apply_template(project_id: str, body: TemplateApply, request: Request, svc: ProjectDependency):
    return svc.store.apply_template(project_id, account(request), **body.model_dump())


@router.get("/documents")
async def documents(project_id: str, request: Request, svc: ProjectDependency):
    return {"documents": svc.store.documents(project_id, account(request)), "formats": sorted(FORMATS),
            "max_size_mb": settings.upload_max_size_mb}


@router.post("/documents", status_code=201)
async def upload_document(project_id: str, request: Request, svc: ProjectDependency, file: Annotated[UploadFile, File()]):
    owner = account(request)
    svc.store.library_access(project_id, owner)
    if not file.filename or Path(file.filename).suffix.lower() not in FORMATS:
        raise HTTPException(400, "不支持此格式，请上传 PDF、TXT、Markdown、CSV、JSON、HTML、DOCX、XLSX 或 PPTX。")
    root = svc.store.library_root(project_id)
    root.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        size, digest = 0, hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=root, suffix=".upload", delete=False) as output:
            staged = Path(output.name)
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > settings.upload_max_size_mb * 1024 * 1024:
                    raise HTTPException(413, f"文档不能超过 {settings.upload_max_size_mb} MB。")
                digest.update(chunk)
                output.write(chunk)
        if size == 0:
            raise HTTPException(400, "不能上传空文档。")
        return svc.store.register_document(project_id, owner, file.filename, staged, digest.hexdigest(), size)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
        await file.close()


@router.get("/documents/{document_id}/download")
async def download_document(project_id: str, document_id: str, request: Request, svc: ProjectDependency):
    record, path = svc.store.document_file(project_id, account(request), document_id)
    return FileResponse(path, filename=record["name"], media_type="application/octet-stream")


@router.post("/documents/{document_id}/retry", status_code=202)
async def retry_document(project_id: str, document_id: str, request: Request, svc: ProjectDependency):
    return svc.store.retry_document(project_id, account(request), document_id)


@router.delete("/documents/{document_id}")
async def delete_document(project_id: str, document_id: str, request: Request, svc: ProjectDependency):
    return svc.store.delete_document(project_id, account(request), document_id)


@router.get("/library/query")
async def search_library(project_id: str, request: Request, svc: ProjectDependency,
                         action: Literal["glob", "grep", "read"] = "glob", path: str = Query(".", max_length=500),
                         q: str = Query("", max_length=300), offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
    try:
        return await query_library(svc.store, project_id, account(request), action, path, q, offset, limit)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except (ValueError, FileNotFoundError, IsADirectoryError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/wiki")
async def wiki(project_id: str, request: Request, svc: ProjectDependency):
    return svc.store.wiki_pages(project_id, account(request))


@router.post("/wiki/compile", status_code=202)
async def compile_wiki(project_id: str, request: Request, svc: ProjectDependency):
    return svc.store.request_wiki(project_id, account(request))


@router.put("/wiki/settings")
async def wiki_settings(project_id: str, body: WikiSettingsInput, request: Request, svc: ProjectDependency):
    return svc.store.save_wiki_settings(project_id, account(request), body.model_dump(by_alias=True))


@router.post("/wiki/lint", status_code=202)
async def lint_wiki(project_id: str, request: Request, svc: ProjectDependency):
    return svc.store.request_wiki(project_id, account(request), reason="knowledge_lint")


@router.post("/wiki/reviews/{review_id}")
async def wiki_review(project_id: str, review_id: str, body: WikiReviewDecision, request: Request, svc: ProjectDependency):
    return svc.store.resolve_wiki_review(project_id, account(request), review_id, body.model_dump())


@router.get("/wiki/queries")
async def wiki_queries(project_id: str, request: Request, svc: ProjectDependency):
    return {"queries": svc.store.wiki_queries(project_id, account(request))}


@router.post("/wiki/query", status_code=202)
async def query_wiki(project_id: str, body: WikiQuestion, request: Request, svc: ProjectDependency):
    owner = account(request)
    query = svc.store.begin_wiki_query(project_id, owner, body.question, body.sources_only, queued=True)
    return {"query_id": query["query_id"], "status": "pending"}


@router.get("/wiki/jobs/{job_id}")
async def wiki_job(project_id: str, job_id: str, request: Request, svc: ProjectDependency):
    return svc.store.wiki_job(project_id, account(request), job_id)


@router.post("/wiki/pages", status_code=201)
async def create_wiki_page(project_id: str, body: WikiPageInput, request: Request, svc: ProjectDependency):
    return svc.store.save_wiki_page(project_id, account(request), body.model_dump())


@router.get("/wiki/pages/{page_id}")
async def wiki_page(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    return svc.store.wiki_page(project_id, account(request), page_id)


@router.put("/wiki/pages/{page_id}")
async def update_wiki_page(project_id: str, page_id: str, body: WikiPageInput, request: Request, svc: ProjectDependency):
    return svc.store.save_wiki_page(project_id, account(request), body.model_dump(), page_id)


@router.delete("/wiki/pages/{page_id}")
async def delete_wiki_page(project_id: str, page_id: str, version: int, request: Request, svc: ProjectDependency):
    return svc.store.delete_wiki_page(project_id, account(request), page_id, version)


@router.get("/wiki/pages/{page_id}/revisions/{version}")
async def wiki_revision(project_id: str, page_id: str, version: int, request: Request, svc: ProjectDependency):
    return svc.store.wiki_revision(project_id, account(request), page_id, version)


@router.get("/document-pages")
async def document_pages(project_id: str, request: Request, svc: ProjectDependency):
    return {"pages": svc.store.document_pages(project_id, account(request))}


@router.post("/document-pages", status_code=201)
async def create_document_page(project_id: str, body: DocumentCreate, request: Request, svc: ProjectDependency):
    return svc.store.create_document_page(project_id, account(request), body.model_dump())


@router.get("/document-pages/{page_id}")
async def document_page(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    return svc.store.document_page(project_id, account(request), page_id)


@router.put("/document-pages/{page_id}")
async def update_document_page(project_id: str, page_id: str, body: DocumentUpdate, request: Request, svc: ProjectDependency):
    return svc.store.update_document_page(project_id, account(request), page_id, body.model_dump())


@router.put("/document-pages/{page_id}/access")
async def document_access(project_id: str, page_id: str, body: DocumentAccess, request: Request, svc: ProjectDependency):
    return svc.store.set_document_access(project_id, account(request), page_id, body.model_dump())


@router.get("/document-pages/{page_id}/revisions/{version}")
async def document_revision(project_id: str, page_id: str, version: int, request: Request, svc: ProjectDependency):
    return svc.store.document_revision(project_id, account(request), page_id, version)


@router.post("/document-pages/{page_id}/restore")
async def restore_document_page(project_id: str, page_id: str, body: DocumentRestore, request: Request, svc: ProjectDependency):
    return svc.store.restore_document_page(project_id, account(request), page_id, body.model_dump())


@router.delete("/document-pages/{page_id}")
async def archive_document_page(project_id: str, page_id: str, request: Request, svc: ProjectDependency, version: int = Query(ge=1)):
    return svc.store.archive_document_page(project_id, account(request), page_id, version)


@router.get("/document-pages/{page_id}/export")
async def export_document_page(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    from urllib.parse import quote

    page = svc.store.document_page(project_id, account(request), page_id)
    filename = quote(page["title"] + ".md", safe="")
    return Response("# " + page["title"] + "\n\n" + page["content"], media_type="text/markdown",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})


@router.get("/document-pages/{page_id}/comments")
async def document_comments(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    return {"comments": svc.store.document_comments(project_id, account(request), page_id)}


@router.post("/document-pages/{page_id}/comments", status_code=201)
async def add_document_comment(project_id: str, page_id: str, body: DocumentComment, request: Request, svc: ProjectDependency):
    return svc.store.add_document_comment(project_id, account(request), page_id, body.model_dump())


@router.patch("/document-pages/{page_id}/comments/{comment_id}")
async def resolve_document_comment(project_id: str, page_id: str, comment_id: str, body: DocumentCommentState,
                                   request: Request, svc: ProjectDependency):
    return svc.store.resolve_document_comment(project_id, account(request), page_id, comment_id, body.resolved)
