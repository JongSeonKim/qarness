"""A person's inbox of one project.

A field with a default is left out of the response until there is something to say; every other field is always sent.
"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BeforeValidator, ConfigDict, Field, StrictBool, model_validator
from pydantic.json_schema import SkipJsonSchema

from backend.app.console.domain.inbox import Kind, Tab
from backend.app.console.schema.runs import RunAbortCause
from backend.app.console.schema.stream import CursorText
from backend.app.console.schema.timestamps import UtcOutput
from backend.common.schema import WireModel, WireOutput

type ListedTab = Literal['summary', 'inbox', 'snoozed', 'done']


class InboxQuery(WireModel):
    tab: ListedTab = 'inbox'
    page_after: CursorText | None = None

    @model_validator(mode='after')
    def check_tab(self) -> InboxQuery:
        if self.tab == 'summary' and self.page_after is not None:
            raise ValueError('The counts have no pages')
        return self


def _only_true(value: object) -> object:
    # A literal alone takes 1 for true.
    if value is not True:
        raise ValueError('An item is only marked read')
    return value


class InboxChange(WireModel):
    """One of the person's own marks on an item."""

    model_config = ConfigDict(json_schema_extra={'minProperties': 1, 'maxProperties': 1})

    read: Annotated[Literal[True], BeforeValidator(_only_true)] | SkipJsonSchema[None] = None
    snoozed: StrictBool | SkipJsonSchema[None] = None
    completed: StrictBool | SkipJsonSchema[None] = None

    @model_validator(mode='after')
    def check_one(self) -> InboxChange:
        if len(self.model_fields_set) != 1 or getattr(self, *self.model_fields_set) is None:
            raise ValueError('Exactly one mark is changed at a time')
        return self


class InboxTarget(WireOutput):
    """The parts of what an item points at, which the web puts into one line."""

    round_no: int | SkipJsonSchema[None] = None
    tc_key: str | SkipJsonSchema[None] = None
    tc_name: str | SkipJsonSchema[None] = None
    attempt_no: int | SkipJsonSchema[None] = None


class InboxItem(WireOutput):
    """The web words the title from the kind and the abort cause or notice code."""

    item_id: UUID
    tab: Tab
    grade: Literal['action_required', 'warning', 'info']
    kind: Kind
    target: InboxTarget
    updated_at: UtcOutput
    unread: bool
    abort_cause: RunAbortCause | SkipJsonSchema[None] = None
    resolved: Literal[True] | SkipJsonSchema[None] = None
    waiting_count: int | SkipJsonSchema[None] = None
    notice_code: str | SkipJsonSchema[None] = None
    round_id: UUID | SkipJsonSchema[None] = None
    run_id: UUID | SkipJsonSchema[None] = None
    review_attempt_id: UUID | SkipJsonSchema[None] = None
    proposal_id: UUID | SkipJsonSchema[None] = None


class InboxSummary(WireOutput):
    action_required_count: int
    snoozed_count: int
    preview: list[InboxItem] = Field(max_length=3)


class InboxView(WireOutput):
    as_of: UtcOutput
    cursor: str = Field(pattern=r'^[A-Za-z0-9_-]{1,1024}$')
    project_seq: int = Field(ge=0)
    self_seq: int = Field(ge=0)
    inbox: InboxSummary
    tab: ListedTab
    items: list[InboxItem] = Field(max_length=50)
    next_page: str | None
