"""Review attempts that depend on a person's PC, for the screens and for a PC replacement.

No review is assigned to a PC yet, so there is nothing to count, stop or hand over. A replacement calls both rules in
the transaction that registers the new PC. They concern only reviews the owner requested; another person's review is
left as it is. ``generation`` is the new PC's.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def pending_work(db: AsyncSession, owner_id: UUID) -> tuple[int, int]:  # ruff:ignore[unused-async]
    """How many reviews a replacement would stop, and how many it would hand over."""
    return 0, 0


async def stopped_by_generation(db: AsyncSession, owner_id: UUID) -> dict[int, int]:  # ruff:ignore[unused-async]
    """How many reviews were stopped on each generation of the owner's PC."""
    return {}


async def stop_started(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> None:
    """End the review attempts running on the previous PC."""


async def hand_over_unstarted(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> None:
    """Keep the reviews that had not started for the new PC."""
