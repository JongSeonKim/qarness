# With registrations locked, end runs before closing offers or replacement will miss them.
# Hand over unstarted work in the same transaction before taking any stream head.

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
    return await runs_crud.count_runs(db, owner_id, 'running'), await runs_crud.count_runs(db, owner_id, 'waiting')


async def stopped_by_generation(db: AsyncSession, owner_id: UUID) -> dict[int, int]:
    return await launches.replaced_counts(db, owner_id)


async def stop_started(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> Changes:
    await _open_retries(db, owner_id, now)
    return await launches.end_replaced(db, owner_id, before=generation, now=now)


async def release_started_occupancy(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> None:
    await launches.release_replaced(db, owner_id, before=generation, now=now)


async def hand_over_unstarted(db: AsyncSession, owner_id: UUID, *, generation: int, now: datetime) -> list[RunChange]:
    return await dispatch.return_unstarted(db, owner_id, before=generation, now=now)


async def unstarted_rounds(db: AsyncSession, owner_id: UUID) -> set[UUID]:
    # Include these rounds in the caller's lock order to avoid deadlocks during withdrawal.
    return await dispatch.unstarted_rounds(db, owner_id)


async def withdraw_unstarted(db: AsyncSession, owner_id: UUID, *, now: datetime) -> list[RunChange]:
    # A disconnected PC may still be running granted work, so only withdraw unstarted offers.
    await _open_retries(db, owner_id, now)
    return await dispatch.return_unstarted(db, owner_id, now=now)


async def _open_retries(db: AsyncSession, owner_id: UUID, now: datetime) -> None:
    held = await actions_crud.held_cleanups(db, owner_id)
    if held:
        await actions_crud.open_retries(db, [row.run_id for row in held], now)


async def raise_link_versions(db: AsyncSession, owner_id: UUID, *, unsettled_only: bool) -> list[RunChange]:
    rows = await runs_crud.raise_open_versions(db, owner_id, unsettled_only=unsettled_only)
    return [dispatch.RunChange(row.project_id, row.id, row.version) for row in rows]


async def take_capacity(
    db: AsyncSession, owner_id: UUID, used: Mapping[str, int], *, observed_at: datetime, received_at: datetime
) -> None:
    # Check each report on arrival. The next one can overwrite the only evidence that the provider was free.
    free = [
        row.run_id
        for row in await actions_crud.held_cleanups(db, owner_id)
        if action_rules.provider_slot_empty(
            cleaned_at=row.at, observed_at=observed_at, received_at=received_at, used=used.get(row.provider)
        )
    ]
    if free:
        await actions_crud.open_retries(db, free, received_at)
