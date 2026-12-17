import re

from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from pydantic import AfterValidator, BeforeValidator, Field, StringConstraints, model_validator

from backend.app.console.schema import WireModel, WireOutput
from backend.app.system.service import (
    audit,  # ruff:ignore[typing-only-first-party-import] - Pydantic resolves audit enums.
)

type CheckStatus = Literal['connected', 'failed', 'unknown', 'stale']
type CheckError = Literal['timeout', 'unreachable', 'access_denied', 'check_failed']
type DeploymentChannel = Literal['test', 'production']


def _require_utc_text(value: object) -> object:
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d(?:\.\d+)?Z', value):
        raise ValueError('UTC date-time ending in Z is required')
    return value


def _require_int_text(value: object) -> object:
    if isinstance(value, str) and not re.fullmatch(r'\d+', value, re.ASCII):
        raise ValueError('An integer limit is required')
    return value


AuditTime = Annotated[
    datetime,
    BeforeValidator(_require_utc_text, json_schema_input_type=str),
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
    at: datetime
    event: audit.AuditEvent
    source: Literal['server_cli', 's13', 'web', 'daemon', 'author', 'system', 'operator']
    actor_id: UUID | None
    subject_type: Literal['user', 'project', 'round', 'device', 'author_key', 'release', 'instance']
    subject_id: UUID | None
    project_id: UUID | None
    request_id: UUID
    outcome: audit.AuditOutcome
    reason_code: Annotated[str, StringConstraints(pattern=r'^[A-Z][A-Z0-9_]{0,63}$')] | None


class AuditPage(WireOutput):
    items: list[AuditItem] = Field(max_length=100)
    next_cursor: AuditCursor | None


class SystemCheck(WireOutput):
    status: CheckStatus
    checked_at: datetime | None
    error_code: CheckError | None


class EvidenceStorageStatus(SystemCheck):
    used_bytes: int | None = Field(ge=0, le=9007199254740991)
    free_bytes: None = None
    last_write_at: datetime | None


SchemaRevision = Annotated[str, StringConstraints(pattern=r'^[a-zA-Z0-9_]{1,32}$')]


class DatabaseStatus(SystemCheck):
    engine: Literal['PostgreSQL'] = 'PostgreSQL'
    engine_version: Annotated[str, StringConstraints(pattern=r'^[0-9]{1,3}\.[0-9]{1,3}$')] | None
    schema_revision: SchemaRevision | None
    expected_revision: SchemaRevision
    last_backup_at: None = None


class ApprovedRelease(WireOutput):
    linux_platform: str = Field(pattern=r'\S')
    runner_release: str = Field(min_length=1, max_length=80)


def _ordered_platforms(releases: list[ApprovedRelease]) -> list[ApprovedRelease]:
    platforms = [release.linux_platform for release in releases]
    if platforms != sorted(set(platforms)):
        raise ValueError('Platform identifiers must be sorted and unique')
    return releases


class SystemInfo(WireOutput):
    as_of: datetime
    state: Literal['ready'] = 'ready'
    channel: DeploymentChannel
    approved_releases: Annotated[
        list[ApprovedRelease], AfterValidator(_ordered_platforms), Field(json_schema_extra={'uniqueItems': True})
    ]
    evidence_storage: EvidenceStorageStatus
    database: DatabaseStatus
