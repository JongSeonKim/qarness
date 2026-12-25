"""The attempts of a round as the round screens list and count them, and the run screen of one of them.

Other people read these, so of a requester's PC only its name and offer as recorded, whether it is connected and when
it was last heard are used. Of what was reported in words, only what the executing agent wrote of its verdict and steps
is shown; the reason a PC gave for an end and the specification it was sent are not read.
"""

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, cast

from backend.app.console.schema.rounds import RoundSummary, VerdictCounts
from backend.app.console.schema.runs import (
    Assignment,
    Attempt,
    Cleanup,
    Observation,
    RunDetail,
    RunProfiles,
    Step,
    StopView,
)
from backend.app.execution.service import dispatch, runs
from backend.app.user.service import accounts
from backend.app.user.service import daemon as user_daemon

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from datetime import datetime
    from uuid import UUID

    from backend.app.console.schema.runs import Provider, RunAbortCause, TcWaitReason
    from backend.database import AsyncSession

# Why a run cannot be cleaned up now, as the screen says it.
_CLEANUP_DENIALS = {
    'ended': '이미 끝난 실행입니다.',
    'waiting': '아직 시작하지 않은 실행입니다.',
    'use_stop': '멈추려면 「실행 중단」을 누르세요.',
    'no_permission': '회차를 변경할 권한이 없습니다.',
}


@dataclass(frozen=True, slots=True)
class _Reading:
    """What every attempt of one response is said from."""

    emails: dict[UUID, str]
    links: dict[UUID, user_daemon.Link]


def _attempt(item: runs.Attempt, reading: _Reading) -> Attempt:
    link = reading.links.get(item.requester_id)
    connection = link.connection if link is not None else 'none'
    stop = runs.stop_view_for_attempt(item, connection)
    shown = Attempt(
        run_id=item.run_id,
        attempt_no=item.attempt_no,
        status=item.status,
        # Kept with a verdict only, which a run waiting for its files or ended without one does not have.
        verdict=item.verdict,
        abort_cause=cast('RunAbortCause | None', item.end_cause) if item.status == 'aborted' else None,
        requester_id=item.requester_id,
        requester_name=reading.emails[item.requester_id],
        step_done=item.step_done,
        step_total=item.step_count,
        started_at=item.started_at,
        version=item.version,
    )
    if stop is not None:
        shown.stop = StopView(
            run_id=stop.run_id,
            phase=stop.phase,
            exit_unconfirmed=stop.exit_unconfirmed,
            pending_evidence=stop.pending_evidence,
        )
    if runs.exit_unconfirmed_for_attempt(item, connection):
        shown.exit_unconfirmed = True
    if item.status == 'waiting':
        reason = dispatch.shown_wait_reason(
            assigned=item.offered,
            job_reason=item.wait_reason,
            offer_reason=item.offer_wait_reason,
            connected=connection == 'connected',
        )
        if reason is not None:
            # The work of a TC never waits for the reasons only a review has.
            shown.wait_reason = cast('TcWaitReason', reason)
        if reason == 'cleanup':
            shown.wait_device_name = item.cleaned_device_name
        if reason == 'not_ready':
            shown.wait_provider = cast('Provider', item.tc_provider)
    return shown


def _step(
    step_id: str,
    position: int,
    title: str,
    result: runs.StepResult | None,
    evidence: tuple[runs.EvidenceItem, ...],
) -> Step:
    """A step with the fields of its result only once there is one, and then only those it has."""
    said: dict[str, object] = {}
    if result is not None:
        said = {name: value for name, value in asdict(result).items() if value is not None}
    files = [asdict(item) for item in evidence]
    return Step.model_validate({'step_id': step_id, 'position': position, 'title': title, 'evidence': files} | said)


async def _detail(
    db: AsyncSession, item: runs.Attempt, attempt: Attempt, reading: _Reading, *, can_write: bool
) -> RunDetail:
    record = await runs.read_record(db, item.run_id)
    offer = record.offer
    # The PC of a run that has ended is not followed any more.
    link = reading.links.get(item.requester_id) if offer is not None and item.status in runs.OPEN_STATUSES else None
    connection = link.connection if link is not None else 'none'
    denial = runs.cleanup_denial_for_record(record, connection, can_write=can_write)
    detail = RunDetail(
        attempt=attempt,
        tc_revision=record.tc_revision,
        profiles=RunProfiles.model_validate({'tc': record.profiles['tc'], 'review': record.profiles.get('review')}),
        review_profiles=[],
        steps=[
            _step(
                str(number),
                position,
                title,
                record.step_results.get(str(number)),
                record.step_evidence.get(str(number), ()),
            )
            for position, (number, title) in enumerate(record.step_titles, start=1)
        ],
        observations=[Observation.model_validate(seen, from_attributes=True) for seen in record.observations],
        exit_unconfirmed=runs.exit_unconfirmed_for_record(record, connection),
        device_name=offer.device_name if offer else None,
        launch_id=record.launch_id,
        daemon_connection=connection,
        last_seen_at=link.last_seen_at if link else None,
        active_step_id=None,
        cleanup_allowed=denial is None,
        cleanup_denied_reason=_CLEANUP_DENIALS[denial] if denial is not None else None,
        pending_evidence=runs.pending_evidence_for_record(record),
        evidence_recovery=runs.evidence_recovery_for_record(
            record, connection, session_started_at=link.session_started_at if link else None
        ),
    )
    if offer is not None:
        detail.assignment = Assignment.model_validate(offer, from_attributes=True)
    if record.ended_at is not None:
        detail.ended_at = record.ended_at
    if item.verdict is not None:
        detail.verdict_reason = item.verdict_reason
    if item.status == 'aborted':
        ended_by = await accounts.account_emails(db, [record.ended_by] if record.ended_by else [])
        detail.abort_cause = attempt.abort_cause
        detail.abort_actor = ended_by[record.ended_by] if record.ended_by else None
        detail.abort_reason = record.end_reason if record.ended_by else None
        if record.cleanup is not None:
            detail.cleanup = Cleanup(run_id=item.run_id, status='aborted', **asdict(record.cleanup))
    elif item.status == 'running' and record.stop_requested:
        cause = runs.stopping_cause_for_record(record)
        if cause is not None:
            detail.abort_cause = cast('RunAbortCause', cause)
    return detail


async def _reading(db: AsyncSession, items: list[runs.Attempt], emails: dict[UUID, str], *, now: datetime) -> _Reading:
    followed = {item.requester_id for item in items if item.status in runs.OPEN_STATUSES}
    return _Reading(emails, await user_daemon.read_links(db, followed, now=now) if followed else {})


async def summaries(
    db: AsyncSession, finalized: Mapping[UUID, bool], *, now: datetime
) -> dict[UUID, tuple[runs.RoundPhase, RoundSummary]]:
    """The phase and summary of each round, told whether it is finalized.

    Cases are counted in the database, so neither the queries made nor the rows read grow with the attempts.
    """
    groups = await runs.latest_run_groups(db, finalized)
    followed = {group.requester_id for found in groups.values() for group in found if group.requester_id is not None}
    links = await user_daemon.read_links(db, followed, now=now) if followed else {}
    connections = {owner: link.connection for owner, link in links.items()}
    said = {}
    for round_id, frozen in finalized.items():
        counted = runs.tally(groups.get(round_id, ()), connections)
        said[round_id] = (
            runs.round_phase(counted, finalized=frozen),
            RoundSummary(
                waiting=counted.waiting,
                running=counted.running,
                stopping=counted.stopping,
                unconfirmed=counted.unconfirmed,
                ended=counted.ended,
                unexecuted=counted.unexecuted,
                verdict_counts=VerdictCounts.model_validate({
                    code: counted.verdicts.get(code, 0) for code in ('PASS', 'FAIL', 'BLOCKED', 'INCONCLUSIVE')
                }),
                reviewing=None,
                attention=None,
                attention_pct=None,
                unjudged_attention=None,
                can_finalize=None,
                cause_counts=None,
            ),
        )
    return said


async def listed(db: AsyncSession, items: Collection[runs.Attempt], *, now: datetime) -> dict[UUID, Attempt]:
    """Each attempt by run ID, said as the round screens say it; the queries made do not depend on how many."""
    found = list(items)
    emails = await accounts.account_emails(db, [item.requester_id for item in found])
    reading = await _reading(db, found, emails, now=now)
    return {item.run_id: _attempt(item, reading) for item in found}


async def read(
    db: AsyncSession,
    found: dict[UUID, list[runs.Attempt]],
    emails: dict[UUID, str],
    run_id: UUID | None,
    *,
    can_write: bool,
    now: datetime,
) -> tuple[dict[UUID, list[Attempt]], RunDetail | None]:
    """Each TC's attempts, and the detail of ``run_id``, which the caller found among them.

    ``emails`` has every requester, and ``can_write`` is whether the reader may change the round. The queries made do
    not depend on how many attempts there are.
    """
    selected = next((item for items in found.values() for item in items if item.run_id == run_id), None)
    reading = await _reading(db, [item for items in found.values() for item in items], emails, now=now)
    attempts = {tc: [_attempt(item, reading) for item in items] for tc, items in found.items()}
    if selected is None:
        return attempts, None
    shown = next(item for items in attempts.values() for item in items if item.run_id == run_id)
    return attempts, await _detail(db, selected, shown, reading, can_write=can_write)
