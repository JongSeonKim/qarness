from fastapi import APIRouter

from backend.app.console.api.authorized_writes import (
    DeviceCodeWrite,
    PairingApproveWrite,
    PairingCancelWrite,
)
from backend.app.console.api.responses import console_errors
from backend.app.console.schema.daemon_pairing import ApprovalResult, ApprovalView, PairingRef
from backend.app.console.service import pairing
from backend.app.user.security.session import CurrentActor, RequireOrigin
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter(prefix='/daemon')


@router.post(
    '/device-code',
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 404, 409, 422, 429, 503),
)
async def enter_daemon_device_code(
    command: DeviceCodeWrite,
    factory: CurrentSessionFactory,
) -> PairingRef:
    return await pairing.enter_device_code(command.actor.identity, command.body, factory)


@router.get('/pairings/{pairing_id}', responses=console_errors(401, 403, 404, 409, 503))
async def read_daemon_pairing(actor: CurrentActor, db: CurrentReadSession, pairing_id: str) -> ApprovalView:
    return await pairing.read_pairing(db, actor.account.id, pairing_id)


@router.post(
    '/pairings/{pairing_id}/approve',
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 404, 409, 422, 503),
)
async def approve_daemon_pairing(
    command: PairingApproveWrite,
    factory: CurrentSessionFactory,
    pairing_id: str,
) -> ApprovalResult:
    return await pairing.approve_pairing(command.actor.identity, command.body, factory, pairing_id)


@router.post(
    '/pairings/{pairing_id}/cancel',
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 404, 409, 503),
)
async def cancel_daemon_pairing(
    command: PairingCancelWrite,
    factory: CurrentSessionFactory,
    pairing_id: str,
) -> ApprovalResult:
    return await pairing.cancel_pairing(command.actor.identity, factory, pairing_id)
