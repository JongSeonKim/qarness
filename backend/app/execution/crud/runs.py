from typing import TYPE_CHECKING

from sqlalchemy import and_, case, exists, func, literal, or_, select, true, tuple_, update
from sqlalchemy.dialects.postgresql import aggregate_order_by, distinct_on
from sqlalchemy.orm import aliased

from backend.app.execution.crud import queue_changes
from backend.app.execution.domain.results import FILES_PENDING
from backend.app.execution.domain.runs import OPEN_STATUSES
from backend.app.execution.model.dispatch import Assignment, Launch
from backend.app.execution.model.results import Artifact, ModelObservation
from backend.app.execution.model.rounds import Round, RoundCase
from backend.app.execution.model.runs import Closure, Job, Run, RunProfile, RunStep, Snapshot, Stop

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from datetime import datetime
    from typing import Any
    from uuid import UUID

    from sqlalchemy import ColumnElement, Row, ScalarSelect, Select

    from backend.database import AsyncSession

# The one job that runs the TC itself.
_TC_JOB = and_(Job.run_id == Run.id, Job.role == 'tc')
_TC_PROFILE = and_(RunProfile.run_id == Run.id, RunProfile.role == 'tc')
_OPEN_OFFER = and_(Assignment.job_id == Job.id, Assignment.closed_at.is_(None))


async def lock_case(db: AsyncSession, project_id: UUID, round_id: UUID, tc_id: UUID) -> UUID | None:
    return await db.scalar(
        select(RoundCase.id)
        .where(RoundCase.project_id == project_id, RoundCase.round_id == round_id, RoundCase.tc_id == tc_id)
        .with_for_update(key_share=True)
    )


async def lock_latest_run(db: AsyncSession, case_id: UUID) -> Run | None:
    return await db.scalar(
        select(Run).where(Run.case_id == case_id).order_by(Run.attempt.desc()).limit(1).with_for_update(key_share=True)
    )


async def find_snapshot(db: AsyncSession, case_id: UUID) -> Snapshot | None:
    return await db.scalar(select(Snapshot).where(Snapshot.case_id == case_id))


async def insert_snapshot(db: AsyncSession, row: Snapshot) -> None:
    db.add(row)
    await db.flush()


async def next_queue_no(db: AsyncSession, owner_id: UUID) -> int:
    return (await db.scalar(select(func.max(Job.queue_no)).where(Job.owner_id == owner_id)) or 0) + 1


async def insert_run(db: AsyncSession, run: Run, steps: list[RunStep], profiles: list[RunProfile], job: Job) -> None:
    db.add(run)
    await db.flush()
    db.add_all(steps)
    db.add_all(profiles)
    db.add(job)
    await db.flush()
    queue_changes.note(db, job.owner_id)


def _cleaned_device() -> ScalarSelect:
    """The PC name of the latest earlier attempt of the same case that a person cleaned up."""
    earlier, ended, worked = aliased(Run), aliased(Closure), aliased(Job)
    granted, given = aliased(Launch), aliased(Assignment)
    return (
        select(given.device_name)
        .select_from(earlier)
        .join(ended, ended.run_id == earlier.id)
        .join(worked, and_(worked.run_id == earlier.id, worked.role == 'tc'))
        .join(granted, granted.job_id == worked.id)
        .join(given, and_(given.job_id == granted.job_id, given.no == granted.assignment_no))
        .where(earlier.case_id == Run.case_id, earlier.attempt < Run.attempt, ended.cause == 'cleanup')
        .order_by(earlier.attempt.desc())
        .limit(1)
        .correlate(Run)
        .scalar_subquery()
    )


def _attempts(done: Collection[str]) -> Select:
    """Attempts with their work, verdict or why they ended without one; ``done`` names the counted step outcomes."""
    step_done = (
        select(func.count())
        .select_from(RunStep)
        .where(RunStep.run_id == Run.id, RunStep.result['outcome'].astext.in_(done))
        .scalar_subquery()
    )
    pending_files = (
        select(func.count())
        .select_from(Artifact)
        .where(Artifact.job_id == Job.id, Artifact.assignment_no == Assignment.no, Artifact.state.in_(FILES_PENDING))
        .scalar_subquery()
    )
    return (
        select(
            RoundCase.tc_id,
            Run.id.label('run_id'),
            Run.attempt,
            Run.status,
            Run.version,
            Run.requester_id,
            func.jsonb_array_length(Snapshot.steps).label('step_count'),
            step_done.label('step_done'),
            Run.verdict,
            Run.reason,
            Job.queued_at,
            Launch.started_at,
            Launch.id.label('launch_id'),
            Launch.exit_state.label('launch_exit_state'),
            Closure.cause,
            Job.state,
            Job.wait_reason,
            # What the PC reports of the offer it holds now.
            Assignment.wait_reason.label('offer_wait_reason'),
            Stop.run_id.label('stop_run_id'),
            Stop.received_at.label('stop_received_at'),
            pending_files.label('pending_files'),
            # Looked up only for an attempt that waits on a cleanup, which alone says it.
            case((Job.wait_reason == 'cleanup', _cleaned_device())).label('cleaned_device_name'),
            # As frozen for the attempt at acceptance.
            RunProfile.snapshot['provider'].astext.label('tc_provider'),
        )
        .join(Run, Run.case_id == RoundCase.id)
        .join(Snapshot, Snapshot.id == Run.snapshot_id)
        .join(Job, _TC_JOB)
        .join(RunProfile, _TC_PROFILE)
        .outerjoin(Closure, Closure.run_id == Run.id)
        .outerjoin(Stop, Stop.run_id == Run.id)
        .outerjoin(Launch, Launch.job_id == Job.id)
        .outerjoin(Assignment, _OPEN_OFFER)
    )


async def round_runs(db: AsyncSession, round_id: UUID, done: Collection[str]) -> Sequence[Row]:
    """Every attempt of the round in attempt order."""
    query = _attempts(done).where(RoundCase.round_id == round_id).order_by(Run.attempt)
    return (await db.execute(query)).all()


async def latest_run_groups(db: AsyncSession, round_ids: Collection[UUID]) -> Sequence[Row]:
    """The cases of the rounds, counted here by what their newest attempts read as; a case never run has no status."""
    newest = (
        select(Run.id, Run.status, Run.verdict, Run.requester_id)
        .where(Run.case_id == RoundCase.id)
        .order_by(Run.attempt.desc())
        .limit(1)
        .lateral()
    )
    cases = (
        select(
            RoundCase.round_id,
            newest.c.status,
            newest.c.verdict,
            case((newest.c.status == 'running', newest.c.requester_id)).label('requester_id'),
            Launch.id.is_not(None).label('granted'),
            Stop.run_id.is_not(None).label('stop_requested'),
            Launch.exit_state.label('termination'),
        )
        .select_from(RoundCase)
        .outerjoin(newest, true())
        .outerjoin(Job, and_(Job.run_id == newest.c.id, Job.role == 'tc'))
        .outerjoin(Launch, Launch.job_id == Job.id)
        .outerjoin(Stop, Stop.run_id == newest.c.id)
        .where(RoundCase.round_id.in_(round_ids))
        .subquery()
    )
    query = select(*cases.c, func.count().label('cases')).group_by(*cases.c)
    return (await db.execute(query)).all()


async def targets(db: AsyncSession, run_ids: Collection[UUID]) -> Sequence[Row]:
    """The round, case and end of each run; a run that has not ended has no cause."""
    query = (
        select(
            Run.id.label('run_id'),
            Run.attempt,
            Round.id.label('round_id'),
            Round.no.label('round_no'),
            Snapshot.case_key,
            Snapshot.title,
            Closure.cause,
        )
        .join(RoundCase, RoundCase.id == Run.case_id)
        .join(Round, Round.id == RoundCase.round_id)
        .join(Snapshot, Snapshot.id == Run.snapshot_id)
        .outerjoin(Closure, Closure.run_id == Run.id)
        .where(Run.id.in_(run_ids))
    )
    return (await db.execute(query)).all()


async def waiting_by_project(db: AsyncSession, owner_id: UUID) -> Sequence[Row]:
    """For each project, the owner's waiting run first in the queue and how many wait, in one row."""
    query = (
        select(
            RoundCase.project_id,
            func.array_agg(aggregate_order_by(Run.id, Job.queue_no))[1].label('run_id'),
            func.count().label('count'),
        )
        .join(Run, Run.case_id == RoundCase.id)
        .join(Job, _TC_JOB)
        .where(Job.owner_id == owner_id, Run.status == 'waiting')
        .group_by(RoundCase.project_id)
    )
    return (await db.execute(query)).all()


async def runs_by_id(db: AsyncSession, run_ids: Collection[UUID], done: Collection[str]) -> Sequence[Row]:
    return (await db.execute(_attempts(done).where(Run.id.in_(run_ids)))).all()


async def latest_runs(db: AsyncSession, project_id: UUID) -> Sequence[Row]:
    """The last accepted run of each TC that was ever run in the project, the larger run ID first on a tie."""
    query = (
        select(RoundCase.tc_id, Run.id.label('run_id'), Job.queued_at)
        .join(Run, Run.case_id == RoundCase.id)
        .join(Job, _TC_JOB)
        .where(RoundCase.project_id == project_id)
        .ext(distinct_on(RoundCase.tc_id))
        .order_by(RoundCase.tc_id, Job.queued_at.desc(), Run.id.desc())
    )
    return (await db.execute(query)).all()


async def case_history(
    db: AsyncSession,
    project_id: UUID,
    tc_id: UUID,
    *,
    after: tuple[datetime, UUID] | None,
    limit: int,
) -> Sequence[Row]:
    """One page of every round's runs of the TC, the last accepted first, with what each run had frozen.

    ``after`` is the position of the last row already read.
    """
    chosen = (
        select(Run.id.label('run_id'), Job.id.label('job_id'), Job.queued_at)
        .select_from(RoundCase)
        .join(Run, Run.case_id == RoundCase.id)
        .join(Job, _TC_JOB)
        .where(RoundCase.project_id == project_id, RoundCase.tc_id == tc_id)
    )
    if after is not None:
        last = (literal(after[0], Job.queued_at.type), literal(after[1], Run.id.type))
        chosen = chosen.where(tuple_(Job.queued_at, Run.id) < tuple_(*last))
    # Only the rows of the page are joined to what they show.
    page = chosen.order_by(Job.queued_at.desc(), Run.id.desc()).limit(limit).cte('page')
    query = (
        select(
            page.c.run_id,
            page.c.job_id,
            page.c.queued_at,
            Run.ended_at,
            Round.id.label('round_id'),
            Round.no.label('round_no'),
            Round.name.label('round_name'),
            Snapshot.tc_revision,
            Snapshot.tools,
            RunProfile.snapshot['requestedModel'].astext.label('requested_model'),
        )
        .select_from(page)
        .join(Run, Run.id == page.c.run_id)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .join(Round, Round.id == RoundCase.round_id)
        .join(Snapshot, Snapshot.id == Run.snapshot_id)
        .join(RunProfile, _TC_PROFILE)
        .order_by(page.c.queued_at.desc(), page.c.run_id.desc())
    )
    return (await db.execute(query)).all()


async def run_record(db: AsyncSession, run_id: UUID) -> Row:
    return (
        await db.execute(
            select(
                Snapshot.tc_revision,
                Snapshot.steps,
                Run.status.label('run_status'),
                Run.ended_at,
                Closure.actor_id,
                Closure.reason,
                Closure.cause,
                Closure.at.label('closed_at'),
                Closure.preserved_count,
                Launch.exit_confirmed_at,
                Job.id.label('job_id'),
                Job.spec,
                Launch.id.label('launch_id'),
                Launch.exit_state.label('launch_exit_state'),
                Stop.run_id.label('stop_run_id'),
                Stop.received_at.label('stop_received_at'),
            )
            .select_from(Run)
            .join(Snapshot, Snapshot.id == Run.snapshot_id)
            .join(Job, _TC_JOB)
            .outerjoin(Closure, Closure.run_id == Run.id)
            .outerjoin(Launch, Launch.job_id == Job.id)
            .outerjoin(Stop, Stop.run_id == Run.id)
            .where(Run.id == run_id)
        )
    ).one()


async def run_profiles(db: AsyncSession, run_id: UUID) -> dict[str, dict[str, object] | None]:
    rows = await db.execute(select(RunProfile.role, RunProfile.snapshot).where(RunProfile.run_id == run_id))
    return dict(rows.all())


async def shown_offer(db: AsyncSession, job_id: UUID) -> Assignment | None:
    """The offer that still names the job's PC.

    An offer closed before the PC asked to start it or reported its end was taken back, and names no PC any more.
    """
    return await db.scalar(
        select(Assignment)
        .where(
            Assignment.job_id == job_id,
            or_(
                Assignment.closed_at.is_(None),
                Assignment.start_decision.is_not(None),
                Assignment.result_hash.is_not(None),
            ),
        )
        .order_by(Assignment.no.desc())
        .limit(1)
    )


async def count_runs(db: AsyncSession, requester_id: UUID, status: str) -> int:
    query = select(func.count()).select_from(Run).where(Run.requester_id == requester_id, Run.status == status)
    return await db.scalar(query) or 0


def _open_work(owner_id: UUID, projects: Sequence[UUID], *columns: ColumnElement[Any]) -> Select:
    """The owner's open TC runs in ``projects``, one row for each job."""
    return (
        select(*columns)
        .select_from(Job)
        .join(Run, _TC_JOB)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .where(Job.owner_id == owner_id, Run.status.in_(OPEN_STATUSES), RoundCase.project_id.in_(projects))
    )


async def open_work_totals(db: AsyncSession, owner_id: UUID, projects: Sequence[UUID]) -> Row[int, int, int]:
    """How many of the open runs are running, waiting and, of the waiting, reported as held by the PC."""
    waiting = Run.status == 'waiting'
    query = _open_work(
        owner_id,
        projects,
        func.count().filter(Run.status == 'running').label('running'),
        func.count().filter(waiting).label('waiting'),
        func.count().filter(waiting, Job.state == 'assigned', Assignment.daemon_state.is_not(None)).label('reserved'),
    ).outerjoin(Assignment, _OPEN_OFFER)
    return (await db.execute(query)).one()


async def open_work(
    db: AsyncSession,
    owner_id: UUID,
    projects: Sequence[UUID],
    *,
    after: tuple[bool, datetime, UUID] | None,
    limit: int,
) -> Sequence[Row]:
    """One page of the open runs with what says where each stands, in one query.

    Running ones come first, then each group from the oldest: a waiting one since it was queued and a running one since
    it was allowed to start. ``after`` is that position of the last row already read.
    """
    waiting = Run.status == 'waiting'
    since = case((waiting, Job.queued_at), else_=Launch.approved_at)
    chosen = _open_work(
        owner_id, projects, Job.id.label('job_id'), waiting.label('waiting'), since.label('since')
    ).outerjoin(Launch, Launch.job_id == Job.id)
    if after is not None:
        last = (literal(after[0]), literal(after[1], Job.queued_at.type), literal(after[2], Job.id.type))
        chosen = chosen.where(tuple_(waiting, since, Job.id) > tuple_(*last))
    # Only the rows of the page are joined to what they show.
    page = chosen.order_by(waiting, since, Job.id).limit(limit).cte('page')
    query = (
        select(
            page.c.job_id,
            page.c.since,
            Job.state,
            Job.wait_reason,
            Run.id.label('run_id'),
            Run.attempt,
            Run.status,
            Round.id.label('round_id'),
            Round.no.label('round_no'),
            Round.name.label('round_name'),
            Round.project_id,
            RoundCase.tc_id,
            # As frozen for the attempt at acceptance.
            RunProfile.snapshot['provider'].astext.label('provider'),
            # What the PC reported of the offer it holds now.
            Assignment.daemon_state,
            Assignment.wait_reason.label('offer_wait_reason'),
            Launch.approved_at,
            Launch.started_at,
            Launch.exit_state,
            Stop.run_id.label('stop_run_id'),
        )
        .select_from(page)
        .join(Job, Job.id == page.c.job_id)
        .join(Run, _TC_JOB)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .join(Round, Round.id == RoundCase.round_id)
        .join(RunProfile, _TC_PROFILE)
        .outerjoin(Assignment, _OPEN_OFFER)
        .outerjoin(Launch, Launch.job_id == Job.id)
        .outerjoin(Stop, Stop.run_id == Run.id)
        .order_by(page.c.waiting, page.c.since, page.c.job_id)
    )
    return (await db.execute(query)).all()


async def open_work_owners(db: AsyncSession, project_id: UUID, tc_id: UUID | None) -> Sequence[UUID]:
    query = (
        select(Job.owner_id)
        .join(Run, _TC_JOB)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .where(RoundCase.project_id == project_id, Run.status.in_(OPEN_STATUSES))
        .distinct()
    )
    if tc_id is not None:
        query = query.where(RoundCase.tc_id == tc_id)
    return (await db.scalars(query)).all()


async def raise_open_versions(db: AsyncSession, owner_id: UUID, *, unsettled_only: bool) -> Sequence[Row]:
    """Raise the version of the owner's open runs with one statement, taking their rows in ID order.

    ``unsettled_only`` keeps to the running ones with files the server still waits for. Returns each run's ID, project
    and new version.
    """
    chosen = (
        select(Run.id, Round.project_id)
        .join(Job, _TC_JOB)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .join(Round, Round.id == RoundCase.round_id)
        .where(Job.owner_id == owner_id, Run.status.in_(('running',) if unsettled_only else OPEN_STATUSES))
        .order_by(Run.id)
        .with_for_update(of=Run, key_share=True)
    )
    if unsettled_only:
        chosen = chosen.where(exists().where(Artifact.job_id == Job.id, Artifact.state.in_(FILES_PENDING)))
    held = chosen.subquery()
    query = (
        update(Run)
        .where(Run.id == held.c.id)
        .values(version=Run.version + 1)
        .returning(Run.id, held.c.project_id, Run.version)
    )
    return (await db.execute(query)).all()


async def unfinished_uses(db: AsyncSession, owner_id: UUID, provider: str, roles: tuple[str, ...]) -> bool:
    """Whether a run that has not ended froze a profile of this provider for one of these roles."""
    found = await db.scalar(
        select(Run.id)
        .join(RunProfile, RunProfile.run_id == Run.id)
        .where(
            Run.status.in_(OPEN_STATUSES),
            RunProfile.owner_id == owner_id,
            RunProfile.role.in_(roles),
            RunProfile.snapshot['provider'].astext == provider,
        )
        .limit(1)
    )
    return found is not None


async def step_results(db: AsyncSession, run_id: UUID, job_id: UUID) -> Sequence[Row]:
    """What is kept of each step of the run, with the counts of its quarantined and missing files."""

    def files(state: str) -> ScalarSelect:
        return (
            select(func.count())
            .select_from(Artifact)
            .where(Artifact.job_id == job_id, Artifact.step_id == RunStep.step_id, Artifact.state == state)
            .scalar_subquery()
        )

    query = select(
        RunStep.step_id,
        RunStep.result,
        RunStep.criteria_version,
        files('quarantined').label('quarantined'),
        files('missing').label('missing'),
    ).where(RunStep.run_id == run_id)
    return (await db.execute(query)).all()


async def count_files(db: AsyncSession, job_id: UUID, states: Collection[str]) -> int:
    """How many of the files the job's reports listed stand in one of these states."""
    query = select(func.count()).select_from(Artifact).where(Artifact.job_id == job_id, Artifact.state.in_(states))
    return await db.scalar(query) or 0


async def observations(db: AsyncSession, job_ids: Collection[UUID]) -> Sequence[Row]:
    """The model observed at each launch of the jobs, with the provider asked of it."""
    query = (
        select(
            Launch.job_id,
            ModelObservation.launch_id,
            Assignment.provider,
            ModelObservation.cli_version,
            ModelObservation.applied_revision,
            ModelObservation.observed_model,
            ModelObservation.source,
        )
        .join(Launch, Launch.id == ModelObservation.launch_id)
        .join(Assignment, and_(Assignment.job_id == Launch.job_id, Assignment.no == Launch.assignment_no))
        .where(Launch.job_id.in_(job_ids))
    )
    return (await db.execute(query)).all()
