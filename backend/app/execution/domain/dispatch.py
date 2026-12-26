from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

type Role = Literal['tc', 'review']


@dataclass(frozen=True, slots=True)
class Queued:
    job_id: UUID
    role: Role
    queue_no: int
    exclusive: bool
    readiness: str | None

    @property
    def blocked(self) -> str | None:
        # The PC manages its own slots, so a full PC can still accept an assignment.
        return None if self.readiness == 'slot' else self.readiness


@dataclass(frozen=True, slots=True)
class Held:
    count: int
    exclusive: bool


@dataclass(frozen=True, slots=True)
class Plan:
    chosen: UUID | None
    reasons: dict[UUID, str | None]


def _held_back(job: Queued, held: Held, person_limit: int) -> str | None:
    if held.exclusive or (job.exclusive and held.count):
        return 'exclusive'
    return 'person_limit' if held.count >= person_limit else None


def _next_tc(queue: Sequence[Queued], held: Held, person_limit: int) -> Queued | None:
    for job in queue:
        if job.blocked is not None:
            continue
        if _held_back(job, held, person_limit) is None:
            return job
        if job.exclusive:
            return None
    return None


def readiness_after_cleanup(readiness: str | None) -> str:
    return 'cleanup' if readiness in (None, 'slot') else readiness


def plan(queue: Sequence[Queued], held: Held, *, person_limit: int, last_role: Role | None, claim: bool) -> Plan:
    ordered = sorted(queue, key=lambda job: job.queue_no)
    tcs = [job for job in ordered if job.role == 'tc']
    reviews = [job for job in ordered if job.role == 'review']
    chosen = None
    if claim:
        tc = _next_tc(tcs, held, person_limit)
        review = next((job for job in reviews if job.blocked is None), None)
        chosen = (tc if last_role == 'review' else review) if tc is not None and review is not None else tc or review

    after = held
    if chosen is not None and chosen.role == 'tc':
        after = Held(held.count + 1, held.exclusive or chosen.exclusive)
    reasons = {job.job_id: job.readiness for job in reviews if job is not chosen}
    behind_exclusive = False
    for job in tcs:
        if job is not chosen:
            turn = 'exclusive' if behind_exclusive else _held_back(job, after, person_limit)
            reasons[job.job_id] = job.blocked or turn or job.readiness
        behind_exclusive = behind_exclusive or (job.exclusive and job.blocked is None)
    return Plan(chosen.job_id if chosen is not None else None, reasons)


_PC_WAIT_REASONS = {'pc_full': 'slot', 'provider_full': 'slot'}


def shown_wait_reason(
    *, assigned: bool, job_reason: str | None, offer_reason: str | None, connected: bool
) -> str | None:
    if not connected:
        return 'connection'
    if not assigned:
        return job_reason
    return _PC_WAIT_REASONS.get(offer_reason) if offer_reason is not None else None
