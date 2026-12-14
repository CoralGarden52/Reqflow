"""Account-scoped project collaboration APIs; project roles gate every read/write."""
import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from reqflow.projects.models import (
    ChatMessageInput,
    ConnectionReviewInput,
    GroupJoin,
    IdentityInput,
    ItemCommentInput,
    MemberCreate,
    MemberUpdate,
    OrganizeInput,
    ProgressInput,
    ProgressQueryInput,
    ProjectConnectionInput,
    ProjectCreate,
    ProjectRename,
    ReviewInput,
    WorkspaceInput,
)
from reqflow.projects.service import ProjectService
from reqflow.projects.updates import project_update_stream

from .. import accounts, deps

router = APIRouter(prefix="/api/projects", tags=["projects"])


def service():
    if deps.project_service is None:
        raise HTTPException(503, "Project service not ready")
    return deps.project_service


ProjectDependency = Annotated[ProjectService, Depends(service)]


def account(request: Request):
    return request.state.principal.user_id


@router.get("")
async def list_projects(request: Request, svc: ProjectDependency,
                        channel: str = Query("reqflow", pattern="^(reqflow|feishu|archived)$")):
    return {"projects": await asyncio.to_thread(svc.store.list_projects, account(request), channel)}


@router.post("", status_code=201)
async def create_project(body: ProjectCreate, request: Request, svc: ProjectDependency):
    return svc.store.create_project(account(request), body.name, body.description)


@router.get("/feishu-status")
async def feishu_status(svc: ProjectDependency):
    from ..channels.base import ChannelType

    channel = svc.channel_manager.get_channel(ChannelType.FEISHU)
    return {"configured": channel is not None, "connected": bool(channel and channel.is_connected),
            "tenant_key": channel.app_id if channel else "", "channel": "feishu",
            "bot_identity_ready": bool(channel and channel.bot_open_id)}


@router.post("/join")
async def join_group(body: GroupJoin, request: Request, svc: ProjectDependency):
    owner = account(request)
    acct = accounts.store().get_account(owner)
    if acct is None:
        raise HTTPException(403, "请先注册并登录 ReqFlow 账户。")
    return svc.store.join_group(owner, body.group_code, job_title=acct.job_title)


@router.get("/{project_id}")
async def project_detail(project_id: str, request: Request, svc: ProjectDependency):
    return await asyncio.to_thread(svc.store.detail, project_id, account(request))


@router.patch("/{project_id}")
async def rename_project(project_id: str, body: ProjectRename, request: Request, svc: ProjectDependency):
    return svc.store.rename_project(project_id, account(request), body.name)


@router.delete("/{project_id}")
async def delete_project(project_id: str, request: Request, svc: ProjectDependency):
    owner = account(request)
    if hasattr(svc, "delete_project"):
        result = await svc.delete_project(project_id, owner)
    else:
        result = svc.store.delete_project(project_id, owner)
    if deps.document_collaboration is not None:
        await deps.document_collaboration.close_project_rooms(project_id)
    return result


@router.put("/{project_id}/workspace")
async def bind_workspace(project_id: str, body: WorkspaceInput, request: Request, svc: ProjectDependency):
    return svc.store.bind_workspace(project_id, account(request), **body.model_dump())


@router.get("/{project_id}/executions")
async def executions(project_id: str, request: Request, svc: ProjectDependency):
    return {"executions": svc.store.executions(project_id, account(request))}


@router.get("/{project_id}/members")
async def members(project_id: str, request: Request, svc: ProjectDependency):
    detail = svc.store.detail(project_id, account(request))
    return {"members": detail["members"], "identities": detail["identities"]}


@router.post("/{project_id}/members", status_code=201)
async def add_member(project_id: str, body: MemberCreate, request: Request, svc: ProjectDependency):
    values = body.model_dump()
    if body.account_id:
        acct = accounts.store().get_account(body.account_id)
        if acct is None:
            raise HTTPException(400, "ReqFlow 账户不存在，请先在用户管理中创建。")
        if not values.get("job_title") and acct.job_title:
            values["job_title"] = acct.job_title
    return svc.store.add_member(project_id, account(request), values)


@router.patch("/{project_id}/members/{member_id}")
async def update_member(project_id: str, member_id: str, body: MemberUpdate, request: Request, svc: ProjectDependency):
    return svc.store.update_member(project_id, account(request), member_id, body.model_dump(exclude_unset=True))


@router.put("/{project_id}/members/{member_id}/identities")
async def bind_identity(project_id: str, member_id: str, body: IdentityInput, request: Request, svc: ProjectDependency):
    svc.store.bind_identity(project_id, account(request), member_id, **body.model_dump())
    return {"status": "bound"}


@router.get("/{project_id}/invitees")
async def chat_invitees(project_id: str, request: Request, svc: ProjectDependency,
                        search: str = Query("", max_length=120)):
    with svc.store.connection() as db:
        svc.store.require_member(db, project_id, account(request), manage=True)
        svc.store.require_channel(db, project_id, "reqflow")
        existing = {row[0] for row in db.execute(
            "SELECT account_id FROM members WHERE project_id=? AND active=1", (project_id,))}
    query = search.strip().lower()
    user = accounts.store().get_account(query) if query and query not in existing else None
    return {"users": [{"account_id": user.user_id, **({"job_title": user.job_title} if user.job_title else {})}] if user else []}


@router.delete("/{project_id}/members/{member_id}")
async def remove_member(project_id: str, member_id: str, request: Request, svc: ProjectDependency):
    return svc.store.remove_chat_member(project_id, account(request), member_id)


@router.get("/{project_id}/chat/messages")
async def chat_messages(project_id: str, request: Request, svc: ProjectDependency,
                        after: int = Query(0, ge=0), before: int = Query(0, ge=0),
                        limit: int = Query(80, ge=1, le=200)):
    return svc.store.chat_feed(project_id, account(request), after, before, limit)


@router.post("/{project_id}/chat/messages", status_code=201)
async def post_chat_message(project_id: str, body: ChatMessageInput, request: Request, svc: ProjectDependency):
    return svc.post_chat(project_id, account(request), **body.model_dump())


@router.get("/{project_id}/inbox")
async def inbox(project_id: str, request: Request, svc: ProjectDependency, after: int = Query(0, ge=0),
                limit: int = Query(100, ge=1, le=200), search: str = Query("", max_length=300),
                unmapped: bool = False):
    return svc.store.inbox(project_id, account(request), after, limit, search, unmapped)


@router.get("/{project_id}/state")
async def state(project_id: str, request: Request, svc: ProjectDependency):
    return svc.store.state(project_id, account(request))


@router.post("/{project_id}/governance-runs", status_code=202)
async def organize(project_id: str, body: OrganizeInput, request: Request, svc: ProjectDependency):
    return svc.organize(project_id, account(request), body.request, body.idempotency_key)


@router.get("/{project_id}/governance-runs")
async def runs(project_id: str, request: Request, svc: ProjectDependency):
    return {"runs": svc.store.collection(project_id, account(request), "runs")}


@router.get("/{project_id}/governance-runs/{run_id}")
async def run_detail(project_id: str, run_id: str, request: Request, svc: ProjectDependency):
    return svc.store.get_run(project_id, account(request), run_id)


@router.post("/{project_id}/governance-runs/{run_id}/retry", status_code=202)
async def retry(project_id: str, run_id: str, request: Request, svc: ProjectDependency):
    return svc.retry(project_id, account(request), run_id)


@router.post("/{project_id}/governance-runs/{run_id}/resend")
async def resend(project_id: str, run_id: str, request: Request, svc: ProjectDependency):
    return await svc.resend(project_id, account(request), run_id)


@router.get("/{project_id}/change-sets")
async def change_sets(project_id: str, request: Request, svc: ProjectDependency):
    return {"change_sets": svc.store.collection(project_id, account(request), "change_sets")}


@router.post("/{project_id}/change-sets/{change_set_id}/review")
async def review(project_id: str, change_set_id: str, body: ReviewInput, request: Request, svc: ProjectDependency):
    return svc.store.review(project_id, account(request), change_set_id, **body.model_dump())


@router.post("/{project_id}/change-sets/{change_set_id}/items/{item_index}/review")
async def review_item(project_id: str, change_set_id: str, item_index: int, body: ReviewInput, request: Request, svc: ProjectDependency):
    return svc.store.review_item(project_id, account(request), change_set_id, item_index, **body.model_dump())


@router.post("/{project_id}/change-sets/{change_set_id}/items/{item_index}/comments", status_code=201)
async def comment_item(project_id: str, change_set_id: str, item_index: int, body: ItemCommentInput, request: Request, svc: ProjectDependency):
    return svc.store.comment_item(project_id, account(request), change_set_id, item_index, **body.model_dump())


@router.get("/{project_id}/history")
async def history(project_id: str, request: Request, svc: ProjectDependency):
    return {"history": svc.store.collection(project_id, account(request), "history")}


@router.get("/{project_id}/events")
async def project_events(project_id: str, request: Request, svc: ProjectDependency,
                         after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200), latest: bool = False):
    return svc.store.events(project_id, account(request), after, limit, latest)


@router.get("/{project_id}/events/stream")
async def project_live_updates(project_id: str, request: Request, svc: ProjectDependency):
    account_id = account(request)
    svc.store.update_cursor(project_id, account_id)
    return StreamingResponse(
        project_update_stream(request, svc.store, project_id, account_id,
                              request.headers.get("last-event-id", "")),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.get("/{project_id}/outbox")
async def project_outbox(project_id: str, request: Request, svc: ProjectDependency):
    return {"deliveries": svc.store.outbox(project_id, account(request))}


@router.post("/{project_id}/outbox/{outbox_id}/retry", status_code=202)
async def retry_project_delivery(project_id: str, outbox_id: str, request: Request, svc: ProjectDependency):
    return svc.store.retry_delivery(project_id, account(request), outbox_id)


@router.get("/{project_id}/connections")
async def project_connections(project_id: str, request: Request, svc: ProjectDependency):
    return {"connections": svc.store.connections(project_id, account(request))}


@router.post("/{project_id}/connections", status_code=201)
async def request_connection(project_id: str, body: ProjectConnectionInput, request: Request, svc: ProjectDependency):
    return svc.store.request_connection(project_id, account(request), body.target_project_id)


@router.post("/{project_id}/connections/{connection_id}/review")
async def review_connection(project_id: str, connection_id: str, body: ConnectionReviewInput,
                            request: Request, svc: ProjectDependency):
    return svc.store.review_connection(project_id, account(request), connection_id, body.decision)


@router.delete("/{project_id}/connections/{connection_id}")
async def revoke_connection(project_id: str, connection_id: str, request: Request, svc: ProjectDependency):
    return svc.store.revoke_connection(project_id, account(request), connection_id)


@router.get("/{project_id}/progress")
async def project_progress(project_id: str, request: Request, svc: ProjectDependency, after: int = Query(0, ge=0)):
    return svc.store.progress(project_id, account(request), after)


@router.get("/{project_id}/progress/queries")
async def project_progress_queries(project_id: str, request: Request, svc: ProjectDependency):
    return {"queries": svc.store.progress_queries(project_id, account(request))}


@router.post("/{project_id}/progress/queries", status_code=202)
async def ask_project_progress(project_id: str, body: ProgressQueryInput, request: Request, svc: ProjectDependency):
    return svc.store.ask_project_progress(project_id, account(request), body.target_project_id,
                                        body.question, body.idempotency_key)


@router.post("/{project_id}/progress", status_code=202)
async def publish_progress(project_id: str, body: ProgressInput, request: Request, svc: ProjectDependency):
    return svc.store.publish_progress(project_id, account(request), body.summary, body.idempotency_key)
