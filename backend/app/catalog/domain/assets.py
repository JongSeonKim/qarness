from dataclasses import dataclass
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


@dataclass(frozen=True, slots=True)
class ToolContent:
    name: str
    purpose: str
    requires_browser_session: bool
    body_markdown: str


@dataclass(frozen=True, slots=True)
class CaseView:
    id: UUID
    key: str
    revision: int
    content: CaseContent


@dataclass(frozen=True, slots=True)
class ToolView:
    id: UUID
    key: str
    revision: int
    content: ToolContent
