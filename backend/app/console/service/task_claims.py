# The caller verifies the registration under account, daemon owner and registration locks to prevent replacement.

from typing import TYPE_CHECKING, cast

from backend.app.console.crud import changes as changes_crud
from backend.app.console.domain import environment as judgement
from backend.app.console.service import environment, inbox
from backend.app.execution.service import dispatch, launches
from backend.app.execution.service.dispatch import Offer as Offer
from backend.app.user.service import accounts, daemon_view, sessions

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def requester_access(db: AsyncSession, owner_id: UUID) -> tuple[bool, list[UUID] | None]:
    # None means all projects. Treating an empty list the same way would broaden access.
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
    # Recover a lost reply before applying the new-work limit, even at zero. Recheck access before resending the offer.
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

    facts = await daemon_view.read_environment_facts(db, owner_id, now=now)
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
    # Call last because signaling takes stream heads and no business locks may follow.
    await signal(db, owner_id, launches.Changes(runs=changes, work=dispatch.work_of(changes)), now)


async def signal(db: AsyncSession, owner_id: UUID, changes: launches.Changes, now: datetime) -> None:
    # Write the inbox first and signal all changes together so each stream head is locked once in a consistent order.
    told = await inbox.note_runs(db, owner_id, changes.runs, now)
    await changes_crud.record_changes(
        db,
        [(change.project_id, change.round_id, change.version) for change in changes.rounds],
        told,
        now,
        runs=[(change.project_id, change.run_id, change.version) for change in changes.runs],
        work={owner_id: changes.work},
    )
