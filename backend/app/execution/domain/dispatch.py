"""Which waiting work a PC is given next, and why the rest keeps waiting."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

type Role = Literal['tc', 'review']


@dataclass(frozen=True, slots=True)
class Queued:
    """Work nobody holds yet, with what the PC's last report says about taking it.

    ``readiness`` is why the PC cannot do it now, in the contract's names. ``slot`` alone holds nothing back: the PC
    keeps its own slots and the server only says why the work may wait there.
    """

    job_id: UUID
    role: Role
    queue_no: int
    exclusive: bool
    readiness: str | None

    @property
    def blocked(self) -> str | None:
        return None if self.readiness == 'slot' else self.readiness


@dataclass(frozen=True, slots=True)
class Held:
    """The TC slots the person holds across all projects."""

    count: int
    exclusive: bool


@dataclass(frozen=True, slots=True)
class Plan:
    chosen: UUID | None
    # Why each piece of work that was not chosen waits; nothing when only its turn is left to come.
    reasons: dict[UUID, str | None]


def _held_back(job: Queued, held: Held, person_limit: int) -> str | None:
    if held.exclusive or (job.exclusive and held.count):
        return 'exclusive'
    return 'person_limit' if held.count >= person_limit else None


def _next_tc(queue: Sequence[Queued], held: Held, person_limit: int) -> Queued | None:
    for job in queue:
        # Work the PC is not ready for holds nothing back, whether or not it runs alone.
        if job.blocked is not None:
            continue
        if _held_back(job, held, person_limit) is None:
            return job
        # Nothing overtakes an exclusive run that only waits for slots to come free.
        if job.exclusive:
            return None
    return None


def readiness_after_cleanup(readiness: str | None) -> str:
    """What holds a TC whose cleaned attempt may still be running.

    What keeps the PC from doing it at all is said first, as the console orders the reasons.
    """
    return 'cleanup' if readiness in (None, 'slot') else readiness


def plan(queue: Sequence[Queued], held: Held, *, person_limit: int, last_role: Role | None, claim: bool) -> Plan:
    """Choose at most one piece of work, first in first out within a role.

    When both roles have something to give, a review goes first and the roles take turns after that. Reviews take no
    TC slot, so neither the person's limit nor an exclusive run holds them. ``claim`` is false when the PC asks for no
    new work, which still says why everything waits.
    """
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


# The names of what a PC reports when it has no free slot.
_PC_WAIT_REASONS = {'pc_full': 'slot', 'provider_full': 'slot'}


def shown_wait_reason(
    *, assigned: bool, job_reason: str | None, offer_reason: str | None, connected: bool
) -> str | None:
    """Why a waiting run has not started, as a screen says it at the time of reading.

    A PC that is not connected cannot correct what was saved, so that is not shown. After the run is given to the PC,
    only what the PC reports of the offer counts.
    """
    if not connected:
        return 'connection'
    if not assigned:
        return job_reason
    return _PC_WAIT_REASONS.get(offer_reason) if offer_reason is not None else None
