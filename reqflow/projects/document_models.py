"""Contracts for online Markdown documents and review threads."""
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from .models import Contract


class DocumentCreate(Contract):
    title: str = Field(min_length=1, max_length=200)
    content: Annotated[str, StringConstraints(strip_whitespace=False, max_length=100000)] = ""


class DocumentUpdate(DocumentCreate):
    version: int = Field(ge=1)


class DocumentAccess(Contract):
    member_access: Literal["edit", "comment", "view"]
    version: int = Field(ge=1)


class DocumentRestore(Contract):
    revision: int = Field(ge=1)
    version: int = Field(ge=1)


class DocumentComment(Contract):
    body: str = Field(min_length=1, max_length=4000)
    quote: str = Field(default="", max_length=500)
    version: int = Field(ge=1)
    parent_id: str | None = Field(default=None, min_length=1, max_length=100)
    anchor_from: str | None = Field(default=None, max_length=1024)
    anchor_to: str | None = Field(default=None, max_length=1024)
    mentions: list[str] = Field(default_factory=list, max_length=50)


class DocumentCommentState(Contract):
    resolved: bool


class DocumentAclAssignment(Contract):
    member_id: str = Field(min_length=1, max_length=100)
    access: Literal["inherit", "edit", "suggest", "comment", "view"]


class DocumentAcl(Contract):
    assignments: list[DocumentAclAssignment] = Field(max_length=500)


class DocumentNamedVersion(Contract):
    name: str = Field(min_length=1, max_length=80)


class DocumentSuggestion(Contract):
    anchor_from: str = Field(min_length=1, max_length=1024)
    anchor_to: str = Field(min_length=1, max_length=1024)
    quote: str = Field(max_length=2000)
    replacement: str = Field(max_length=4000)


class DocumentSuggestionState(Contract):
    status: Literal["accepted", "rejected"]


class DocumentMove(Contract):
    parent_page_id: str | None = Field(default=None, max_length=100)


class DocumentInitialize(Contract):
    state_update: str = Field(min_length=1, max_length=8_000_000)


class DocumentProjection(Contract):
    content: Annotated[str, StringConstraints(strip_whitespace=False, max_length=100000)]
    state_update: str = Field(min_length=1, max_length=8_000_000)
    state_vector: str = Field(min_length=1, max_length=1024)
