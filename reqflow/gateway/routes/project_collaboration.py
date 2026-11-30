"""Authenticated APIs for native group project views and documents."""
import hashlib
import tempfile
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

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
from reqflow.projects.library import FORMATS
from reqflow.projects.library_tools import query_library

from ..config import settings
from .projects import ProjectDependency, account

router = APIRouter(prefix="/api/projects/{project_id}", tags=["project-collaboration"])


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
