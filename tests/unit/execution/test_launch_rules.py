"""Whether a start is allowed, and what an end without a start is called."""

import pytest

from backend.app.execution.domain import launch
from tests.support.contract_tables import DISPATCH


def _request(conditions: set[str]) -> launch.StartRequest:
    previous = None
    reported = 'replay_after_progress' in conditions
    if 'denied_before' in conditions:
        previous = launch.Decision('denied-request', 'not_permitted')
    elif 'already_granted' in conditions or 'other_request_after_grant' in conditions:
        previous = launch.Decision('another-request', None)
    elif 'replay_unreported' in conditions or 'replay_after_progress' in conditions:
        previous = launch.Decision('request', None)
    return launch.StartRequest(
        request_id='request',
        current=not conditions & {'jobId', 'assignmentNo', 'closed'},
        same_specification='specFingerprint' not in conditions,
        cancel_requested='canceled' in conditions,
        previous=previous,
        reported=reported,
        capable='capability_missing' not in conditions,
        permitted='not_permitted' not in conditions,
    )


@pytest.mark.parametrize(('conditions', 'outcome'), DISPATCH['start_check'])
def test_start_check(conditions: list[str], outcome: str) -> None:
    """The first objection in the contract's order answers the request."""
    request = _request(set(conditions))
    expected = request.previous.denial if outcome == 'first_denial' and request.previous is not None else outcome
    assert launch.judge_start(request) == expected


def test_a_refusal_is_repeated_whatever_the_request_id_and_whoever_may_run_now() -> None:
    """Decide an offer once."""
    request = launch.StartRequest(
        request_id='another',
        current=True,
        same_specification=True,
        cancel_requested=True,
        previous=launch.Decision('first', 'not_permitted'),
        reported=True,
        capable=True,
        permitted=True,
    )

    assert launch.judge_start(request) == 'not_permitted'


@pytest.mark.parametrize(
    ('state', 'reason', 'before', 'after'),
    # A report the schema refuses never reaches the rule.
    [row for row in DISPATCH['not_started_reports'] if row[2] != 'invalid_request'],
)
def test_the_cause_of_an_end_without_a_start(state: str, reason: str | None, before: str, after: str) -> None:
    """Name the PC's report the same whether or not the start had been allowed."""
    assert launch.abort_cause(state, reason) == before == after
