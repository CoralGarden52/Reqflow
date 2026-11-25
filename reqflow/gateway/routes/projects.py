"""Account-scoped project collaboration APIs; project roles gate every read/write."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from reqflow.projects.models import (
    BindingInput,
    IdentityInput,
    MemberCreate,
    OrganizeInput,
    ProjectCreate,
    ReviewInput,
)
from reqflow.projects.service import ProjectService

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
async def list_projects(request: Request, svc: ProjectDependency):
    return {"projects": svc.store.list_projects(account(request))}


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


@router.get("/{project_id}")
async def project_detail(project_id: str, request: Request, svc: ProjectDependency):
    return svc.store.detail(project_id, account(request))


@router.get("/{project_id}/members")
async def members(project_id: str, request: Request, svc: ProjectDependency):
    detail = svc.store.detail(project_id, account(request))
    return {"members": detail["members"], "identities": detail["identities"]}


@router.post("/{project_id}/members", status_code=201)
async def add_member(project_id: str, body: MemberCreate, request: Request, svc: ProjectDependency):
    if body.account_id and accounts.store().get_account(body.account_id) is None:
        raise HTTPException(400, "Web 账户不存在，请先在账户管理中创建，或留空仅关联飞书身份。")
    return svc.store.add_member(project_id, account(request), body.model_dump())


@router.put("/{project_id}/members/{member_id}/identities")
async def bind_identity(project_id: str, member_id: str, body: IdentityInput, request: Request, svc: ProjectDependency):
    svc.store.bind_identity(project_id, account(request), member_id, **body.model_dump())
    return {"status": "bound"}


@router.get("/{project_id}/channel-binding")
async def get_binding(project_id: str, request: Request, svc: ProjectDependency):
    return {"binding": svc.store.detail(project_id, account(request))["binding"]}


@router.put("/{project_id}/channel-binding")
async def bind_channel(project_id: str, body: BindingInput, request: Request, svc: ProjectDependency):
    return svc.store.bind_channel(project_id, account(request), **body.model_dump())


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


@router.get("/{project_id}/history")
async def history(project_id: str, request: Request, svc: ProjectDependency):
    return {"history": svc.store.collection(project_id, account(request), "history")}
