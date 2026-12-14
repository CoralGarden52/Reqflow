"""Strict operator policy and model output contracts for source repairs."""
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Suite(Contract):
    version: str = Field(min_length=1)
    reproducer: Path
    regressions: list[Path] = Field(min_length=1)
    tool_replay: Path
    task_replay: Path
    replay: Literal["read_only", "idempotent"]
    timeout: int = Field(default=180, ge=1, le=1800)


class RepairPolicy(Contract):
    repository: Path
    state_dir: Path
    python: Path
    project_database: Path | None = None
    suites: dict[str, Suite]
    allowed_paths: list[str] = Field(default_factory=lambda: ["reqflow/tools/builtin/execute_tool.py"])
    automatic_paths: list[str] = Field(default_factory=list)
    min_occurrences: int = Field(default=2, ge=2)
    max_attempts: int = Field(default=2, ge=1, le=5)
    max_files: int = Field(default=5, ge=1, le=20)
    max_patch_bytes: int = Field(default=64000, ge=1, le=256000)
    lease_seconds: int = Field(default=1800, ge=10)
    resume_attempts: int = Field(default=1, ge=1, le=3)
    resume_tools: list[str] = Field(default_factory=lambda: ["read_file", "glob", "grep"])

    @model_validator(mode="after")
    def paths_are_explicit(self):
        if not all(path.is_absolute() for path in (self.repository, self.state_dir, self.python)):
            raise ValueError("repository, state_dir and python must be absolute paths")
        self.repository = self.repository.resolve(strict=True)
        # Resolving a Unix venv executable follows its symlink to the system
        # interpreter and silently loses the selected environment's packages.
        if not self.python.is_file():
            raise ValueError("configured Python interpreter does not exist")
        self.python = self.python.absolute()
        self.state_dir = self.state_dir.resolve()
        if self.project_database is not None:
            self.project_database = self.project_database.resolve()
        if self.state_dir.is_relative_to(self.repository):
            raise ValueError("self-repair state must be outside the source repository")
        for suite in self.suites.values():
            for path in [suite.reproducer, *suite.regressions, suite.tool_replay, suite.task_replay]:
                if not path.is_absolute() or not path.is_file() or path.resolve().is_relative_to(self.repository):
                    raise ValueError("verification scripts must be existing, external absolute paths")
        for pattern in [*self.allowed_paths, *self.automatic_paths]:
            if ".." in Path(pattern).parts or Path(pattern).is_absolute() or "\\" in pattern:
                raise ValueError("source policies require repository-relative POSIX paths")
        if set(self.resume_tools) - {"read_file", "glob", "grep"}:
            raise ValueError("automatic task continuation only permits known read-only builtins")
        return self


class Edit(Contract):
    path: str
    before: str = Field(min_length=1)
    after: str


class Proposal(Contract):
    hypothesis: str = Field(min_length=1)
    edits: list[Edit] = Field(min_length=1, max_length=20)


class RepairError(RuntimeError):
    """A rejected transition, stale proof or failed repair contract."""
