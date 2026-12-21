from dataclasses import dataclass
from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]


@dataclass(frozen=True, slots=True)
class Step:
    title: str
    body_markdown: str
    step_no: int | None = None


@dataclass(frozen=True, slots=True)
class CaseContent:
    name: str
    outline_markdown: str
    exclusive_run: bool
    steps: tuple[Step, ...]
    tool_ids: tuple[UUID, ...]
    category: str | None = None


@dataclass(frozen=True, slots=True)
class CaseView:
    id: UUID
    key: str
    revision: int
    content: CaseContent
    created_by: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PinnedTool:
    id: UUID
    name: str


@dataclass(frozen=True, slots=True)
class CaseListItem:
    id: UUID
    key: str
    name: str
    revision: int
    updated_at: datetime
    tools: tuple[PinnedTool, ...]
    category: str | None
