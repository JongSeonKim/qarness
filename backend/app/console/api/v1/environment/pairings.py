from typing import Annotated

from fastapi import APIRouter, Depends

from backend.app.console.api.responses import console_errors
from backend.app.console.schema.daemon_pairing import Approval, ApprovalResult, ApprovalView, DeviceCode, PairingRef
from backend.app.console.service import pairing
from backend.app.user.security.session import (
    Principal,
    RequireOrigin,
    require_human_credential,
    requires,
    requires_read,
)
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter(prefix='/daemon')


@router.post(
    '/device-code',
    dependencies=[RequireOrigin, Depends(require_human_credential)],
    responses=console_errors(401, 403, 404, 409, 422, 429, 503),
)
async def enter_daemon_device_code(
    actor: Annotated[Principal, Depends(requires())], body: DeviceCode, factory: CurrentSessionFactory
) -> PairingRef:
    return await pairing.enter_device_code(actor.identity, body, factory)


@router.get('/pairings/{pairing_id}', responses=console_errors(401, 403, 404, 409, 422, 503))
async def read_daemon_pairing(
    actor: Annotated[Principal, Depends(requires_read())], db: CurrentReadSession, pairing_id: str
) -> ApprovalView:
    return await pairing.read_pairing(db, actor.account.id, pairing_id)


@router.post(
    '/pairings/{pairing_id}/approve',
    dependencies=[RequireOrigin, Depends(require_human_credential)],
    responses=console_errors(401, 403, 404, 409, 422, 503),
)
async def approve_daemon_pairing(
    actor: Annotated[Principal, Depends(requires())], pairing_id: str, body: Approval, factory: CurrentSessionFactory
) -> ApprovalResult:
    return await pairing.approve_pairing(actor.identity, body, factory, pairing_id)


@router.post(
    '/pairings/{pairing_id}/cancel',
    dependencies=[RequireOrigin, Depends(require_human_credential)],
    responses=console_errors(401, 403, 404, 409, 422, 503),
)
async def cancel_daemon_pairing(
    actor: Annotated[Principal, Depends(requires())], pairing_id: str, factory: CurrentSessionFactory
) -> ApprovalResult:
    return await pairing.cancel_pairing(actor.identity, factory, pairing_id)
