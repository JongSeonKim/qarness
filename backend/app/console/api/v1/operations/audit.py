from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from backend.app.console.api.responses import console_errors
from backend.app.console.schema.audit import AuditPage, AuditQuery
from backend.app.console.service import audit
from backend.app.user.security.session import Principal, requires_read
from backend.common.exception.contract_failure import ContractFailureError
from backend.core.audit_cursor import CurrentAuditCursorSettings
from backend.database.db import CurrentReadSession

router = APIRouter()


def audit_query(request: Request, query: Annotated[AuditQuery, Query()]) -> AuditQuery:
    params = request.query_params
    if len(params) != len(params.multi_items()):
        raise ContractFailureError('INVALID_PAYLOAD')
    return query


AuditFilters = Annotated[AuditQuery, Depends(audit_query)]


@router.get('/audit-events', responses=console_errors(401, 403, 409, 422, 503))
async def list_console_audit_events(
    actor: Annotated[Principal, Depends(requires_read('console.system.read', admin=True))],
    db: CurrentReadSession,
    query: AuditFilters,
    cursor_settings: CurrentAuditCursorSettings,
) -> AuditPage:
    return await audit.read_audit_page(
        db,
        actor.account.id,
        query,
        now=datetime.now(UTC),
        instance_id=cursor_settings.instance_id,
        cursor_key=cursor_settings.cursor_key,
    )
