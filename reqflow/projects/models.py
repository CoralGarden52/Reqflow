"""Validated contracts shared by governance agents and the project API."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProjectError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProjectCreate(Contract):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=4000)


class ProjectRename(Contract):
    name: str = Field(min_length=1, max_length=120)


class GroupJoin(Contract):
    group_code: str = Field(pattern=r"^[1-9][0-9]{7}$")


class MemberCreate(Contract):
    display_name: str = Field(min_length=1, max_length=120)
    role: Literal["owner", "manager", "member"] = "member"
    account_id: str | None = Field(default=None, min_length=1, max_length=120)
    job_title: str = Field(default="", max_length=60)


class MemberUpdate(Contract):
    job_title: str = Field(default="", max_length=60)
    display_name: str | None = Field(default=None, min_length=1, max_length=120)


class ChatMessageInput(Contract):
    content: str = Field(min_length=1, max_length=16000)
    idempotency_key: str = Field(min_length=1, max_length=128)
    mention_agent: bool = False
    mode: Literal["discuss", "execute"] = "discuss"


class WorkspaceInput(Contract):
    path: str | None = Field(default=None, min_length=1, max_length=4000)
    network_access: bool = False


class IdentityInput(Contract):
    tenant_key: str = Field(min_length=1, max_length=200)
    external_user_id: str = Field(min_length=1, max_length=200)


class OrganizeInput(Contract):
    request: str = Field(default="整理尚未处理的成员讨论，识别需求、决策、依赖、风险、任务和待确认问题。", min_length=1, max_length=4000)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ReviewInput(Contract):
    decision: Literal["approve", "reject"]
    snapshot_hash: str = Field(min_length=64, max_length=64)
    comment: str = Field(default="", max_length=4000)


class ItemCommentInput(Contract):
    snapshot_hash: str = Field(min_length=64, max_length=64)
    comment: str = Field(min_length=1, max_length=4000)


class ProjectConnectionInput(Contract):
    target_project_id: str = Field(min_length=1, max_length=120)


class ConnectionReviewInput(Contract):
    decision: Literal["accept", "reject"]


class ProgressInput(Contract):
    summary: str = Field(min_length=1, max_length=4000)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ProgressQueryInput(Contract):
    target_project_id: str = Field(min_length=1, max_length=120)
    question: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ObjectContent(Contract):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=8000)
    status: str = Field(default="open", min_length=1, max_length=40)
    acceptance: list[str] = Field(default_factory=list, max_length=30)
    assignee: str | None = None
    level: Literal["low", "medium", "high", "critical"] | None = None
    from_ref: str | None = None
    to_ref: str | None = None
    relation: str | None = None


class ChangeItem(Contract):
    kind: Literal["requirement", "decision", "dependency", "risk", "task", "open_question"]
    operation: Literal["create", "update", "delete"] = "create"
    target_ref: str | None = None
    after: ObjectContent | None = None
    reason: str = Field(min_length=1, max_length=4000)
    source_refs: list[str] = Field(min_length=1, max_length=100)
    uncertainties: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def validate_operation(self):
        if self.operation != "create" and not self.target_ref:
            raise ValueError("update/delete require an existing target_ref")
        if self.operation == "create" and self.target_ref:
            raise ValueError("create IDs are allocated by the server")
        if self.operation != "delete" and self.after is None:
            raise ValueError("create/update require after")
        if self.operation == "delete" and self.after is not None:
            raise ValueError("delete must not include after")
        return self


class Proposal(Contract):
    summary: str = Field(min_length=1, max_length=12000)
    items: list[ChangeItem] = Field(default_factory=list, max_length=6)
    uncertainties: list[str] = Field(default_factory=list, max_length=100)
