import base64
import hmac

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import msgspec

from backend.app.console.schema.operations import (
    AuditItem,
    AuditPage,
    DatabaseStatus,
    EvidenceStorageStatus,
    SystemInfo,
)
from backend.app.system.service import audit, installation
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema.operations import AuditQuery, CheckError, CheckStatus, DeploymentChannel
    from backend.core.system_checks import CheckResult, SystemChecks
    from backend.database import AsyncSession


_DEFAULT_PERIOD = timedelta(days=30)
_STALE_AFTER = timedelta(seconds=90)


@dataclass(frozen=True, slots=True)
class _AuditCursor:
    lower_bound: datetime | None
    upper_bound: datetime
    after: audit.AuditPosition


def _cursor_tag(key: bytes | None, context: bytes, payload: bytes) -> bytes:
    if key is None:
        raise ContractFailureError('UNAVAILABLE')
    return hmac.digest(key, context + b'\0' + payload, 'sha256')


def _seal_cursor(key: bytes | None, context: bytes, cursor: _AuditCursor) -> str:
    payload = msgspec.json.encode(cursor)
    return base64.urlsafe_b64encode(_cursor_tag(key, context, payload) + payload).rstrip(b'=').decode('ascii')


def _open_cursor(key: bytes | None, context: bytes, value: str) -> _AuditCursor:
    try:
        signed = base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True)
        if base64.urlsafe_b64encode(signed).rstrip(b'=').decode('ascii') == value:
            tag, payload = signed[:32], signed[32:]
            if hmac.compare_digest(tag, _cursor_tag(key, context, payload)):
                return msgspec.json.decode(payload, type=_AuditCursor)
    except ValueError, msgspec.DecodeError:
        pass
    raise ContractFailureError('INVALID_PAYLOAD')


async def read_audit_page(
    db: AsyncSession, admin_id: UUID, query: AuditQuery, *, now: datetime, instance_id: str, cursor_key: bytes | None
) -> AuditPage:
    context = msgspec.json.encode([
        'qarness-web/audit-cursor/v1',
        instance_id,
        admin_id,
        query.model_dump(mode='json', exclude={'cursor'}),
    ])
    if query.cursor:
        cursor = _open_cursor(cursor_key, context, query.cursor)
        lower_bound, upper_bound, after = cursor.lower_bound, cursor.upper_bound, cursor.after
    else:
        upper_bound, after = min(now, query.to) if query.to is not None else now, None
        lower_bound = query.from_
        if lower_bound is None and query.request_id is None:
            lower_bound = now - _DEFAULT_PERIOD
    rows = await audit.list_audit(
        db,
        audit.AuditFilter(
            event=query.event,
            request_id=query.request_id,
            outcome=query.outcome,
            user_id=query.user_id,
            project_id=query.project_id,
        ),
        lower_bound=lower_bound,
        upper_bound=upper_bound,
        after=after,
        limit=query.limit + 1,
    )
    page = rows[: query.limit]
    next_cursor = None
    if len(rows) > query.limit:
        last = page[-1]
        next_cursor = _seal_cursor(
            cursor_key, context, _AuditCursor(lower_bound, upper_bound, audit.AuditPosition(last.at, last.id))
        )
    return AuditPage(
        items=[AuditItem.model_validate(row, from_attributes=True) for row in page], next_cursor=next_cursor
    )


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
    storage, database = checks.storage, checks.database
    storage_status, storage_time, storage_error = _status(storage, as_of)
    db_status, db_time, db_error = _status(database, as_of)
    version = database.value if database is not None and db_status == 'connected' else None
    return SystemInfo(
        as_of=as_of,
        channel=channel,
        approved_releases=[],
        evidence_storage=EvidenceStorageStatus(
            status=storage_status,
            checked_at=storage_time,
            error_code=storage_error,
            used_bytes=None,
            last_write_at=None,
        ),
        database=DatabaseStatus(
            status=db_status,
            checked_at=db_time,
            error_code=db_error,
            engine_version=version.engine_version if version else None,
            schema_revision=version.schema_revision if version else None,
            expected_revision=installation.EXPECTED_SCHEMA_REVISION,
        ),
    )
