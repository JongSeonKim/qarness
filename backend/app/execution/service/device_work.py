"""Runs that depend on a person's PC, for the screens and for the end of a PC's registration.

Whatever ends a registration calls these in the same transaction, after the registrations are locked and before the
stream head. A replacement calls the three rules in order, where ``generation`` is the new PC's and they concern what
earlier generations of the same owner hold. A disconnection and an account being disabled only withdraw what was not
allowed to start: what was allowed to start keeps running on the PC, and keeps its slot until a replacement ends it.

The end of a registration also lets new attempts of TCs whose attempts were cleaned up be given to a PC, as it does a
heartbeat that shows the provider's slot free again.
"""

from typing import TYPE_CHECKING

from backend.app.execution.crud import actions as actions_crud
from backend.app.execution.crud import runs as runs_crud
from backend.app.execution.domain import actions as action_rules
from backend.app.execution.service import dispatch, launches

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from uuid import UUID

    from backend.app.execution.service.dispatch import RunChange as RunChange
    from backend.app.execution.service.launches import Changes as Changes
    from backend.database import AsyncSession


async def pending_work(db: AsyncSession, owner_id: UUID) -> tuple[int, int]:
    """How many runs a replacement would stop, and how many it would hand over."""
    return await runs_crud.count_runs(db, owner_id, 'running'), await runs_crud.count_runs(db, owner_id, 'waiting')


async def stopped_by_generation(db: AsyncSession, owner_id: UUID) -> dict[int, int]:
    """How many runs were stopped on each generation of the owner's PC."""
    return await launches.replaced_counts(db, owner_id)


async def stop_started(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> Changes:
    """End the runs the previous PC was allowed to start; judged runs keep their verdict.

    Returns what to signal at the stream head, together with what ``hand_over_unstarted`` returns.
    """
    await _open_retries(db, owner_id, now)
    return await launches.end_replaced(db, owner_id, before=generation, now=now)


async def release_started_occupancy(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> None:
    """Close what the previous PC started or was refused, and free the slots still held for it."""
    await launches.release_replaced(db, owner_id, before=generation, now=now)


async def hand_over_unstarted(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> list[RunChange]:
    """Keep the runs that had not started, with their requester, order and inputs, for the new PC.

    Returns the runs the previous PC had been given, for the caller to signal at the stream head.
    """
    return await dispatch.return_unstarted(db, owner_id, before=generation, now=now)


async def unstarted_rounds(db: AsyncSession, owner_id: UUID) -> set[UUID]:
    """The rounds ``withdraw_unstarted`` writes to, for a caller that locks other rounds with them."""
    return await dispatch.unstarted_rounds(db, owner_id)


async def withdraw_unstarted(db: AsyncSession, owner_id: UUID, *, now: datetime) -> list[RunChange]:
    """Queue again everything the owner's PC was given and not allowed to start, as no PC can start it now.

    Returns the runs to signal at the stream head.
    """
    await _open_retries(db, owner_id, now)
    return await dispatch.return_unstarted(db, owner_id, now=now)


async def _open_retries(db: AsyncSession, owner_id: UUID, now: datetime) -> None:
    held = await actions_crud.held_cleanups(db, owner_id)
    if held:
        await actions_crud.open_retries(db, [row.run_id for row in held], now)


async def raise_link_versions(db: AsyncSession, owner_id: UUID, *, unsettled_only: bool) -> list[RunChange]:
    """Raise the version of the owner's runs that read differently when the PC's connection or session changes.

    Another connection changes every open run; a new session only the running ones with files still to settle.
    """
    rows = await runs_crud.raise_open_versions(db, owner_id, unsettled_only=unsettled_only)
    return [dispatch.RunChange(row.project_id, row.id, row.version) for row in rows]


async def take_capacity(
    db: AsyncSession, owner_id: UUID, used: Mapping[str, int], *, observed_at: datetime, received_at: datetime
) -> None:
    """Open the retries of cleaned runs whose provider a newer capacity report shows unused.

    ``used`` is the slots in use by the daemon's provider names; a provider the report leaves out is not known to be
    free. Only the latest report is kept, so this is judged when it is taken and not when work is given.
    """
    free = [
        row.run_id
        for row in await actions_crud.held_cleanups(db, owner_id)
        if action_rules.provider_slot_empty(
            cleaned_at=row.at, observed_at=observed_at, received_at=received_at, used=used.get(row.provider)
        )
    ]
    if free:
        await actions_crud.open_retries(db, free, received_at)
