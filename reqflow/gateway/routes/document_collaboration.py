"""Live, private and public document collaboration endpoints."""
import hashlib
import mimetypes
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse

from reqflow.projects.document_models import (
    DocumentAcl,
    DocumentInitialize,
    DocumentMove,
    DocumentNamedVersion,
    DocumentProjection,
    DocumentSuggestion,
    DocumentSuggestionState,
)
from reqflow.projects.models import ProjectError

from .. import deps
from ..auth import websocket_account, websocket_token_ok
from .projects import ProjectDependency, account

router = APIRouter(prefix="/api/projects/{project_id}", tags=["document-collaboration"])
public_router = APIRouter(prefix="/api/public-documents", tags=["public-documents"])

IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
ATTACHMENT_LIMIT = 25 * 1024 * 1024


def collaboration_service():
    if deps.document_collaboration is None:
        raise HTTPException(503, "Document collaboration service not ready")
    return deps.document_collaboration


@router.websocket("/document-pages/collaboration/{page_id}")
async def document_room(project_id: str, page_id: str, websocket: WebSocket):
    if not websocket_token_ok(websocket):
        await websocket.close(code=4401, reason="Authentication required")
        return
    actor = websocket_account(websocket)
    try:
        svc = deps.project_service
        if svc is None:
            await websocket.close(code=1013, reason="Project service unavailable")
            return
        page = svc.store.document_page(project_id, actor, page_id)
        collaboration = collaboration_service()
    except ProjectError:
        await websocket.close(code=4403, reason="Project membership required")
        return
    except HTTPException:
        await websocket.close(code=1013, reason="Collaboration service unavailable")
        return
    await websocket.accept()
    await collaboration.serve(websocket, project_id, page_id, actor, page["can_edit"])


@router.post("/document-pages/{page_id}/collaboration/initialize")
async def initialize_document(project_id: str, page_id: str, body: DocumentInitialize,
                              request: Request, _svc: ProjectDependency):
    return await collaboration_service().initialize(project_id, account(request), page_id, body.state_update)


@router.put("/document-pages/{page_id}/projection")
async def update_projection(project_id: str, page_id: str, body: DocumentProjection,
                            request: Request, _svc: ProjectDependency):
    return await collaboration_service().project(project_id, account(request), page_id,
                                                  body.content, body.state_update, body.state_vector)


@router.put("/document-pages/{page_id}/title")
async def update_title(project_id: str, page_id: str, request: Request, svc: ProjectDependency,
                       title: str = Query(min_length=1, max_length=200), version: int = Query(ge=1)):
    return svc.store.update_document_title(project_id, account(request), page_id, title, version)


@router.get("/document-pages/{page_id}/acl")
async def document_acl(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    return svc.store.document_acl(project_id, account(request), page_id)


@router.put("/document-pages/{page_id}/acl")
async def set_document_acl(project_id: str, page_id: str, body: DocumentAcl, request: Request, svc: ProjectDependency):
    return svc.store.set_document_acl(project_id, account(request), page_id,
                                      [assignment.model_dump() for assignment in body.assignments])


@router.post("/document-pages/{page_id}/public-link", status_code=201)
async def create_public_link(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    return svc.store.create_document_public_link(project_id, account(request), page_id)


@router.get("/document-pages/{page_id}/public-link")
async def public_link_status(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    return svc.store.document_public_link_status(project_id, account(request), page_id)


@router.delete("/document-pages/{page_id}/public-link")
async def revoke_public_link(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    svc.store.revoke_document_public_links(project_id, account(request), page_id)
    return {"revoked": True}


@router.post("/document-pages/{page_id}/move")
async def move_document(project_id: str, page_id: str, body: DocumentMove, request: Request, svc: ProjectDependency):
    return svc.store.move_document_page(project_id, account(request), page_id, body.parent_page_id)


@router.get("/document-pages/{page_id}/attachments")
async def document_attachments(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    svc.store.document_page(project_id, account(request), page_id)
    return {"attachments": svc.store.document_attachments(project_id, account(request), page_id)}


@router.post("/document-pages/{page_id}/attachments", status_code=201)
async def upload_document_attachment(project_id: str, page_id: str, request: Request,
                                     svc: ProjectDependency, file: Annotated[UploadFile, File()]):
    actor = account(request)
    page = svc.store.document_page(project_id, actor, page_id)
    if not page["can_edit"]:
        raise ProjectError("当前权限不允许添加附件。", 403)
    name = Path(file.filename or "").name
    if not name or name in (".", "..") or len(name) > 180 or any(char in name for char in "\x00\r\n"):
        raise HTTPException(400, "附件文件名无效。")
    mime_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    root = svc.store.library_root(project_id) / "document-attachments" / page_id
    root.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        digest, size = hashlib.sha256(), 0
        with tempfile.NamedTemporaryFile(dir=root, suffix=".upload", delete=False) as output:
            staged = Path(output.name)
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > ATTACHMENT_LIMIT:
                    raise HTTPException(413, "单个附件不能超过 25 MB。")
                digest.update(chunk)
                output.write(chunk)
        if not size:
            raise HTTPException(400, "不能上传空附件。")
        attachment_id = "att_" + digest.hexdigest()[:16]
        target = root / f"{attachment_id}{Path(name).suffix.lower()}"
        target.parent.resolve().relative_to(root.resolve())
        if not target.exists():
            staged.replace(target)
            staged = None
        return svc.store.register_document_attachment(project_id, actor, page_id, name, mime_type,
                                                      size, digest.hexdigest(), target)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
        await file.close()


@router.get("/document-pages/{page_id}/attachments/{attachment_id}")
async def download_document_attachment(project_id: str, page_id: str, attachment_id: str,
                                      request: Request, svc: ProjectDependency):
    record = svc.store.document_attachment(project_id, account(request), page_id, attachment_id)
    return FileResponse(record["storage_path"], filename=record["name"], media_type="application/octet-stream")


@router.get("/document-pages/{page_id}/attachments/{attachment_id}/preview")
async def preview_document_image(project_id: str, page_id: str, attachment_id: str,
                                 request: Request, svc: ProjectDependency):
    record = svc.store.document_attachment(project_id, account(request), page_id, attachment_id)
    if record["mime_type"] not in IMAGE_TYPES:
        raise HTTPException(415, "此附件类型不能作为图片预览。")
    return FileResponse(record["storage_path"], media_type=record["mime_type"],
                        headers={"X-Content-Type-Options": "nosniff"})


@router.get("/document-pages/{page_id}/notifications")
async def document_notifications(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    svc.store.document_page(project_id, account(request), page_id)
    return svc.store.document_notifications(project_id, account(request))


@router.post("/document-pages/{page_id}/notifications/read")
async def mark_document_notifications_read(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    svc.store.document_page(project_id, account(request), page_id)
    svc.store.mark_document_notifications_read(project_id, account(request))
    return {"read": True}


@router.get("/document-pages/{page_id}/suggestions")
async def document_suggestions(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    return svc.store.document_suggestions(project_id, account(request), page_id)


@router.post("/document-pages/{page_id}/suggestions", status_code=201)
async def create_document_suggestion(project_id: str, page_id: str, body: DocumentSuggestion,
                                     request: Request, svc: ProjectDependency):
    return svc.store.create_document_suggestion(project_id, account(request), page_id, body.model_dump())


@router.patch("/document-pages/{page_id}/suggestions/{suggestion_id}")
async def resolve_document_suggestion(project_id: str, page_id: str, suggestion_id: str,
                                      body: DocumentSuggestionState, request: Request, svc: ProjectDependency):
    return svc.store.resolve_document_suggestion(project_id, account(request), page_id, suggestion_id, body.status)


@router.post("/document-pages/{page_id}/named-versions", status_code=201)
async def create_named_version(project_id: str, page_id: str, body: DocumentNamedVersion,
                               request: Request, svc: ProjectDependency):
    return svc.store.create_named_document_version(project_id, account(request), page_id, body.name)


@router.get("/document-pages/{page_id}/named-versions")
async def named_versions(project_id: str, page_id: str, request: Request, svc: ProjectDependency):
    return svc.store.named_document_versions(project_id, account(request), page_id)


@public_router.get("/{token}")
async def public_document(token: str, svc: ProjectDependency):
    page = svc.store.public_document(token)
    return {"page_id": page["page_id"], "title": page["title"], "content": page["content"],
            "updated_at": page["updated_at"], "attachments": svc.store.public_document_attachments(token)}


@public_router.get("/{token}/attachments/{attachment_id}")
async def public_attachment(token: str, attachment_id: str, svc: ProjectDependency):
    record = svc.store.public_document_attachment(token, attachment_id)
    if record["mime_type"] not in IMAGE_TYPES:
        return FileResponse(record["storage_path"], filename=record["name"], media_type="application/octet-stream")
    return FileResponse(record["storage_path"], media_type=record["mime_type"],
                        headers={"X-Content-Type-Options": "nosniff"})


