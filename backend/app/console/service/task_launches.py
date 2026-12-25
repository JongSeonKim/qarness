"""Answer a PC that asks to start an offer, reports on it, or compares what it holds.

The caller holds the account, daemon owner and registration locks and has checked that the PC speaks for the current
registration.
"""

from typing import TYPE_CHECKING
from uuid import UUID

from backend.app.console.domain import environment as judgement
from backend.app.console.service import task_claims
from backend.app.execution.service import launches
from backend.app.review.service import initial as initial_reviews
from backend.app.user.service import daemon as user_daemon

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from datetime import datetime

    from backend.app.execution.service.launches import Held as Held
    from backend.app.execution.service.launches import Missing as Missing
    from backend.database import AsyncSession


def offer_key(named: tuple[str, str, int]) -> launches.Key | None:
    """The server's names for what the PC calls task, attempt and dispatch generation, if they can be its own."""
    task_id, attempt_id, dispatch_gen = named
    try:
        return launches.Key(UUID(task_id), UUID(attempt_id), dispatch_gen)
    except ValueError:
        return None


async def _cli_versions(db: AsyncSession, owner_id: UUID, *, now: datetime) -> dict[str, str]:
    """The version the PC last reported of each provider's CLI, under the web's provider names."""
    device = (await user_daemon.read_environment_facts(db, owner_id, now=now)).device
    if device is None or device.report is None:
        return {}
    reported = {item.provider: item.version for item in device.report.providers}
    return {
        web: version
        for web, name in judgement.WEB_PROVIDERS.items()
        if (version := reported.get(name)) and version.strip()
    }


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
    key = offer_key(named)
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
        cli_versions=await _cli_versions(db, owner_id, now=now),
        now=now,
    )
    await task_claims.signal(db, owner_id, changes, now)
    return outcome


async def report_progress(
    db: AsyncSession,
    owner_id: UUID,
    generation: int,
    named: tuple[str, str, int],
    report: launches.ProgressReport,
    *,
    now: datetime,
) -> launches.ProgressOutcome:
    """Apply one progress report, and signal what changed."""
    key = offer_key(named)
    if key is None:
        return 'stale_dispatch'
    outcome, changes = await launches.report_progress(db, owner_id, generation, key, report, now=now)
    await task_claims.signal(db, owner_id, changes, now)
    return outcome


async def take_end(
    db: AsyncSession,
    owner_id: UUID,
    generation: int,
    named: tuple[str, str, int],
    report: launches.EndReport,
    *,
    now: datetime,
) -> launches.ReportOutcome:
    """Accept the end report of an offer, and signal what changed.

    A verdict and the first review of it are committed together.
    """
    key = offer_key(named)
    if key is None:
        return 'stale_dispatch'
    outcome, changes, judged = await launches.take_end(db, owner_id, generation, key, report, now=now)
    if judged is not None:
        await initial_reviews.ensure_initial_review(db, judged.run_id, judged.requester_id, judged.seal_hash, now=now)
    await task_claims.signal(db, owner_id, changes, now)
    return outcome


async def reconcile(
    db: AsyncSession,
    owner_id: UUID,
    generation: int,
    named: Sequence[tuple[str, str, int]],
    *,
    held_ids: Collection[str],
    updates: Sequence[launches.TerminationUpdate] = (),
    now: datetime,
) -> tuple[list[Held], list[Missing]]:
    """What was decided about what the PC holds and sent as late confirmations, and what it lacks."""
    keys = [key for item in named if (key := offer_key(item)) is not None]
    held, changes = await launches.reconcile(
        db, owner_id, generation, keys, held_ids=held_ids, updates=updates, now=now
    )
    await task_claims.signal(db, owner_id, changes, now)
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
