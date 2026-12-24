"""Answer a PC that asks to start an offer, reports that it never did, or compares what it holds.

The caller holds the account, daemon owner and registration locks and has checked that the PC speaks for the current
registration.
"""

from typing import TYPE_CHECKING
from uuid import UUID

from backend.app.console.service import task_claims
from backend.app.execution.service import launches

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from datetime import datetime

    from backend.app.execution.service.launches import Held as Held
    from backend.app.execution.service.launches import Missing as Missing
    from backend.database import AsyncSession


def _key(named: tuple[str, str, int]) -> launches.Key | None:
    """The server's names for what the PC calls task, attempt and dispatch generation, if they can be its own."""
    task_id, attempt_id, dispatch_gen = named
    try:
        return launches.Key(UUID(task_id), UUID(attempt_id), dispatch_gen)
    except ValueError:
        return None


async def start(
    db: AsyncSession,
    owner_id: UUID,
    generation: int,
    named: tuple[str, str, int],
    *,
    request_id: str,
    fingerprint: str,
    capable: bool,
    now: datetime,
) -> launches.StartOutcome:
    """Allow or refuse one start, judging the requester again, and signal what changed."""
    key = _key(named)
    if key is None:
        return 'stale_dispatch'
    permitted, projects = await task_claims.requester_access(db, owner_id)
    outcome, changes = await launches.start(
        db,
        owner_id,
        generation,
        key,
        request_id=request_id,
        fingerprint=fingerprint,
        capable=capable,
        permitted=permitted,
        projects=projects,
        now=now,
    )
    await task_claims.signal(db, changes, now)
    return outcome


async def end_unstarted(
    db: AsyncSession,
    owner_id: UUID,
    generation: int,
    named: tuple[str, str, int],
    report: launches.EndReport,
    *,
    now: datetime,
) -> launches.ReportOutcome:
    """Accept the report of work that was never started, and signal what changed."""
    key = _key(named)
    if key is None:
        return 'stale_dispatch'
    outcome, changes = await launches.end_unstarted(db, owner_id, generation, key, report, now=now)
    await task_claims.signal(db, changes, now)
    return outcome


async def reconcile(
    db: AsyncSession,
    owner_id: UUID,
    generation: int,
    named: Sequence[tuple[str, str, int]],
    *,
    held_ids: Collection[str],
) -> tuple[list[Held], list[Missing]]:
    """What was decided about what the PC holds, and what it was offered and does not hold."""
    keys = [key for item in named if (key := _key(item)) is not None]
    held = await launches.reconcile(db, owner_id, generation, keys)
    return held, await launches.missing(db, owner_id, generation, held=held_ids)


async def started_elsewhere(
    db: AsyncSession, owner_id: UUID, generation: int, *, held_ids: Collection[str]
) -> list[Missing]:
    """Offers allowed to start that the PC no longer holds; a claim reports these and sends no specification."""
    return [
        item
        for item in await launches.missing(db, owner_id, generation, held=held_ids)
        if item.start_decision == 'granted'
    ]
