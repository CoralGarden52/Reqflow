"""Contracts for user-authorized Agent edits to shared project work items."""
from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from .models import Contract


class WorkItemPatch(Contract):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=12000)
    status: Literal["todo", "in_progress", "blocked", "done"] | None = None
    priority: Literal["low", "medium", "high", "urgent"] | None = None
    assignee: str | None = None
    start_date: date | None = None
    due_date: date | None = None


class WorkItemChange(Contract):
    operation: Literal["create", "update", "delete"]
    item_id: str | None = None
    fields: WorkItemPatch = Field(default_factory=WorkItemPatch)

    @model_validator(mode="after")
    def target_matches_operation(self):
        if self.operation == "create" and self.item_id is not None:
            raise ValueError("新任务编号由服务端分配")
        if self.operation != "create" and not self.item_id:
            raise ValueError("修改或删除必须指定已有任务编号")
        if self.operation == "delete" and self.fields.model_fields_set:
            raise ValueError("删除操作不能包含修改字段")
        if self.operation != "delete" and not self.fields.model_fields_set:
            raise ValueError("新增或修改必须包含具体字段")
        return self


class WorkPlanDraft(Contract):
    summary: str = Field(min_length=1, max_length=4000)
    changes: list[WorkItemChange] = Field(default_factory=list, max_length=20)


class WorkAgentRequest(Contract):
    instruction: str = Field(min_length=1, max_length=4000)
    idempotency_key: str = Field(min_length=1, max_length=128)
    apply: bool = False


class WorkPlanReview(Contract):
    decision: Literal["approve", "reject"]
    snapshot_hash: str = Field(min_length=64, max_length=64)
