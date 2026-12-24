"""Which queued work is given next and what the rest waits for."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import yaml

from backend.app.execution.domain import dispatch

_TABLES = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/dispatch.yaml').read_text(encoding='utf-8')
)


@dataclass(frozen=True)
class _Work:
    """A stand-in for queued work, written as its name and what makes it special."""

    name: str
    role: dispatch.Role = 'tc'
    exclusive: bool = False
    readiness: str | None = None


def _plan(
    work: list[_Work],
    *,
    held: int = 0,
    exclusive_held: bool = False,
    last_role: dispatch.Role | None = None,
    claim: bool = True,
) -> tuple[str | None, dict[str, str | None]]:
    queue = [
        dispatch.Queued(UUID(int=number), item.role, number, item.exclusive, item.readiness)
        for number, item in enumerate(work, 1)
    ]
    names = {job.job_id: item.name for job, item in zip(queue, work, strict=True)}
    plan = dispatch.plan(
        list(reversed(queue)),
        dispatch.Held(held, exclusive_held),
        person_limit=4,
        last_role=last_role,
        claim=claim,
    )
    chosen = names[plan.chosen] if plan.chosen is not None else None
    return chosen, {names[job_id]: reason for job_id, reason in plan.reasons.items()}


@pytest.mark.parametrize(('last_role', 'chosen'), [(None, 'r1'), ('tc', 'r1'), ('review', 't1')])
def test_a_review_goes_first_and_the_roles_take_turns(last_role: dispatch.Role | None, chosen: str) -> None:
    """Give the role that was not given last when both can be."""
    work = [_Work('t1'), _Work('t2'), _Work('r1', 'review'), _Work('r2', 'review')]

    assert _plan(work, last_role=last_role)[0] == chosen


@pytest.mark.parametrize(
    ('work', 'last_role', 'chosen'),
    [
        ([_Work('t1'), _Work('r1', 'review', readiness='login')], 'tc', 't1'),
        ([_Work('t1', readiness='model_unavailable'), _Work('r1', 'review')], 'review', 'r1'),
    ],
)
def test_the_only_role_with_something_to_give_gets_it(work: list[_Work], last_role: dispatch.Role, chosen: str) -> None:
    """Do not let turns hold back the only role the PC can take."""
    assert _plan(work, last_role=last_role)[0] == chosen


def test_neither_the_limit_nor_an_exclusive_run_holds_a_review() -> None:
    """Count no TC slot against a review."""
    work = [_Work('t1'), _Work('r1', 'review', exclusive=False)]

    assert _plan(work, held=4, exclusive_held=True) == ('r1', {'t1': 'exclusive'})


def test_a_full_slot_is_reported_and_holds_nothing_back() -> None:
    """Leave the slot limit to the PC."""
    work = [_Work('t1', readiness='slot'), _Work('t2', readiness='slot')]

    assert _plan(work) == ('t1', {'t2': 'slot'})


def test_asking_for_no_work_still_says_why_everything_waits() -> None:
    """Judge the queue even when nothing may be given."""
    work = [_Work('t1'), _Work('t2', readiness='login'), _Work('r1', 'review', readiness='slot')]

    assert _plan(work, claim=False) == (None, {'t1': None, 't2': 'login', 'r1': 'slot'})


@pytest.mark.parametrize(
    ('held', 'chosen', 'reason'), [(2, 't1', None), (3, 't1', 'person_limit'), (4, None, 'person_limit')]
)
def test_one_person_holds_no_more_than_the_limit(held: int, chosen: str | None, reason: str | None) -> None:
    """Count the slot about to be taken for the work behind it."""
    given, reasons = _plan([_Work('t1'), _Work('t2')], held=held)

    assert given == chosen
    assert reasons['t2'] == reason


@pytest.mark.parametrize(('queue', 'held', 'alone', 'chosen', 'reasons'), _TABLES['tc_order'])
def test_tc_order(
    queue: list[list[Any]], held: int, chosen: str | None, reasons: dict[str, str | None], *, alone: bool
) -> None:
    """Pass over work the PC is not ready for, and let nothing past an exclusive run that waits for a slot."""
    work = [_Work(name, exclusive=exclusive, readiness=readiness) for name, exclusive, readiness in queue]

    assert _plan(work, held=held, exclusive_held=alone) == (chosen, reasons)


@pytest.mark.parametrize(('state', 'job_reason', 'offer_reason', 'connection', 'shown'), _TABLES['wait_display'])
def test_the_wait_reason_shown(
    state: str, job_reason: str | None, offer_reason: str | None, connection: str, shown: str | None
) -> None:
    """A PC that is not connected comes first, then what was saved where the work now is."""
    reason = dispatch.shown_wait_reason(
        assigned=state == 'assigned',
        job_reason=job_reason,
        offer_reason=offer_reason,
        connected=connection == 'connected',
    )

    assert reason == shown


def test_an_unknown_reason_from_the_pc_is_not_shown() -> None:
    """Say only what the screens have words for."""
    reason = dispatch.shown_wait_reason(assigned=True, job_reason=None, offer_reason='something_new', connected=True)

    assert reason is None
