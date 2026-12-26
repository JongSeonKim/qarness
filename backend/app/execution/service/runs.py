"""Attempts, the definition they freeze and the work they queue for the requester's PC."""

import secrets
import string

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import uuid4

from backend.app.catalog.service import test_cases
from backend.app.execution.crud import artifacts as artifacts_crud
from backend.app.execution.crud import runs as runs_crud
from backend.app.execution.domain import actions as action_rules
from backend.app.execution.domain import evidence, job_spec, results
from backend.app.execution.domain import stop as stop_rules
from backend.app.execution.domain import summary as summary_rules
from backend.app.execution.domain.job_spec import Agent as Agent  # ruff:ignore[typing-only-first-party-import]
from backend.app.execution.domain.runs import OPEN_STATUSES as OPEN_STATUSES
from backend.app.execution.domain.runs import Latest as Latest
from backend.app.execution.domain.runs import next_attempt as next_attempt
from backend.app.execution.domain.summary import RoundPhase as RoundPhase
from backend.app.execution.domain.summary import round_phase as round_phase
from backend.app.execution.domain.summary import tally as tally
from backend.app.execution.model import runs as run_model
from backend.app.guide.service import guides

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime
    from uuid import UUID

    from backend.app.execution.domain.results import StepStatus, Verdict
    from backend.database import AsyncSession

type Role = Literal['tc', 'review']
type Status = Literal['waiting', 'running', 'recorded', 'aborted']

_TAG_ALPHABET = string.ascii_lowercase + string.digits


@dataclass(frozen=True, slots=True)
class Attempt:
    run_id: UUID
    attempt_no: int
    status: Status
    version: int
    requester_id: UUID
    step_count: int
    step_done: int
    verdict: Verdict | None
    verdict_reason: str | None
    requested_at: datetime
    started_at: datetime | None
    # Why it ended without a verdict.
    end_cause: str | None
    # Whether a PC has been given the work and not yet allowed to start it, and why it was last not given to one.
    offered: bool
    wait_reason: str | None
    # What that PC reports it is waiting for.
    offer_wait_reason: str | None
    # The provider of the TC profile the attempt was accepted with.
    tc_provider: str
    launch_granted: bool
    stop_requested: bool
    stop_received: bool
    exit_state: str | None
    pending_files: int
    # While this one waits on a cleanup, the PC of the newest earlier attempt of the TC that was cleaned up.
    cleaned_device_name: str | None


@dataclass(frozen=True, slots=True)
class Cleanup:
    """A person ending a run without its PC."""

    recorded_by: UUID
    recorded_at: datetime
    reason: str | None
    preserved_count: int
    exit_confirmed_at: datetime | None


@dataclass(frozen=True, slots=True)
class Offer:
    """The PC a run was given to and the profile asked of it, as recorded then."""

    device_id: str
    generation: int
    assignment_no: int
    device_name: str
    os: str
    arch: str
    profile_id: UUID
    revision: int
    provider: str
    requested_model: str
    reasoning_effort: str | None


@dataclass(frozen=True, slots=True)
class StepResult:
    """What the end report said of one step: what was seen, or for a step that was not run why not."""

    outcome: StepStatus
    observation: str | None
    reason: str | None
    evidence_kinds: tuple[str, ...]
    criteria_version: int
    quarantined_count: int
    missing_count: int


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    """One registered original file as the run screen lists it."""

    evidence_id: UUID
    name: str
    media_type: str
    registered_at: datetime
    bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Observation:
    launch_id: UUID
    provider: str
    cli_version: str | None
    applied_revision: int | None
    observed_model: str | None
    source: Literal['provider_event', 'unknown']


@dataclass(frozen=True, slots=True)
class Record:
    """What one run keeps beyond what the list of attempts says."""

    run_id: UUID
    run_status: Status
    tc_revision: int
    step_titles: tuple[tuple[int, str], ...]
    # The requested profile of each role, as stored at acceptance.
    profiles: dict[str, dict[str, object] | None]
    offer: Offer | None
    launch_id: UUID | None
    stop_requested: bool
    stop_received: bool
    stored_result: dict[str, object] | None
    exit_state: str | None
    result_at: datetime | None
    assigned_provider: str
    requested_model: str
    ended_at: datetime | None
    # The person who ended it and what they wrote; neither when the PC or the server did.
    ended_by: UUID | None
    end_reason: str | None
    # By step ID; empty until an end report with a result in the agreed form is taken.
    step_results: dict[str, StepResult]
    # Registered originals by step ID, in artifact ID order.
    step_evidence: dict[str, tuple[EvidenceItem, ...]]
    observations: tuple[Observation, ...]
    # The listed files that are neither registered, quarantined nor missing.
    pending_evidence: int
    cleanup: Cleanup | None


@dataclass(frozen=True, slots=True)
class NewRun:
    """Everything a new attempt is made of, apart from the definition it freezes."""

    project_id: UUID
    case_id: UUID
    tc_id: UUID
    attempt_no: int
    requester: UUID
    sut_targets: dict[str, str]
    sut_version: str
    agent: Agent
    tc_profile: dict[str, object]
    review_profile: dict[str, object] | None


async def lock_case(db: AsyncSession, project_id: UUID, round_id: UUID, tc_id: UUID) -> UUID | None:
    return await runs_crud.lock_case(db, project_id, round_id, tc_id)


async def lock_latest(db: AsyncSession, case_id: UUID) -> Latest | None:
    row = await runs_crud.lock_latest_run(db, case_id)
    return Latest(row.attempt, row.status, row.id, row.requester_id) if row is not None else None


async def _freeze(db: AsyncSession, project_id: UUID, case_id: UUID, tc_id: UUID) -> run_model.Snapshot:
    definition = await test_cases.lock_definition(db, project_id, tc_id)
    steps: list[dict[str, object]] = [
        {'stepNo': step.step_no, 'title': step.title, 'bodyMarkdown': step.body_markdown} for step in definition.steps
    ]
    tools: list[dict[str, object]] = [asdict(tool) | {'id': str(tool.id)} for tool in definition.tools]
    content = {
        'tcRevision': definition.revision,
        'caseKey': definition.key,
        'title': definition.name,
        'overview': definition.outline_markdown,
        'steps': steps,
        'tools': tools,
        'exclusiveRun': definition.exclusive_run,
    }
    row = run_model.Snapshot(
        id=uuid4(),
        case_id=case_id,
        tc_revision=definition.revision,
        case_key=definition.key,
        title=definition.name,
        overview=definition.outline_markdown,
        steps=steps,
        tools=tools,
        exclusive_run=definition.exclusive_run,
        digest=bytes.fromhex(job_spec.fingerprint(content)),
    )
    await runs_crud.insert_snapshot(db, row)
    return row


def _case(snapshot: run_model.Snapshot) -> job_spec.Case:
    return job_spec.Case(
        key=snapshot.case_key,
        title=snapshot.title,
        overview=snapshot.overview,
        steps=tuple(
            job_spec.Step(cast('int', step['stepNo']), str(step['title']), str(step['bodyMarkdown']))
            for step in snapshot.steps
        ),
        tools=tuple(
            job_spec.Tool(
                str(tool['name']),
                str(tool['purpose']),
                bool(tool['requires_browser_session']),
                str(tool['body_markdown']),
            )
            for tool in snapshot.tools
        ),
    )


async def queue(db: AsyncSession, new: NewRun, *, now: datetime) -> UUID:
    """Add one waiting attempt and its work; the first attempt of a case freezes the definition.

    The caller holds the requester's account lock and the round, case and latest run locks.
    """
    snapshot = await runs_crud.find_snapshot(db, new.case_id)
    if snapshot is None:
        snapshot = await _freeze(db, new.project_id, new.case_id, new.tc_id)
    run = run_model.Run(
        id=uuid4(),
        case_id=new.case_id,
        snapshot_id=snapshot.id,
        attempt=new.attempt_no,
        run_tag=''.join(secrets.choice(_TAG_ALPHABET) for _ in range(8)),
        requester_id=new.requester,
        status='waiting',
        version=1,
    )
    case = _case(snapshot)
    criteria = job_spec.Criteria(*await guides.evidence_rule(db))
    spec = job_spec.exec_spec(
        requester_ref=str(new.requester),
        case=case,
        sut_targets=new.sut_targets,
        sut_version=new.sut_version,
        agent=new.agent,
        criteria=criteria,
    )
    await runs_crud.insert_run(
        db,
        run,
        [
            run_model.RunStep(run_id=run.id, step_id=str(step.step_no), criteria_version=criteria.revision)
            for step in case.steps
        ],
        [
            run_model.RunProfile(run_id=run.id, role=role, owner_id=new.requester, snapshot=profile)
            for role, profile in (('tc', new.tc_profile), ('review', new.review_profile))
        ],
        run_model.Job(
            id=uuid4(),
            run_id=run.id,
            owner_id=new.requester,
            role='tc',
            spec=spec,
            spec_fingerprint=job_spec.fingerprint(spec),
            # The requester's account lock serializes everyone who numbers this queue.
            queue_no=await runs_crud.next_queue_no(db, new.requester),
            queued_at=now,
            state='queued',
        ),
    )
    return run.id


def _attempt(row: Any) -> Attempt:
    return Attempt(
        run_id=row.run_id,
        attempt_no=row.attempt,
        status=cast('Status', row.status),
        version=row.version,
        requester_id=row.requester_id,
        step_count=row.step_count,
        step_done=row.step_done,
        verdict=cast('Verdict | None', row.verdict),
        verdict_reason=row.reason,
        requested_at=row.queued_at,
        started_at=row.started_at,
        end_cause=row.cause,
        offered=row.state == 'assigned',
        wait_reason=row.wait_reason,
        offer_wait_reason=row.offer_wait_reason,
        tc_provider=row.tc_provider,
        launch_granted=row.launch_id is not None,
        stop_requested=row.stop_run_id is not None,
        stop_received=row.stop_received_at is not None,
        exit_state=row.launch_exit_state,
        pending_files=row.pending_files or 0,
        cleaned_device_name=row.cleaned_device_name,
    )


async def round_attempts(db: AsyncSession, round_id: UUID) -> dict[UUID, list[Attempt]]:
    """Each TC's attempts in the round, in attempt order."""
    found: dict[UUID, list[Attempt]] = {}
    for row in await runs_crud.round_runs(db, round_id, results.STEPS_DONE):
        found.setdefault(row.tc_id, []).append(_attempt(row))
    return found


async def latest_run_groups(
    db: AsyncSession, round_ids: Collection[UUID]
) -> dict[UUID, list[summary_rules.LatestRuns]]:
    """Each round's cases grouped by their newest attempt; a round without a case is left out."""
    found: dict[UUID, list[summary_rules.LatestRuns]] = {}
    for row in await runs_crud.latest_run_groups(db, round_ids):
        found.setdefault(row.round_id, []).append(
            summary_rules.LatestRuns(
                status=row.status,
                verdict=row.verdict,
                requester_id=row.requester_id,
                granted=row.granted,
                stop_requested=row.stop_requested,
                termination=row.termination,
                cases=row.cases,
            )
        )
    return found


@dataclass(frozen=True, slots=True)
class Target:
    """What names one attempt to a person: its round, its case as the round froze it, and how it ended."""

    round_id: UUID
    round_no: int
    tc_key: str
    tc_name: str
    attempt_no: int
    end_cause: str | None


@dataclass(frozen=True, slots=True)
class Waiting:
    """A person's runs of one project that wait for a PC."""

    # The one first in the queue.
    run_id: UUID
    count: int


async def targets(db: AsyncSession, run_ids: Collection[UUID]) -> dict[UUID, Target]:
    if not run_ids:
        return {}
    return {
        row.run_id: Target(row.round_id, row.round_no, row.case_key, row.title, row.attempt, row.cause)
        for row in await runs_crud.targets(db, run_ids)
    }


async def waiting_by_project(db: AsyncSession, owner_id: UUID) -> dict[UUID, Waiting]:
    return {row.project_id: Waiting(row.run_id, row.count) for row in await runs_crud.waiting_by_project(db, owner_id)}


async def attempts_by_id(db: AsyncSession, run_ids: Collection[UUID]) -> dict[UUID, Attempt]:
    """The same view of runs picked from any rounds the caller may read."""
    if not run_ids:
        return {}
    return {row.run_id: _attempt(row) for row in await runs_crud.runs_by_id(db, run_ids, results.STEPS_DONE)}


async def observations(db: AsyncSession, job_ids: Collection[UUID]) -> dict[UUID, tuple[Observation, ...]]:
    """What each job's launch was observed to run with; a job without an observation is left out."""
    if not job_ids:
        return {}
    return {
        seen.job_id: (
            Observation(
                launch_id=seen.launch_id,
                provider=seen.provider,
                cli_version=seen.cli_version,
                applied_revision=seen.applied_revision,
                observed_model=seen.observed_model,
                source=seen.source,
            ),
        )
        for seen in await runs_crud.observations(db, job_ids)
    }


async def read_record(db: AsyncSession, run_id: UUID) -> Record:
    """The record of a run the caller found in a round it may read."""
    row = await runs_crud.run_record(db, run_id)
    offer = await runs_crud.shown_offer(db, row.job_id)
    spec = cast('dict[str, object]', row.spec)
    paths = job_spec.declared_paths(spec)
    evidence_by_step: dict[str, list[EvidenceItem]] = {}
    for artifact_id, stored in sorted((await artifacts_crud.evidence_for_run(db, run_id)).items()):
        path = paths[artifact_id]
        form = cast('evidence.FileForm', path.rsplit('.', 1)[-1])
        evidence_by_step.setdefault(stored.step_id, []).append(
            EvidenceItem(
                evidence_id=stored.id,
                name=path.rsplit('/', 1)[-1],
                media_type=evidence.MEDIA_TYPES[form],
                registered_at=stored.registered_at,
                bytes=stored.bytes,
                sha256=stored.sha256.hex(),
            )
        )
    return Record(
        run_id=run_id,
        run_status=cast('Status', row.run_status),
        tc_revision=row.tc_revision,
        step_titles=tuple((cast('int', step['stepNo']), str(step['title'])) for step in row.steps),
        profiles=await runs_crud.run_profiles(db, run_id),
        offer=None
        if offer is None
        else Offer(
            device_id=offer.device_id,
            generation=offer.generation,
            assignment_no=offer.no,
            device_name=offer.device_name,
            os=offer.os,
            arch=offer.arch,
            profile_id=offer.profile_id,
            revision=offer.revision,
            provider=offer.provider,
            requested_model=offer.requested_model,
            reasoning_effort=offer.reasoning_effort,
        ),
        launch_id=row.launch_id,
        stop_requested=row.stop_run_id is not None,
        stop_received=row.stop_received_at is not None,
        stored_result=offer.result if offer is not None else None,
        exit_state=row.launch_exit_state,
        result_at=offer.result_at if offer is not None else None,
        assigned_provider=str(spec['provider']),
        requested_model=str(spec['requested_model']),
        ended_at=row.ended_at,
        ended_by=row.actor_id,
        end_reason=row.reason,
        step_results={
            step.step_id: StepResult(
                outcome=step.result['outcome'],
                observation=step.result.get('observation'),
                reason=step.result.get('reason'),
                evidence_kinds=tuple(step.result['evidenceKinds']),
                criteria_version=step.criteria_version,
                quarantined_count=step.quarantined,
                missing_count=step.missing,
            )
            for step in await runs_crud.step_results(db, run_id, row.job_id)
            if step.result is not None
        },
        step_evidence={step_id: tuple(items) for step_id, items in evidence_by_step.items()},
        observations=(await observations(db, [row.job_id])).get(row.job_id, ()),
        pending_evidence=await runs_crud.count_files(db, row.job_id, results.FILES_PENDING),
        cleanup=Cleanup(
            recorded_by=row.actor_id,
            recorded_at=row.closed_at,
            reason=row.reason,
            preserved_count=row.preserved_count,
            exit_confirmed_at=row.exit_confirmed_at,
        )
        if row.cause == 'cleanup'
        else None,
    )


@dataclass(frozen=True, slots=True)
class StopDisplay:
    """What a stop view shows at read time."""

    run_id: UUID
    phase: stop_rules.StopPhase
    exit_unconfirmed: bool
    pending_evidence: int | None


def stop_display(
    *,
    run_id: UUID,
    run_status: str,
    granted: bool,
    stop_requested: bool,
    received: bool,
    connection: str,
    termination: str | None,
    pending_count: int,
) -> StopDisplay | None:
    """The stop view of one attempt, or nothing when no stop was requested."""
    if not stop_requested:
        return None
    ended = run_status in ('recorded', 'aborted')
    return StopDisplay(
        run_id=run_id,
        phase=stop_rules.phase(
            run_ended=ended,
            received=received,
            connection=connection,
            termination=termination,
            later_confirmed=False,
        ),
        exit_unconfirmed=stop_rules.exit_unconfirmed(
            run_status=run_status,
            granted=granted,
            connection=connection,
            termination=termination,
            later_confirmed=False,
        ),
        pending_evidence=stop_rules.pending_evidence(
            run_ended=ended,
            stop_requested=True,
            has_result=termination is not None,
            count=pending_count,
        ),
    )


def stop_view_for_attempt(attempt: Attempt, connection: str) -> StopDisplay | None:
    return stop_display(
        run_id=attempt.run_id,
        run_status=attempt.status,
        granted=attempt.launch_granted,
        stop_requested=attempt.stop_requested,
        received=attempt.stop_received,
        connection=connection,
        termination=attempt.exit_state,
        pending_count=attempt.pending_files,
    )


def exit_unconfirmed_for_attempt(attempt: Attempt, connection: str) -> bool:
    return stop_rules.exit_unconfirmed(
        run_status=attempt.status,
        granted=attempt.launch_granted,
        connection=connection,
        termination=attempt.exit_state,
        later_confirmed=False,
    )


def exit_unconfirmed_for_record(record: Record, connection: str) -> bool:
    return stop_rules.exit_unconfirmed(
        run_status=record.run_status,
        granted=record.launch_id is not None,
        connection=connection,
        termination=record.exit_state,
        later_confirmed=False,
    )


def cleanup_denial_for_record(record: Record, connection: str, *, can_write: bool) -> action_rules.CleanupDenial | None:
    """Why the reader cannot clean the run up now, or nothing when it can be."""
    return action_rules.cleanup_denial(
        status=record.run_status, connection=connection, termination=record.exit_state, can_write=can_write
    )


def pending_evidence_for_record(record: Record) -> int | None:
    return stop_rules.pending_evidence(
        run_ended=record.run_status in ('recorded', 'aborted'),
        stop_requested=record.stop_requested,
        has_result=results.reported_termination(record.stored_result) is not None,
        count=record.pending_evidence,
    )


def evidence_recovery_for_record(
    record: Record, connection: str, *, session_started_at: datetime | None
) -> stop_rules.RecoveryState:
    """Whether files of a running attempt are being recovered in a new session of its PC."""
    after_result = (
        record.result_at is not None and session_started_at is not None and session_started_at > record.result_at
    )
    return stop_rules.evidence_recovery(
        run_status=record.run_status,
        granted=record.launch_id is not None,
        connection=connection,
        unsettled_files=record.pending_evidence,
        session_started_after_result=after_result,
    )


def stopping_cause_for_record(record: Record) -> str | None:
    """RunDetail.abortCause while a stopped run's files are still coming."""
    if record.run_status != 'running' or not record.stop_requested or record.stored_result is None:
        return None
    result = record.stored_result
    state = result.get('state')
    reason = result.get('reason')
    producer = result.get('producer')
    return stop_rules.stopping_cause(
        state if isinstance(state, str) else None,
        reason if isinstance(reason, str) else None,
        producer=producer if isinstance(producer, str) else '',
        assigned_provider=record.assigned_provider,
        observed_model=results.normalize_observed_model(result.get('observed_model')),
        requested_model=record.requested_model,
        exit_confirmed=record.exit_state == 'confirmed',
        valid_output=results.stored_answer(result)[0] is not None,
    )
