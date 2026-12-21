import re

from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from pydantic import BeforeValidator, Field, StringConstraints, model_validator

from backend.app.console.schema import WireModel, WireOutput
from backend.app.console.schema.catalog import Name  # ruff:ignore[typing-only-first-party-import]
from backend.app.console.schema.timestamps import UtcOutput, require_utc_text
from backend.app.system.service import (
    audit,
)


def _require_int_text(value: object) -> object:
    if isinstance(value, str) and not re.fullmatch(r'\d+', value, re.ASCII):
        raise ValueError('An integer limit is required')
    return value


AuditTime = Annotated[
    datetime,
    BeforeValidator(require_utc_text, json_schema_input_type=str),
    Field(json_schema_extra={'format': 'date-time', 'pattern': 'Z$'}),
]


AuditCursor = Annotated[str, StringConstraints(min_length=1, max_length=1024, pattern=r'^[A-Za-z0-9_-]+$')]


class AuditQuery(WireModel):
    event: audit.AuditEvent | None = None
    request_id: UUID | None = None
    outcome: audit.AuditOutcome | None = None
    from_: AuditTime | None = Field(default=None, alias='from')
    to: AuditTime | None = None
    user_id: UUID | None = None
    project_id: UUID | None = None
    limit: Annotated[int, BeforeValidator(_require_int_text), Field(ge=1, le=100)] = 50
    cursor: AuditCursor | None = None

    @model_validator(mode='after')
    def validate_period(self) -> AuditQuery:
        if self.from_ is None and self.to is None:
            return self
        if self.from_ is None or self.to is None or not timedelta(0) < self.to - self.from_ <= timedelta(days=90):
            raise ValueError('Specify a positive UTC interval of up to 90 days')
        return self


class AuditItem(WireOutput):
    id: UUID
    at: UtcOutput
    event: audit.AuditEvent
    source: Literal['server_cli', 's13', 'web', 'daemon', 'author', 'system', 'operator']
    actor_id: UUID | None
    actor_role: Literal['admin', 'user', 'unknown'] | None
    subject_type: Literal['user', 'project', 'tc_category', 'round', 'device', 'author_key', 'instance', 'proposal']
    subject_id: UUID | None
    project_id: UUID | None
    project_name: Name | None
    request_id: UUID
    outcome: audit.AuditOutcome
    reason_code: Annotated[str, StringConstraints(pattern=r'^[A-Z][A-Z0-9_]{0,63}$')] | None

    def _validate_snapshot(self) -> None:
        if self.actor_id is None:
            expected_role = None if self.source in audit.NO_ACCOUNT_SOURCES else 'unknown'
            if self.actor_role != expected_role:
                raise ValueError('Invalid actor role snapshot')
        elif self.actor_role is None:
            raise ValueError('A known actor requires a recorded role')
        if self.project_id is None and self.project_name is not None:
            raise ValueError('A project name requires a project')

    @model_validator(mode='after')
    def validate_scope(self) -> AuditItem:
        events = audit.AuditEvent
        outcomes = audit.AuditOutcome
        self._validate_snapshot()
        if self.source == 'server_cli' and self.actor_id is not None:
            raise ValueError('Server commands do not expose an actor ID')
        if self.event in (events.FIRST_ADMIN_CREATED, events.PASSWORD_RESET_CLI) and self.source != 'server_cli':
            raise ValueError('A server command must record its source')
        if self.event in (events.PASSWORD_RESET_ADMIN, events.ACCOUNT_ENABLED) and (
            self.source != 's13' or self.actor_id is None or self.subject_type != 'user'
        ):
            raise ValueError('A web account operation requires a human actor and subject')
        if (
            self.event
            in (
                events.FIRST_ADMIN_CREATED,
                events.USER_CREATED,
                events.PASSWORD_RESET_ADMIN,
                events.PASSWORD_RESET_CLI,
                events.LOGIN,
                events.PASSWORD_CHANGED,
                events.ACCOUNT_DISABLED,
                events.ACCOUNT_ENABLED,
            )
            and self.outcome == outcomes.FAILED
        ):
            raise ValueError('Invalid account event outcome')
        if (
            self.event == events.ACCOUNT_ENABLED
            and self.outcome == outcomes.SUCCESS
            and (self.subject_id is None or self.reason_code is not None or self.actor_role not in ('admin', 'unknown'))
        ):
            raise ValueError('A successful account enabling requires an admin actor, subject and no reason')
        proposal_event = self.event in (events.PROPOSAL_APPROVED, events.PROPOSAL_REJECTED)
        if proposal_event != (self.subject_type == 'proposal') or (
            proposal_event
            and (
                self.source != 'web'
                or self.actor_id is None
                or self.subject_id is None
                or self.outcome != outcomes.SUCCESS
                or self.reason_code is not None
            )
        ):
            raise ValueError('Invalid proposal audit entry')
        category_event = self.event in (
            events.TC_CATEGORY_CREATED,
            events.TC_CATEGORY_RENAMED,
            events.TC_CATEGORY_DELETED,
        )
        if category_event != (self.subject_type == 'tc_category') or (
            category_event
            and (
                self.source != 's13'
                or self.actor_id is None
                or self.actor_role != 'admin'
                or self.subject_id is None
                or self.outcome != outcomes.SUCCESS
                or self.reason_code is not None
            )
        ):
            raise ValueError('Invalid category audit entry')
        project_scoped = category_event or self.event in (
            events.PROJECT_ACCESS_CHANGED,
            events.PROJECT_CREATED,
            events.PROJECT_UPDATED,
            events.PROJECT_DELETE_REJECTED,
            events.ROUND_ASSIGNEES_CHANGED,
            events.PROPOSAL_APPROVED,
            events.PROPOSAL_REJECTED,
        )
        if project_scoped != (self.project_id is not None):
            raise ValueError('Invalid project audit scope')
        if self.event == events.INSTALL_GUIDE_URL_CHANGED and (
            self.source != 'operator'
            or self.actor_id is not None
            or self.subject_type != 'instance'
            or self.subject_id is None
            or (self.outcome, self.reason_code)
            not in ((outcomes.SUCCESS, None), (outcomes.REJECTED, 'INVALID_INSTALL_GUIDE_URL'))
        ):
            raise ValueError('Invalid install guide audit entry')
        return self


class AuditPage(WireOutput):
    items: list[AuditItem] = Field(max_length=100)
    next_cursor: AuditCursor | None
