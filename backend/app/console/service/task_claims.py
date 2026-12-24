"""Answer a PC that asks for work: judge the requester and the PC, assign, and signal what changed.

The caller holds the account, daemon owner and registration locks and has checked that the PC speaks for the current
registration.
"""

from typing import TYPE_CHECKING, cast

from backend.app.console.crud import changes as changes_crud
from backend.app.console.domain import environment as judgement
from backend.app.console.service import environment
from backend.app.execution.service import dispatch
from backend.app.execution.service.dispatch import Offer as Offer
from backend.app.user.service import accounts, sessions
from backend.app.user.service import daemon as user_daemon

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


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

    What the PC was given, was not allowed to start and does not hold comes back first and whatever its state, so that
    a lost answer is recovered; only ``limit`` above zero adds a new one.
    """
    if offer := await dispatch.unstarted(db, owner_id, generation, held=held):
        return offer
    role = await accounts.find_human_role(db, owner_id)
    if role is None or not {'console.qa.read', 'console.qa.write'} <= await sessions.account_permissions(
        db, owner_id, role
    ):
        return None

    facts = await user_daemon.read_environment_facts(db, owner_id, now=now)
    device = facts.device
    assert device is not None  # The caller locked the registration the PC speaks for.
    surroundings = environment.surroundings_of(facts, now=now)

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
        projects=await sessions.account_project_scope(db, owner_id, role),
        readiness=readiness,
        person_limit=person_limit,
        claim=limit > 0,
        now=now,
    )
    await signal_runs(db, turn.changes, now)
    return turn.offer


async def signal_runs(db: AsyncSession, changes: list[dispatch.RunChange], now: datetime) -> None:
    """Record one signal for each run whose screen changed. No business row is locked after this."""
    await changes_crud.record_run_changes(
        db, [(change.project_id, change.run_id, change.version) for change in changes], now
    )
