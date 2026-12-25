"""Answer a PC that asks for work: judge the requester and the PC, assign, and signal what changed.

The caller holds the account, daemon owner and registration locks and has checked that the PC speaks for the current
registration.
"""

from typing import TYPE_CHECKING, cast

from backend.app.console.crud import changes as changes_crud
from backend.app.console.domain import environment as judgement
from backend.app.console.service import environment, inbox
from backend.app.execution.service import dispatch, launches
from backend.app.execution.service.dispatch import Offer as Offer
from backend.app.user.service import accounts, sessions
from backend.app.user.service import daemon as user_daemon

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def requester_access(db: AsyncSession, owner_id: UUID) -> tuple[bool, list[UUID] | None]:
    """Whether the requester may still run QA work, and in which projects; no projects means every one."""
    role = await accounts.find_human_role(db, owner_id)
    if role is None:
        return False, []
    permitted = {'console.qa.read', 'console.qa.write'} <= await sessions.account_permissions(db, owner_id, role)
    return permitted, await sessions.account_project_scope(db, owner_id, role)


async def claim(
    db: AsyncSession,
    owner_id: UUID,
    generation: int,
    *,
    limit: int,
    held: Collection[str],
    person_limit: int,
    review_dispatch_enabled: bool,
    now: datetime,
) -> dispatch.Offer | None:
    """One assignment for this generation of the owner's PC, or nothing.

    What the PC was given, was not allowed to start and does not hold comes back first, so that a lost answer is
    recovered; only ``limit`` above zero adds a new one. Someone who may no longer see that work gets nothing, and the
    offer is withdrawn. A PC that is not connected is given nothing new and no wait reason is recorded for it.
    """
    again = await dispatch.unstarted(db, owner_id, generation, held=held)
    permitted, projects = await requester_access(db, owner_id)
    if again is not None:
        if permitted and (projects is None or again.project_id in projects):
            return again.offer
        returned = await dispatch.return_unstarted(db, owner_id, job_id=again.offer.job_id, now=now)
        await signal_runs(db, owner_id, returned, now)
        return None
    if not permitted:
        return None

    facts = await user_daemon.read_environment_facts(db, owner_id, now=now)
    device = facts.device
    assert device is not None  # The caller locked the registration the PC speaks for.
    surroundings = environment.surroundings_of(facts, now=now)
    if surroundings.connection != 'connected':
        return None

    def readiness(work: dispatch.Role, profile: dispatch.Profile | None) -> str | None:
        if profile is None:
            return 'profile_required'
        choice = judgement.SavedChoice(
            cast('judgement.WebProvider', profile.provider),
            profile.model,
            cast('judgement.Effort | None', profile.effort),
        )
        return judgement.wait_reason(surroundings, choice, work)

    turn = await dispatch.give(
        db,
        owner_id,
        dispatch.Device(device.device_id, generation, device.name, device.os, device.arch),
        roles=('tc', 'review') if review_dispatch_enabled else ('tc',),
        projects=projects,
        readiness=readiness,
        person_limit=person_limit,
        claim=limit > 0,
        now=now,
    )
    await signal_runs(db, owner_id, turn.changes, now)
    return turn.offer


async def signal_runs(db: AsyncSession, owner_id: UUID, changes: list[dispatch.RunChange], now: datetime) -> None:
    """Signal the owner's runs that were given, taken back or wait for another reason.

    No business row is locked after this.
    """
    await signal(db, owner_id, launches.Changes(runs=changes, work=dispatch.work_of(changes)), now)


async def signal(db: AsyncSession, owner_id: UUID, changes: launches.Changes, now: datetime) -> None:
    """Record one signal for each round and run whose screen changed, and one for the owner's work.

    The inbox items these changes cause are written first, and no business row is locked after them. One call signals
    everything a transaction changed, so that stream heads are taken in one order.
    """
    told = await inbox.note_runs(db, owner_id, changes.runs, now)
    await changes_crud.record_changes(
        db,
        [(change.project_id, change.round_id, change.version) for change in changes.rounds],
        told,
        now,
        runs=[(change.project_id, change.run_id, change.version) for change in changes.runs],
        work={owner_id: changes.work},
    )
