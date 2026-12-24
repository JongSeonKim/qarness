from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn

from backend.app.console.schema import daemon_pairing as schema
from backend.app.execution.service import device_work as execution_work
from backend.app.review.service import device_work as review_work
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema.daemon_pairing import Approval, ApprovalResult
    from backend.app.user.service.sessions import SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory

_WEB_CODES = {
    'not_found': 'NOT_FOUND',
    'wrong_owner': 'WRONG_OWNER',
    'pairing_expired': 'PAIRING_EXPIRED',
    'pairing_used': 'PAIRING_USED',
    'stale_generation': 'STALE_GENERATION',
    'registration_conflict': 'REGISTRATION_CONFLICT',
    'invalid_request': 'INVALID_PAYLOAD',
    'rate_limited': 'RATE_LIMITED',
}


def _raise_refusal(refusal: user_daemon.Refusal) -> NoReturn:
    code = _WEB_CODES.get(refusal.code)
    if code is None:
        raise ContractFailureError('INTERNAL')
    raise ContractFailureError(code, retry_after=refusal.retry_after if code == 'RATE_LIMITED' else 0)


def _device(device: user_daemon.DeviceSummary) -> schema.PreviousDevice:
    return schema.PreviousDevice(
        device_id=device.device_id,
        name=device.name,
        os=device.os,
        arch=device.arch,
        connection=device.connection,
    )


@dataclass(frozen=True, slots=True)
class _Impact:
    """Work a replacement would stop or hand over, as read with the screen."""

    running: int = 0
    waiting: int = 0
    reviewing: int = 0
    waiting_review: int = 0


async def _impact(db: AsyncSession, owner_id: UUID) -> _Impact:
    running, waiting = await execution_work.pending_work(db, owner_id)
    reviewing, waiting_review = await review_work.pending_work(db, owner_id)
    return _Impact(running=running, waiting=waiting, reviewing=reviewing, waiting_review=waiting_review)


def _view(view: user_daemon.PairingView, impact: _Impact) -> schema.ApprovalView:
    if isinstance(view, user_daemon.PairingPrompt):
        return schema.ApprovalPrompt(
            kind=view.kind,
            name=view.name,
            os=view.os,
            arch=view.arch,
            checked_at=view.checked_at,
            created_at=view.created_at,
            expires_at=view.expires_at,
            generation=view.generation,
            previous_device=_device(view.previous_device) if view.previous_device is not None else None,
            replaces=view.replaces,
            running=impact.running,
            waiting=impact.waiting,
            reviewing=impact.reviewing,
            waiting_review=impact.waiting_review,
        )
    if isinstance(view, user_daemon.PairingConflict):
        return schema.ApprovalConflict(
            name=view.name,
            os=view.os,
            arch=view.arch,
            expires_at=view.expires_at,
            current_device=_device(view.current_device),
        )
    if isinstance(view, user_daemon.PairingUnavailable):
        return schema.ApprovalUnavailable(reason=view.reason, name=view.name, expires_at=view.expires_at)
    if isinstance(view, user_daemon.PairingProgress):
        return schema.ApprovalProgress(
            phase=view.phase,
            kind=view.kind,
            name=view.name,
            replaces=view.replaces,
            previous_name=view.previous_name,
            expires_at=view.expires_at,
            generation=view.generation,
            reason=view.reason,
        )
    return schema.ApprovalCancelled(name=view.name)


def _result(outcome: user_daemon.ApprovalOutcome) -> ApprovalResult:
    callback = None
    if outcome.callback is not None:
        fields: schema.CallbackFields
        if outcome.callback.code is not None:
            fields = schema.ApprovedCallbackFields(state=outcome.callback.state, code=outcome.callback.code)
        else:
            fields = schema.CancelledCallbackFields(state=outcome.callback.state)
        callback = schema.ApprovalCallback(action=outcome.callback.action, fields=fields)
    return schema.ApprovalResult(phase=outcome.phase, callback=callback)


async def read_pairing(db: AsyncSession, actor_id: UUID, pairing_id: str) -> schema.ApprovalView:
    view = await user_daemon.read_pairing(db, now=user_daemon.now_utc(), actor_id=actor_id, pairing_id=pairing_id)
    if isinstance(view, user_daemon.Refusal):
        _raise_refusal(view)
    replacing = isinstance(view, user_daemon.PairingPrompt) and view.kind == 'replacement'
    return _view(view, await _impact(db, actor_id) if replacing else _Impact())


async def approve_pairing(
    identity: SessionIdentity,
    body: Approval,
    sessions: SessionFactory,
    pairing_id: str,
) -> ApprovalResult:
    refusal: user_daemon.Refusal | None = None
    result: ApprovalResult | None = None
    async with request_transaction(sessions) as db:
        actor = await user_sessions.recheck_session(db, identity, lock=True)
        outcome = await user_daemon.approve(
            db,
            actor_id=actor.account.id,
            pairing_id=pairing_id,
            expected_generation=body.expected_generation,
        )
        if isinstance(outcome, user_daemon.Refusal):
            refusal = outcome
        else:
            result = _result(outcome)
    if refusal is not None:
        _raise_refusal(refusal)
    assert result is not None
    return result


async def cancel_pairing(
    identity: SessionIdentity,
    sessions: SessionFactory,
    pairing_id: str,
) -> ApprovalResult:
    refusal: user_daemon.Refusal | None = None
    result: ApprovalResult | None = None
    async with request_transaction(sessions) as db:
        actor = await user_sessions.recheck_session(db, identity, lock=True)
        outcome = await user_daemon.cancel(
            db,
            actor_id=actor.account.id,
            pairing_id=pairing_id,
        )
        if isinstance(outcome, user_daemon.Refusal):
            refusal = outcome
        else:
            result = _result(outcome)
    if refusal is not None:
        _raise_refusal(refusal)
    assert result is not None
    return result


async def enter_device_code(
    identity: SessionIdentity,
    body: schema.DeviceCode,
    sessions: SessionFactory,
) -> schema.PairingRef:
    refusal: user_daemon.Refusal | None = None
    result: schema.PairingRef | None = None
    async with request_transaction(sessions) as db:
        actor = await user_sessions.recheck_session(db, identity, lock=True)
        outcome = await user_daemon.enter_user_code(db, actor_id=actor.account.id, user_code=body.user_code)
        if isinstance(outcome, user_daemon.Refusal):
            refusal = outcome
        else:
            result = schema.PairingRef(pairing_id=outcome.pairing_id)
    if refusal is not None:
        _raise_refusal(refusal)
    assert result is not None
    return result
