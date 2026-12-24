from dataclasses import dataclass
from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from backend.app.catalog.domain.categories import CategoryRef  # ruff:ignore[typing-only-first-party-import]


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
    category_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class CaseView:
    id: UUID
    key: str
    revision: int
    content: CaseContent
    created_by: UUID
    created_at: datetime
    categories: tuple[CategoryRef, ...] = ()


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
    categories: tuple[CategoryRef, ...]


@dataclass(frozen=True, slots=True)
class DefinitionTool:
    id: UUID
    revision: int
    name: str
    purpose: str
    requires_browser_session: bool
    body_markdown: str


@dataclass(frozen=True, slots=True)
class Definition:
    """A TC at one revision with the Tool revisions it pins."""

    key: str
    revision: int
    name: str
    outline_markdown: str
    exclusive_run: bool
    steps: tuple[Step, ...]
    tools: tuple[DefinitionTool, ...]
