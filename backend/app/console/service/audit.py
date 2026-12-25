from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import msgspec

from backend.app.console.schema.audit import AuditItem, AuditPage
from backend.app.console.service import page_cursor
from backend.app.system.service import audit
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema.audit import AuditQuery
    from backend.database import AsyncSession


_DEFAULT_PERIOD = timedelta(days=30)


@dataclass(frozen=True, slots=True)
class _AuditCursor:
    lower_bound: datetime | None
    upper_bound: datetime
    after: audit.AuditPosition


def _seal_cursor(key: bytes | None, context: bytes, cursor: _AuditCursor) -> str:
    return page_cursor.seal(key, context, msgspec.json.encode(cursor))


def _open_cursor(key: bytes | None, context: bytes, value: str) -> _AuditCursor:
    try:
        return msgspec.json.decode(page_cursor.unseal(key, context, value), type=_AuditCursor)
    except msgspec.DecodeError:
        raise ContractFailureError('INVALID_PAYLOAD') from None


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
