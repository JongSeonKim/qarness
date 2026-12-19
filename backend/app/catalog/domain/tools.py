from dataclasses import dataclass
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]


@dataclass(frozen=True, slots=True)
class ToolContent:
    name: str
    purpose: str
    requires_browser_session: bool
    body_markdown: str


@dataclass(frozen=True, slots=True)
class ToolView:
    id: UUID
    key: str
    revision: int
    content: ToolContent


@dataclass(frozen=True, slots=True)
class ToolListItem:
    view: ToolView
    used_by_tc_count: int
