"""Cancel a waiting attempt, stop a running one or clean one up, each once for its idempotency key."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.app.console.schema.rounds import CancelWaiting, Reason, WaitingCancelled
from backend.app.console.schema.runs import Cleanup, StopView
from backend.app.console.service import project_access, rounds, task_claims
from backend.app.execution.service import actions as execution_actions
from backend.app.system.service import replay
from backend.app.user.service import accounts, sessions
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service.daemon import Refusal
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from uuid import UUID

    from backend.common.control_connections import CancelNotice
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory

type Notify = Callable[[CancelNotice], Awaitable[bool]]


@dataclass(frozen=True, slots=True)
class _Prepared:
    target: execution_actions.Target | None
    request: replay.Request
    restored: WaitingCancelled | StopView | Cleanup | None


async def _prepare(
    db: AsyncSession,
    identity: sessions.SessionIdentity,
    run_id: UUID,
    body: CancelWaiting | Reason,
    key: str,
    *,
    operation: str,
) -> _Prepared:
    target = await execution_actions.find_target(db, run_id)
    ids = sorted({identity.account_id, target.requester_id}) if target is not None else [identity.account_id]
    await accounts.lock_accounts(db, ids)
    actor = await sessions.recheck_session(db, identity, lock=False)
    await project_access.require_qa(db, actor, write=True)
    digest = await replay.round_key(db, key)
    request = replay.round_request(identity.account_id, operation, digest, body.model_dump(mode='json', by_alias=True))
    previous = await replay.find_round(db, identity.account_id, digest)
    if previous is not None:
        restored = await rounds.restore_request(db, actor, previous, request)
        if not isinstance(restored, WaitingCancelled | StopView | Cleanup):
            raise ContractFailureError('REQUEST_CHANGED')
        return _Prepared(target, request, restored)
    if target is None:
        raise ContractFailureError('NOT_FOUND')
    await project_access.project_for(db, actor, target.project_id)
    await user_daemon.lock_view(db, target.requester_id)
    await user_daemon.lock_registration(db, target.requester_id)
    return _Prepared(target, request, None)


async def cancel(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    run_id: UUID,
    body: CancelWaiting,
    key: str,
    *,
    operation: str,
    notify: Notify | None = None,
) -> WaitingCancelled:
    notice = None
    async with request_transaction(factory) as db:
        prepared = await _prepare(db, identity, run_id, body, key, operation=operation)
        if prepared.restored is not None:
            assert isinstance(prepared.restored, WaitingCancelled)
            return prepared.restored
        assert prepared.target is not None
        now = user_daemon.now_utc()
        result = await execution_actions.cancel_waiting(
            db, run_id, expected_attempt_no=body.expected_attempt_no, actor_id=identity.account_id, now=now
        )
        await task_claims.signal(db, result.changes, now)
        answer = WaitingCancelled(
            run_id=result.run_id,
            status='aborted',
            abort_cause='waiting_cancelled',
            ended_at=result.ended_at,
        )
        replay.save(
            db,
            prepared.request,
            round_id=prepared.target.round_id,
            result=answer.model_dump(mode='json', by_alias=True),
        )
        notice = result.notice
    if notice is not None and notify is not None:
        await notify(notice)
    return answer


async def stop(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    run_id: UUID,
    body: Reason,
    key: str,
    *,
    operation: str,
    notify: Notify | None = None,
) -> StopView:
    notice = None
    async with request_transaction(factory) as db:
        prepared = await _prepare(db, identity, run_id, body, key, operation=operation)
        if prepared.restored is not None:
            assert isinstance(prepared.restored, StopView)
            return prepared.restored
        assert prepared.target is not None
        now = user_daemon.now_utc()
        links = await user_daemon.read_links(db, [prepared.target.requester_id], now=now)
        link = links.get(prepared.target.requester_id)
        result = await execution_actions.request_stop(
            db,
            run_id,
            expected_attempt_no=body.expected_attempt_no,
            actor_id=identity.account_id,
            reason=body.reason,
            connection=link.connection if link is not None else 'none',
            now=now,
        )
        await task_claims.signal(db, result.changes, now)
        answer = StopView(
            run_id=result.run_id,
            phase=result.phase,
            exit_unconfirmed=result.exit_unconfirmed,
            pending_evidence=result.pending_evidence,
        )
        replay.save(
            db,
            prepared.request,
            round_id=prepared.target.round_id,
            result=answer.model_dump(mode='json', by_alias=True),
        )
        notice = result.notice
    if notice is not None and notify is not None:
        await notify(notice)
    return answer


async def clean_up(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    run_id: UUID,
    body: Reason,
    key: str,
    *,
    operation: str,
) -> Cleanup:
    """End a running attempt whose PC cannot, without telling the PC: it learns of it when it next reconciles."""
    async with request_transaction(factory) as db:
        prepared = await _prepare(db, identity, run_id, body, key, operation=operation)
        if prepared.restored is not None:
            assert isinstance(prepared.restored, Cleanup)
            return prepared.restored
        assert prepared.target is not None
        now = user_daemon.now_utc()
        links = await user_daemon.read_links(db, [prepared.target.requester_id], now=now)
        link = links.get(prepared.target.requester_id)
        result = await execution_actions.record_cleanup(
            db,
            run_id,
            expected_attempt_no=body.expected_attempt_no,
            actor_id=identity.account_id,
            reason=body.reason,
            connection=link.connection if link is not None else 'none',
            now=now,
        )
        await task_claims.signal(db, result.changes, now)
        answer = Cleanup(
            run_id=result.run_id,
            status='aborted',
            recorded_by=identity.account_id,
            recorded_at=result.recorded_at,
            reason=body.reason,
            preserved_count=result.preserved_count,
            exit_confirmed_at=result.exit_confirmed_at,
        )
        replay.save(
            db,
            prepared.request,
            round_id=prepared.target.round_id,
            result=answer.model_dump(mode='json', by_alias=True),
        )
    return answer


async def acknowledge_cancel(
    factory: SessionFactory,
    *,
    token: object,
    device_id: str,
    device_epoch: int,
    owner_id: UUID,
    generation: int,
    job_id: UUID,
    run_id: UUID,
    assignment_no: int,
) -> None:
    """Record a PC's tasks.cancel acknowledgement under the credential it arrived on."""
    async with request_transaction(factory) as db:
        locked = await user_daemon.lock_control_credential(
            db, token=token, device_id=device_id, device_epoch=device_epoch
        )
        if locked is None or isinstance(locked, Refusal):
            return
        if (locked.owner_id, locked.epoch) != (owner_id, generation):
            return
        changes = await execution_actions.acknowledge_stop(
            db,
            run_id,
            owner_id=owner_id,
            generation=generation,
            job_id=job_id,
            assignment_no=assignment_no,
            now=locked.now,
        )
        await task_claims.signal(db, changes, locked.now)
