"""Runs that depend on a person's PC, for the screens and for a PC replacement.

No run is assigned to a PC yet, so there is nothing to count, stop or hand over. A replacement calls the three rules
in the transaction that registers the new PC, after the registrations are locked and before the stream head.
``generation`` is the new PC's: the rules concern what earlier generations of the same owner hold.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def pending_work(db: AsyncSession, owner_id: UUID) -> tuple[int, int]:  # ruff:ignore[unused-async]
    """How many runs a replacement would stop, and how many it would hand over."""
    return 0, 0


async def stopped_by_generation(db: AsyncSession, owner_id: UUID) -> dict[int, int]:  # ruff:ignore[unused-async]
    """How many runs were stopped on each generation of the owner's PC."""
    return {}


async def stop_started(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> None:
    """End the runs the previous PC was allowed to start; judged runs keep their verdict."""


async def release_started_occupancy(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> None:
    """Free the server's slots still held for runs the previous PC started."""


async def hand_over_unstarted(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> None:
    """Keep the runs that had not started, with their requester, order and inputs, for the new PC."""
