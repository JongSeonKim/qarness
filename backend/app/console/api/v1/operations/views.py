from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from backend.app.console.api.v1.accounts.contract import AccountRoute, account_errors
from backend.app.console.api.v1.accounts.security import principal_for
from backend.app.console.schema.operations import AuditPage, AuditQuery, SystemInfo
from backend.app.console.service import operations
from backend.app.user.service import sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.core.conf import settings
from backend.database.db import CurrentReadSession

router = APIRouter(route_class=AccountRoute)


async def require_system_reader(request: Request, db: CurrentReadSession) -> sessions.Principal:
    actor = await principal_for(request, db)
    if actor.role != 'admin' or 'console.system.read' not in await sessions.effective_permissions(db, actor):
        raise ContractFailureError('FORBIDDEN')
    return actor


SystemReader = Annotated[sessions.Principal, Depends(require_system_reader)]


@router.get('/audit-events', responses=account_errors(401, 403, 409, 422, 503))
async def list_console_audit_events(
    request: Request, actor: SystemReader, db: CurrentReadSession, query: Annotated[AuditQuery, Query()]
) -> AuditPage:
    params = request.query_params
    if len(params) != len(params.multi_items()):
        raise ContractFailureError('INVALID_PAYLOAD')
    signing_key = settings.JWT_SIGNING_KEY
    return await operations.read_audit_page(
        db,
        actor.account.id,
        query,
        now=datetime.now(UTC),
        instance_id=settings.INSTANCE_ID,
        cursor_key=signing_key.get_secret_value().encode() if signing_key is not None else None,
    )


@router.get('/system', dependencies=[Depends(require_system_reader)], responses=account_errors(401, 403, 409, 503))
async def read_console_system(request: Request) -> SystemInfo:
    return operations.read_system_info(
        request.app.state.system_checks, as_of=datetime.now(UTC), channel=settings.DEPLOYMENT_CHANNEL
    )
