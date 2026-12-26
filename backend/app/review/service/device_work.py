# These hooks run during PC replacement but have no work until reviews can be assigned to a PC.

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def pending_work(db: AsyncSession, owner_id: UUID) -> tuple[int, int]:  # ruff:ignore[unused-async]
    return 0, 0


async def stopped_by_generation(db: AsyncSession, owner_id: UUID) -> dict[int, int]:  # ruff:ignore[unused-async]
    return {}


async def stop_started(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> None:
    pass


async def hand_over_unstarted(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> None:
    pass
