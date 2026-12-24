"""Whether a start is allowed, and what an end without a start is called."""

from pathlib import Path

import pytest
import yaml

from backend.app.execution.domain import launch

_TABLES = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/dispatch.yaml').read_text(encoding='utf-8')
)


def _request(conditions: set[str]) -> launch.StartRequest:
    previous = None
    if 'already_granted' in conditions:
        previous = launch.Decision('another-request', None)
    if 'replay_unreported' in conditions:
        previous = launch.Decision('request', None)
    return launch.StartRequest(
        request_id='request',
        current=not conditions & {'jobId', 'assignmentNo', 'closed'},
        same_specification='specFingerprint' not in conditions,
        run_ended='canceled' in conditions,
        previous=previous,
        reported=False,
        capable='capability_missing' not in conditions,
        permitted='not_permitted' not in conditions,
    )


@pytest.mark.parametrize(('conditions', 'outcome'), _TABLES['start_check'])
def test_start_check(conditions: list[str], outcome: str) -> None:
    """The first objection in the contract's order answers the request."""
    assert launch.judge_start(_request(set(conditions))) == outcome


def test_a_refusal_is_repeated_whatever_the_request_id_and_whoever_may_run_now() -> None:
    """Decide an offer once."""
    request = launch.StartRequest(
        request_id='another',
        current=True,
        same_specification=True,
        run_ended=True,
        previous=launch.Decision('first', 'not_permitted'),
        reported=True,
        capable=True,
        permitted=True,
    )

    assert launch.judge_start(request) == 'not_permitted'


@pytest.mark.parametrize(
    ('state', 'reason', 'before', 'after'),
    # A report the schema refuses never reaches the rule.
    [row for row in _TABLES['not_started_reports'] if row[2] != 'invalid_request'],
)
def test_the_cause_of_an_end_without_a_start(state: str, reason: str | None, before: str, after: str) -> None:
    """Name the PC's report the same whether or not the start had been allowed."""
    assert launch.abort_cause(state, reason) == before == after
