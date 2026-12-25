from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from backend.app.console.schema.system import (
    MAX_EVIDENCE_USAGE_BYTES,
    DatabaseStatus,
    EvidenceStorageStatus,
    SystemInfo,
)
from backend.app.system.service import database

if TYPE_CHECKING:
    from backend.app.console.schema.system import CheckError, CheckStatus, DeploymentChannel
    from backend.core.system_checks import CheckResult, SystemChecks


_STALE_AFTER = timedelta(seconds=90)


def _status[T](
    result: CheckResult[T] | None, as_of: datetime
) -> tuple[CheckStatus, datetime | None, CheckError | None]:
    if result is None:
        return 'unknown', None, None
    if as_of - result.checked_at >= _STALE_AFTER:
        return 'stale', result.checked_at, None
    if result.error is not None:
        return 'failed', result.checked_at, result.error
    return 'connected', result.checked_at, None


def read_system_info(checks: SystemChecks, *, as_of: datetime, channel: DeploymentChannel) -> SystemInfo:
    storage, database_check = checks.storage, checks.database
    storage_status, storage_time, storage_error = _status(storage, as_of)
    db_status, db_time, db_error = _status(database_check, as_of)
    usage = storage.value if storage is not None and storage_status == 'connected' else None
    if usage is not None and usage.used_bytes > MAX_EVIDENCE_USAGE_BYTES:
        usage = None
    version = database_check.value if database_check is not None and db_status == 'connected' else None
    return SystemInfo(
        as_of=as_of,
        channel=channel,
        evidence_storage=EvidenceStorageStatus(
            status=storage_status,
            checked_at=storage_time,
            error_code=storage_error,
            used_bytes=usage.used_bytes if usage else None,
            last_write_at=usage.last_registered_at if usage else None,
        ),
        database=DatabaseStatus(
            status=db_status,
            checked_at=db_time,
            error_code=db_error,
            engine_version=version.engine_version if version else None,
            schema_revision=version.schema_revision if version else None,
            expected_revision=database.EXPECTED_SCHEMA_REVISION,
        ),
    )
