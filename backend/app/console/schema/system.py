from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from backend.app.console.schema import WireOutput
from backend.app.console.schema.timestamps import UtcOutput  # ruff:ignore[typing-only-first-party-import]

type CheckStatus = Literal['connected', 'failed', 'unknown', 'stale']
type CheckError = Literal['timeout', 'unreachable', 'access_denied', 'check_failed']
type DeploymentChannel = Literal['test', 'production']

MAX_EVIDENCE_USAGE_BYTES = 9007199254740991


class SystemCheck(WireOutput):
    status: CheckStatus
    checked_at: UtcOutput | None
    error_code: CheckError | None

    @model_validator(mode='after')
    def validate_state(self) -> SystemCheck:
        if (self.status == 'unknown') != (self.checked_at is None):
            raise ValueError('Invalid check timestamp for status')
        if (self.status == 'failed') != (self.error_code is not None):
            raise ValueError('A failure requires a normalized error code')
        return self


class EvidenceStorageStatus(SystemCheck):
    used_bytes: int | None = Field(ge=0, le=MAX_EVIDENCE_USAGE_BYTES)
    free_bytes: None = None
    last_write_at: UtcOutput | None

    @model_validator(mode='after')
    def validate_usage(self) -> EvidenceStorageStatus:
        if self.status != 'connected' and (self.used_bytes is not None or self.last_write_at is not None):
            raise ValueError('Storage usage requires a successful check')
        if self.last_write_at is None and self.used_bytes not in (0, None):
            raise ValueError('Registered storage usage requires a timestamp')
        if self.last_write_at is not None and self.used_bytes is None:
            raise ValueError('A registration timestamp requires a byte count')
        return self


SchemaRevision = Annotated[str, StringConstraints(pattern=r'^[a-zA-Z0-9_]{1,32}$')]


class DatabaseStatus(SystemCheck):
    engine: Literal['PostgreSQL'] = 'PostgreSQL'
    engine_version: Annotated[str, StringConstraints(pattern=r'^[0-9]{1,3}\.[0-9]{1,3}$')] | None
    schema_revision: SchemaRevision | None
    expected_revision: SchemaRevision
    last_backup_at: None = None

    @model_validator(mode='after')
    def validate_versions(self) -> DatabaseStatus:
        connected = self.status == 'connected'
        if (self.engine_version is not None) != connected or (self.schema_revision is not None) != connected:
            raise ValueError('Database versions require a successful check')
        return self


class SystemInfo(WireOutput):
    as_of: UtcOutput
    state: Literal['ready'] = 'ready'
    channel: DeploymentChannel
    evidence_storage: EvidenceStorageStatus
    database: DatabaseStatus
