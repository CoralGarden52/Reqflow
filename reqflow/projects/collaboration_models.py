"""Contracts for native project work, documents and the project wiki."""
from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from .models import Contract

WikiPageType = Literal["concept", "entity", "decision", "requirement", "risk", "topic", "source", "synthesis", "comparison"]


class WorkItemInput(Contract):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=12000)
    status: Literal["todo", "in_progress", "blocked", "done"] = "todo"
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    assignee: str | None = None
    start_date: date | None = None
    due_date: date | None = None
    version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def dates_in_order(self):
        if self.start_date and self.due_date and self.start_date > self.due_date:
            raise ValueError("开始日期不能晚于截止日期")
        return self


class NoteInput(Contract):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=20000)
    color: Literal["white", "blue", "yellow", "red"] = "white"
    pinned: bool = False
    version: int | None = Field(default=None, ge=1)


class WikiPageInput(Contract):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=60000)
    source_refs: list[str] = Field(default_factory=list, max_length=100)
    version: int | None = Field(default=None, ge=1)
    page_type: WikiPageType | None = None
    tags: list[str] | None = Field(default=None, max_length=20)


class WikiTopic(Contract):
    key: str = Field(pattern=r"^[a-z][a-z0-9-]{0,70}$")
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=30000)
    source_refs: list[str] = Field(min_length=1, max_length=100)
    page_type: WikiPageType = "topic"
    tags: list[str] = Field(default_factory=list, max_length=20)


class WikiRelation(Contract):
    from_key: str
    to_key: str
    kind: Literal["relates_to", "depends_on", "supports", "contradicts", "defines", "decides"]
    description: str = Field(min_length=1, max_length=1000)
    source_refs: list[str] = Field(min_length=1, max_length=100)


class WikiReview(Contract):
    kind: Literal["conflict", "gap", "manual_update"]
    title: str = Field(min_length=1, max_length=200)
    detail: str = Field(min_length=1, max_length=4000)
    page_keys: list[str] = Field(default_factory=list, max_length=30)
    source_refs: list[str] = Field(min_length=1, max_length=100)


class WikiAnalysis(Contract):
    summary: str = Field(min_length=1, max_length=1000)
    topics: list[str] = Field(max_length=100)
    source_refs: list[str] = Field(max_length=100)
    reviews: list[WikiReview] = Field(default_factory=list, max_length=30)


class WikiCompilation(Contract):
    summary: str = Field(min_length=1, max_length=4000)
    pages: list[WikiTopic] = Field(default_factory=list, max_length=30)
    overview: str = Field(default="", max_length=12000)
    relations: list[WikiRelation] = Field(default_factory=list, max_length=100)
    reviews: list[WikiReview] = Field(default_factory=list, max_length=30)


class WikiSettingsInput(Contract):
    purpose: str = Field(max_length=12000)
    organization_schema: str = Field(alias="schema", min_length=1, max_length=12000)
    version: int = Field(ge=0)


class WikiQuestion(Contract):
    question: str = Field(min_length=1, max_length=4000)
    sources_only: bool = False


class WikiAnswer(Contract):
    answer: str = Field(min_length=1, max_length=24000)
    source_refs: list[str] = Field(default_factory=list, max_length=50)


class WikiReviewDecision(Contract):
    status: Literal["resolved", "dismissed", "open"]
    comment: str = Field(min_length=1, max_length=4000)


class TemplateInput(Contract):
    name: str = Field(min_length=1, max_length=120)


class TemplateApply(Contract):
    template_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(min_length=1, max_length=128)
