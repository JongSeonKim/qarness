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
        capable=True,
        permitted=True,
    )

    assert launch.judge_start(request) == 'not_permitted'


@pytest.mark.parametrize(
    ('state', 'reason', 'granted', 'cause'),
    [
        ('rejected', 'isolation_not_ready', False, 'start_rejected'),
        ('failed', 'config_mismatch', False, 'config_mismatch'),
        ('failed', 'grant_lost', True, 'grant_lost'),
        ('failed', 'spawn_failed', True, 'spawn_failed'),
        ('failed', 'config_mismatch', True, 'config_mismatch'),
        ('failed', 'something_new', True, 'worker_error'),
        ('failed', None, True, 'worker_error'),
        # A PC cannot say the server refused it once the server allowed the start.
        ('failed', 'not_permitted', True, 'worker_error'),
        # No cause is named for these.
        ('canceled', 'cancel', False, None),
        ('failed', 'spawn_failed', False, None),
        ('rejected', 'isolation_not_ready', True, None),
    ],
)
def test_the_cause_of_an_end_without_a_start(
    state: str, reason: str | None, cause: str | None, *, granted: bool
) -> None:
    """Name the PC's report by the contract's cause, or by none."""
    assert launch.abort_cause(state, reason, granted=granted) == cause
