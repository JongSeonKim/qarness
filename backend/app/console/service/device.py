"""What a person does to their own registered PC."""

from typing import TYPE_CHECKING

from backend.app.console.service import environment, task_wake
from backend.app.execution.service import device_work as execution_work
from backend.app.execution.service import dispatch, launches
from backend.app.system.service import audit
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema.environment import Revoke
    from backend.app.user.service.sessions import SessionIdentity
    from backend.database.db import SessionFactory


async def revoke(
    identity: SessionIdentity,
    sessions: SessionFactory,
    body: Revoke,
    request_id: UUID,
    *,
    review_dispatch_enabled: bool,
    wake: task_wake.Wake,
) -> None:
    """Disconnect the current PC.

    Work it was allowed to start and the evidence it registered stay; what it was only given is queued again.
    """
    async with request_transaction(sessions) as db:
        actor = await user_sessions.recheck_session(db, identity, lock=True)
        owner_id = actor.account.id
        outcome = await user_daemon.revoke(
            db, owner_id, device_id=body.device_id, expected_generation=body.expected_generation
        )
        if isinstance(outcome, user_daemon.Refusal):
            raise ContractFailureError('STALE_GENERATION')
        # The same generation sent again changes nothing.
        if outcome is None:
            return
        returned = await execution_work.withdraw_unstarted(db, owner_id, now=outcome.retired_at)
        audit.record_daemon_connection(
            db,
            event=audit.AuditEvent.DAEMON_REVOKED,
            actor_id=owner_id,
            actor_role=actor.role,
            subject_id=user_daemon.device_subject_id(owner_id, outcome.device_id),
            request_id=request_id,
            at=outcome.retired_at,
        )
        await db.flush()
        await environment.publish_view(
            db,
            owner_id,
            now=outcome.retired_at,
            review_dispatch_enabled=review_dispatch_enabled,
            changes=launches.Changes(runs=returned, work=dispatch.work_of(returned)),
        )
        woken = await task_wake.targets(db)
    wake(woken)
