from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from backend.app.console.api.responses import account_errors
from backend.app.console.schema.operations import AuditPage, AuditQuery, SystemInfo
from backend.app.console.service import operations
from backend.app.user.security import SystemReader
from backend.common.exception.contract_failure import ContractFailureError
from backend.core.conf import settings
from backend.database.db import CurrentReadSession

router = APIRouter()


def audit_query(request: Request, query: Annotated[AuditQuery, Query()]) -> AuditQuery:
    params = request.query_params
    if len(params) != len(params.multi_items()):
        raise ContractFailureError('INVALID_PAYLOAD')
    return query


AuditFilters = Annotated[AuditQuery, Depends(audit_query)]


def _cursor_key() -> bytes | None:
    signing_key = settings.JWT_SIGNING_KEY
    return signing_key.get_secret_value().encode() if signing_key is not None else None


AuditCursorKey = Annotated[bytes | None, Depends(_cursor_key)]


@router.get('/audit-events', responses=account_errors(401, 403, 409, 422, 503))
async def list_console_audit_events(
    actor: SystemReader, db: CurrentReadSession, query: AuditFilters, cursor_key: AuditCursorKey
) -> AuditPage:
    return await operations.read_audit_page(
        db,
        actor.account.id,
        query,
        now=datetime.now(UTC),
        instance_id=settings.INSTANCE_ID,
        cursor_key=cursor_key,
    )


@router.get('/system', responses=account_errors(401, 403, 409, 503))
async def read_console_system(request: Request, _actor: SystemReader) -> SystemInfo:
    return operations.read_system_info(
        request.app.state.system_checks, as_of=datetime.now(UTC), channel=settings.DEPLOYMENT_CHANNEL
    )
