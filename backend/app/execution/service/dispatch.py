"""Give the requester's PC one piece of waiting work and hold a slot for it.

The caller holds the requester's account, daemon owner and registration locks, which serialize everything done for one
person. Work is found without further locks; the rounds of what is about to change are then locked shared and
everything is read again, so that a round cannot be finalized in between. The stream head is last and is the caller's.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
from uuid import UUID

from backend.app.execution.crud import dispatch as dispatch_crud
from backend.app.execution.crud import queue_changes as queue_changes_crud
from backend.app.execution.domain import dispatch as rules
from backend.app.execution.domain.dispatch import shown_wait_reason as shown_wait_reason
from backend.app.execution.model import dispatch as dispatch_model

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from datetime import datetime

    from backend.app.execution.domain.dispatch import Role as Role
    from backend.app.execution.domain.work import WorkChange
    from backend.database import AsyncSession


@dataclass(frozen=True, slots=True)
class Device:
    """The current registration work is offered to."""

    device_id: str
    generation: int
    name: str
    os: str
    arch: str


@dataclass(frozen=True, slots=True)
class Profile:
    """The requested profile the run froze at acceptance, under the web's names."""

    profile_id: UUID
    revision: int
    provider: str
    model: str
    effort: str | None


@dataclass(frozen=True, slots=True)
class Offer:
    job_id: UUID
    attempt_id: UUID
    assignment_no: int
    spec: dict[str, object]


@dataclass(frozen=True, slots=True)
class Unstarted:
    """An offer the PC does not hold, and the project whose work it carries."""

    project_id: UUID
    offer: Offer


@dataclass(frozen=True, slots=True)
class Ending:
    """Why a run ended without a verdict, for whoever is told of it."""

    requester_id: UUID
    cause: str
    stop_requested: bool = False
    round_finalized: bool = False


@dataclass(frozen=True, slots=True)
class RunChange:
    """A run whose screen reads differently."""

    project_id: UUID
    run_id: UUID
    version: int
    # The PC had reported holding the offer that was taken back.
    unreserved: bool = False
    # Set when this change ended the run without a verdict.
    ended: Ending | None = None
    # The run was waiting for a PC before this change and no longer is.
    left_waiting: bool = False


def work_of(changes: Sequence[RunChange]) -> set[WorkChange]:
    """What giving, taking back or explaining the wait of these runs changes of the owner's work."""
    if not changes:
        return set()
    return {'phase', 'reserved'} if any(item.unreserved for item in changes) else {'phase'}


@dataclass(frozen=True, slots=True)
class Turn:
    offer: Offer | None
    changes: list[RunChange]


@dataclass(frozen=True, slots=True)
class _Candidate:
    job_id: UUID
    role: Role
    queue_no: int
    wait_reason: str | None
    run_id: UUID
    round_id: UUID
    project_id: UUID
    exclusive: bool
    profile: Profile | None
    # A cleaned attempt of the TC may still be running.
    cleanup_held: bool


def _profile(snapshot: dict[str, object] | None) -> Profile | None:
    if snapshot is None:
        return None
    return Profile(
        profile_id=UUID(str(snapshot['profileId'])),
        revision=cast('int', snapshot['revision']),
        provider=str(snapshot['provider']),
        model=str(snapshot['requestedModel']),
        effort=cast('str | None', snapshot.get('reasoningEffort')),
    )


async def unstarted(db: AsyncSession, owner_id: UUID, generation: int, *, held: Collection[str]) -> Unstarted | None:
    """The oldest offer the PC does not say it holds, under the same assignment number."""
    for job_id, run_id, no, spec, project_id in await dispatch_crud.unstarted(db, owner_id, generation):
        if str(job_id) not in held:
            return Unstarted(project_id, Offer(job_id, run_id, no, spec))
    return None


async def _candidates(
    db: AsyncSession, owner_id: UUID, *, roles: Sequence[Role], projects: Sequence[UUID] | None
) -> list[_Candidate]:
    return [
        _Candidate(
            job_id=row.id,
            role=cast('Role', row.role),
            queue_no=row.queue_no,
            wait_reason=row.wait_reason,
            run_id=row.run_id,
            round_id=row.round_id,
            project_id=row.project_id,
            exclusive=row.role == 'tc' and row.exclusive_run,
            profile=_profile(row.profile),
            cleanup_held=row.role == 'tc' and row.cleanup_held,
        )
        for row in await dispatch_crud.queued(db, owner_id, roles=roles, projects=projects)
    ]


async def _plan(
    db: AsyncSession,
    owner_id: UUID,
    found: list[_Candidate],
    *,
    readiness: Callable[[Role, Profile | None], str | None],
    person_limit: int,
    claim: bool,
) -> rules.Plan:
    count, exclusive = await dispatch_crud.held_tc(db, owner_id)
    queue = []
    for job in found:
        ready = readiness(job.role, job.profile)
        if job.cleanup_held:
            ready = rules.readiness_after_cleanup(ready)
        queue.append(rules.Queued(job.job_id, job.role, job.queue_no, job.exclusive, ready))
    return rules.plan(
        queue,
        rules.Held(count, exclusive),
        person_limit=person_limit,
        last_role=cast('Role | None', await dispatch_crud.last_role(db, owner_id)),
        claim=claim,
    )


def _touched(found: list[_Candidate], plan: rules.Plan) -> list[_Candidate]:
    return [job for job in found if job.job_id == plan.chosen or job.wait_reason != plan.reasons.get(job.job_id)]


async def give(
    db: AsyncSession,
    owner_id: UUID,
    device: Device,
    *,
    roles: Sequence[Role],
    projects: Sequence[UUID] | None,
    readiness: Callable[[Role, Profile | None], str | None],
    person_limit: int,
    claim: bool,
    now: datetime,
) -> Turn:
    """Assign at most one job and record why the rest waits.

    ``readiness`` judges the PC against a frozen profile. ``claim`` is false when the PC asks for no new work.
    """
    found = await _candidates(db, owner_id, roles=roles, projects=projects)
    plan = await _plan(db, owner_id, found, readiness=readiness, person_limit=person_limit, claim=claim)
    locked = {job.round_id for job in _touched(found, plan)}
    if not locked:
        return Turn(None, [])
    await dispatch_crud.lock_rounds(db, sorted(locked))
    found = await _candidates(db, owner_id, roles=roles, projects=projects)
    plan = await _plan(db, owner_id, found, readiness=readiness, person_limit=person_limit, claim=claim)
    if plan.chosen is not None and not any(job.job_id == plan.chosen and job.round_id in locked for job in found):
        # The rest was judged as if the chosen work were taken; the next claim judges it again.
        return Turn(None, [])

    offer: Offer | None = None
    changes: list[RunChange] = []
    for job in sorted(_touched(found, plan), key=lambda job: job.run_id):
        if job.round_id not in locked:
            continue
        if job.job_id == plan.chosen:
            offer = await _assign(db, owner_id, device, job, now=now)
        else:
            await dispatch_crud.set_job(db, job.job_id, state='queued', wait_reason=plan.reasons[job.job_id])
        changes.append(RunChange(job.project_id, job.run_id, await dispatch_crud.bump_run(db, job.run_id)))
    return Turn(offer, changes)


async def _assign(db: AsyncSession, owner_id: UUID, device: Device, job: _Candidate, *, now: datetime) -> Offer:
    profile = job.profile
    assert profile is not None  # Work without a profile is judged as blocked and never chosen.
    no = await dispatch_crud.next_assignment_no(db, job.job_id)
    await dispatch_crud.insert_assignment(
        db,
        dispatch_model.Assignment(
            job_id=job.job_id,
            no=no,
            device_id=device.device_id,
            generation=device.generation,
            device_name=device.name,
            os=device.os,
            arch=device.arch,
            profile_id=profile.profile_id,
            revision=profile.revision,
            provider=profile.provider,
            requested_model=profile.model,
            reasoning_effort=profile.effort,
        ),
        dispatch_model.Occupancy(
            job_id=job.job_id, assignment_no=no, owner_id=owner_id, exclusive=job.exclusive, reserved_at=now
        ),
    )
    await dispatch_crud.set_job(db, job.job_id, state='assigned', wait_reason=None)
    await dispatch_crud.save_turn(db, owner_id, job.role)
    return Offer(job.job_id, job.run_id, no, await dispatch_crud.job_spec(db, job.job_id))


async def owners_to_wake(db: AsyncSession) -> list[UUID]:
    """The owners whose queue this transaction changed and who have a TC run waiting, to be told after it commits.

    That is work queued, a waiting run removed, a slot freed, or a retry opened. An owner is returned once, so call
    this when the transaction has made its changes.
    """
    changed = queue_changes_crud.take(db)
    if not changed:
        return []
    return list(await dispatch_crud.owners_with_queued(db, changed, roles=('tc',)))


async def unstarted_rounds(db: AsyncSession, owner_id: UUID) -> set[UUID]:
    """The rounds ``return_unstarted`` writes to when it returns everything the owner holds unstarted."""
    return {row.round_id for row in await dispatch_crud.open_offers(db, owner_id)}


async def return_unstarted(
    db: AsyncSession, owner_id: UUID, *, now: datetime, before: int | None = None, job_id: UUID | None = None
) -> list[RunChange]:
    """Close offers that were never allowed to start and queue their work again where it was.

    The next offer of the work takes a higher number. A run that has already ended only loses the offer and its slot.
    ``before`` and ``job_id`` narrow which offers are closed.
    """
    found = await dispatch_crud.open_offers(db, owner_id, before=before, job_id=job_id)
    if not found:
        return []
    await dispatch_crud.lock_rounds(db, sorted({row.round_id for row in found}))
    changes: list[RunChange] = []
    for row in await dispatch_crud.open_offers(db, owner_id, before=before, job_id=job_id):
        await dispatch_crud.close_assignment(db, row.id, row.no, now, closed_by='server')
        if row.role == 'tc' and row.status != 'waiting':
            continue
        await dispatch_crud.set_job(db, row.id, state='queued', wait_reason=None)
        version = await dispatch_crud.bump_run(db, row.run_id)
        changes.append(RunChange(row.project_id, row.run_id, version, unreserved=row.daemon_state is not None))
    return changes
