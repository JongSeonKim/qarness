"""The attempts of a round as the round screens list them, and the run screen of one of them.

Other people read these, so of a requester's PC only its name and offer as recorded, whether it is connected and when
it was last heard are used. Neither what the PC reported in words nor the specification it was sent is read.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from backend.app.console.schema.runs import Assignment, Attempt, RunDetail, RunProfiles, Step
from backend.app.execution.service import dispatch, runs
from backend.app.user.service import accounts
from backend.app.user.service import daemon as user_daemon

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.app.console.schema.runs import RunAbortCause, TcWaitReason
    from backend.database import AsyncSession

# The results of work that ran, stopping, cleanup and review are not recorded yet. Until they are, the fields that say
# them carry the values the contract sends before that.
_NO_CLEANUP = '정리 기록은 아직 사용할 수 없습니다.'
_OPEN = ('waiting', 'running')


@dataclass(frozen=True, slots=True)
class _Reading:
    """What every attempt of one response is said from."""

    emails: dict[UUID, str]
    links: dict[UUID, user_daemon.Link]


def _attempt(item: runs.Attempt, reading: _Reading) -> Attempt:
    shown = Attempt(
        run_id=item.run_id,
        attempt_no=item.attempt_no,
        status=item.status,
        verdict=None,
        abort_cause=cast('RunAbortCause | None', item.end_cause) if item.status == 'aborted' else None,
        requester_id=item.requester_id,
        requester_name=reading.emails[item.requester_id],
        step_done=0,
        step_total=item.step_count,
        started_at=None,
        version=item.version,
    )
    if item.status == 'waiting':
        link = reading.links.get(item.requester_id)
        reason = dispatch.shown_wait_reason(
            assigned=item.offered,
            job_reason=item.wait_reason,
            offer_reason=None,
            connected=link is not None and link.connection == 'connected',
        )
        if reason is not None:
            # The work of a TC never waits for the reasons only a review has.
            shown.wait_reason = cast('TcWaitReason', reason)
    return shown


async def _detail(db: AsyncSession, item: runs.Attempt, attempt: Attempt, reading: _Reading) -> RunDetail:
    record = await runs.read_record(db, item.run_id)
    offer = record.offer
    # The PC of a run that has ended is not followed any more.
    link = reading.links.get(item.requester_id) if offer is not None and item.status in _OPEN else None
    detail = RunDetail(
        attempt=attempt,
        tc_revision=record.tc_revision,
        profiles=RunProfiles.model_validate({'tc': record.profiles['tc'], 'review': record.profiles.get('review')}),
        review_profiles=[],
        steps=[
            Step(step_id=str(number), position=position, title=title, evidence=[])
            for position, (number, title) in enumerate(record.step_titles, start=1)
        ],
        observations=[],
        exit_unconfirmed=False,
        device_name=offer.device_name if offer else None,
        launch_id=record.launch_id,
        daemon_connection=link.connection if link else 'none',
        last_seen_at=link.last_seen_at if link else None,
        active_step_id=None,
        cleanup_allowed=False,
        cleanup_denied_reason=_NO_CLEANUP,
        pending_evidence=0,
        evidence_recovery='idle',
    )
    if offer is not None:
        detail.assignment = Assignment.model_validate(offer, from_attributes=True)
    if record.ended_at is not None:
        detail.ended_at = record.ended_at
    if item.status == 'aborted':
        ended_by = await accounts.account_emails(db, [record.ended_by] if record.ended_by else [])
        detail.abort_cause = attempt.abort_cause
        detail.abort_actor = ended_by[record.ended_by] if record.ended_by else None
        detail.abort_reason = record.end_reason if record.ended_by else None
    return detail


async def read(
    db: AsyncSession,
    found: dict[UUID, list[runs.Attempt]],
    emails: dict[UUID, str],
    run_id: UUID | None,
    *,
    now: datetime,
) -> tuple[dict[UUID, list[Attempt]], RunDetail | None]:
    """Each TC's attempts, and the detail of ``run_id``, which the caller found among them.

    ``emails`` has every requester. The queries made do not depend on how many attempts there are.
    """
    selected = next((item for items in found.values() for item in items if item.run_id == run_id), None)
    followed = {item.requester_id for items in found.values() for item in items if item.status == 'waiting'}
    if selected is not None and selected.status in _OPEN:
        followed.add(selected.requester_id)
    reading = _Reading(emails, await user_daemon.read_links(db, followed, now=now) if followed else {})
    attempts = {tc: [_attempt(item, reading) for item in items] for tc, items in found.items()}
    if selected is None:
        return attempts, None
    shown = next(item for items in attempts.values() for item in items if item.run_id == run_id)
    return attempts, await _detail(db, selected, shown, reading)
