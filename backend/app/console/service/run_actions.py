"""Cancel a waiting attempt, stop a running one or clean one up, each once for its idempotency key."""

from typing import TYPE_CHECKING

from backend.app.console.schema.rounds import CancelWaiting, Reason, WaitingCancelled
from backend.app.console.schema.runs import Cleanup, StopView
from backend.app.console.service import project_access, rounds, task_claims, task_wake
from backend.app.execution.service import actions as execution_actions
from backend.app.system.service import replay
from backend.app.user.service import accounts, daemon_control, daemon_view, sessions
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service.daemon import Refusal
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime
    from uuid import UUID

    from backend.app.execution.service.launches import Changes
    from backend.common.control_connections import CancelNotice, WakeTarget
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory

type Notify = Callable[[CancelNotice], Awaitable[bool]]


async def _once[Answer: WaitingCancelled | StopView | Cleanup](
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    run_id: UUID,
    body: CancelWaiting | Reason,
    key: str,
    *,
    operation: str,
    answers: type[Answer],
    act: Callable[[AsyncSession, UUID, datetime], Awaitable[tuple[Answer, Changes, CancelNotice | None]]],
) -> tuple[Answer, CancelNotice | None, list[WakeTarget]]:
    """Run ``act`` once for its idempotency key and keep its answer; a repeat of the request restores it.

    ``act`` is given the requester whose PC the run depends on. A restored answer has nothing to tell any PC.
    """
    async with request_transaction(factory) as db:
        target = await execution_actions.find_target(db, run_id)
        ids = sorted({identity.account_id, target.requester_id}) if target is not None else [identity.account_id]
        await accounts.lock_accounts(db, ids)
        actor = await sessions.recheck_session(db, identity, lock=False)
        await project_access.require_qa(db, actor, write=True)
        digest = await replay.round_key(db, key)
        request = replay.round_request(
            identity.account_id, operation, digest, body.model_dump(mode='json', by_alias=True)
        )
        previous = await replay.find_round(db, identity.account_id, digest)
        if previous is not None:
            restored = await rounds.restore_request(db, actor, previous, request)
            if not isinstance(restored, WaitingCancelled | StopView | Cleanup):
                raise ContractFailureError('REQUEST_CHANGED')
            assert isinstance(restored, answers)
            return restored, None, []
        if target is None:
            raise ContractFailureError('NOT_FOUND')
        await project_access.project_for(db, actor, target.project_id)
        await daemon_view.lock_view(db, target.requester_id)
        await user_daemon.lock_registration(db, target.requester_id)
        now = daemon_control.now_utc()
        answer, changes, notice = await act(db, target.requester_id, now)
        await task_claims.signal(db, target.requester_id, changes, now)
        replay.save(db, request, round_id=target.round_id, result=answer.model_dump(mode='json', by_alias=True))
        woken = await task_wake.targets(db)
    return answer, notice, woken


async def _connection(db: AsyncSession, owner_id: UUID, now: datetime) -> str:
    link = (await daemon_view.read_links(db, [owner_id], now=now)).get(owner_id)
    return link.connection if link is not None else 'none'


async def cancel(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    run_id: UUID,
    body: CancelWaiting,
    key: str,
    *,
    operation: str,
    notify: Notify,
    wake: task_wake.Wake,
) -> WaitingCancelled:
    async def act(
        db: AsyncSession, _requester_id: UUID, now: datetime
    ) -> tuple[WaitingCancelled, Changes, CancelNotice | None]:
        result = await execution_actions.cancel_waiting(
            db, run_id, expected_attempt_no=body.expected_attempt_no, actor_id=identity.account_id, now=now
        )
        answer = WaitingCancelled(
            run_id=result.run_id,
            status='aborted',
            abort_cause='waiting_cancelled',
            ended_at=result.ended_at,
        )
        return answer, result.changes, result.notice

    answer, notice, woken = await _once(
        factory, identity, run_id, body, key, operation=operation, answers=WaitingCancelled, act=act
    )
    if notice is not None:
        await notify(notice)
    wake(woken)
    return answer


async def stop(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    run_id: UUID,
    body: Reason,
    key: str,
    *,
    operation: str,
    notify: Notify,
) -> StopView:
    async def act(db: AsyncSession, requester_id: UUID, now: datetime) -> tuple[StopView, Changes, CancelNotice | None]:
        result = await execution_actions.request_stop(
            db,
            run_id,
            expected_attempt_no=body.expected_attempt_no,
            actor_id=identity.account_id,
            reason=body.reason,
            connection=await _connection(db, requester_id, now),
            now=now,
        )
        return StopView.model_validate(result.display, from_attributes=True), result.changes, result.notice

    # A stop frees nothing until the PC reports the end, so there is nobody to wake.
    answer, notice, _ = await _once(
        factory, identity, run_id, body, key, operation=operation, answers=StopView, act=act
    )
    if notice is not None:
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
    wake: task_wake.Wake,
) -> Cleanup:
    """End a running attempt whose PC cannot; that PC learns of the end when it next reconciles."""

    async def act(db: AsyncSession, requester_id: UUID, now: datetime) -> tuple[Cleanup, Changes, None]:
        result = await execution_actions.record_cleanup(
            db,
            run_id,
            expected_attempt_no=body.expected_attempt_no,
            actor_id=identity.account_id,
            reason=body.reason,
            connection=await _connection(db, requester_id, now),
            now=now,
        )
        answer = Cleanup(
            run_id=result.run_id,
            status='aborted',
            recorded_by=identity.account_id,
            recorded_at=result.recorded_at,
            reason=body.reason,
            preserved_count=result.preserved_count,
            exit_confirmed_at=result.exit_confirmed_at,
        )
        return answer, result.changes, None

    answer, _, woken = await _once(factory, identity, run_id, body, key, operation=operation, answers=Cleanup, act=act)
    wake(woken)
    return answer


async def acknowledge_cancel(factory: SessionFactory, *, token: object, notice: CancelNotice) -> None:
    """Record a PC's acknowledgement of this tasks.cancel under the credential it arrived on."""
    async with request_transaction(factory) as db:
        locked = await daemon_control.lock_control_credential(
            db, token=token, device_id=notice.device_id, device_epoch=notice.generation
        )
        if locked is None or isinstance(locked, Refusal):
            return
        if (locked.owner_id, locked.epoch) != (notice.owner_id, notice.generation):
            return
        changes = await execution_actions.acknowledge_stop(
            db,
            notice.run_id,
            owner_id=notice.owner_id,
            generation=notice.generation,
            job_id=notice.job_id,
            assignment_no=notice.assignment_no,
            now=locked.now,
        )
        await task_claims.signal(db, notice.owner_id, changes, locked.now)
