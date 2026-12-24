"""Runs that depend on a person's PC, for the screens and for the end of a PC's registration.

Whatever ends a registration calls these in the same transaction, after the registrations are locked and before the
stream head. A replacement calls the three rules in order, where ``generation`` is the new PC's and they concern what
earlier generations of the same owner hold. A disconnection and an account being disabled only withdraw what was not
allowed to start: what was allowed to start keeps running on the PC, and keeps its slot until a replacement ends it.
"""

from typing import TYPE_CHECKING

from backend.app.execution.crud import runs as runs_crud
from backend.app.execution.service import dispatch, launches

if TYPE_CHECKING:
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
    return await dispatch.return_unstarted(db, owner_id, now=now)
