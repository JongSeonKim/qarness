"""Answers for cancelling, stopping, cleaning up, closed assignments, and a stop's display state."""

from datetime import UTC, datetime, timedelta
from typing import Literal

import pytest

from backend.app.execution.domain import actions, stop
from tests.support.contract_tables import ACTIONS


def _termination(reported: bool, later: bool) -> str | None:  # ruff:ignore[boolean-type-hint-positional-argument]
    """The stored exit state of a PC that reported an unconfirmed exit, and may have confirmed it since."""
    if later:
        return 'confirmed'
    return 'unconfirmed' if reported else None


@pytest.mark.parametrize(
    ('action', 'status', 'attempt_matches', 'stop_requested', 'connection', 'reported', 'later', 'answer'),
    ACTIONS['run_actions'],
)
def test_run_actions(
    action: Literal['cancel', 'stop', 'cleanup'],
    status: str,
    *,
    attempt_matches: bool,
    stop_requested: bool,
    connection: str,
    reported: bool,
    later: bool,
    answer: str,
) -> None:
    """The first objection decides whether the request is accepted; only a cleanup asks about the PC."""
    assert (
        actions.judge_action(
            action,
            status=status,
            attempt_matches=attempt_matches,
            stop_requested=stop_requested,
            cleanable=actions.cleanup_allowed(connection=connection, termination=_termination(reported, later)),
        )
        == answer
    )


@pytest.mark.parametrize(('connection', 'reported', 'later', 'accepted'), ACTIONS['cleanup_request'])
def test_cleanup_requests(connection: str, *, reported: bool, later: bool, accepted: bool) -> None:
    """A PC that is heard from has to have reported an exit it has not confirmed."""
    assert actions.cleanup_allowed(connection=connection, termination=_termination(reported, later)) is accepted


@pytest.mark.parametrize(
    ('status', 'stop_requested', 'can_write', 'connection', 'reported', 'later', 'buttons', 'denial'),
    ACTIONS['run_buttons'],
)
def test_cleanup_denials(
    status: str,
    *,
    stop_requested: bool,
    can_write: bool,
    connection: str,
    reported: bool,
    later: bool,
    buttons: list[str],
    denial: str | None,
) -> None:
    """The first reason a run cannot be cleaned up is the one the screen says."""
    assert (
        actions.cleanup_denial(
            status=status, connection=connection, termination=_termination(reported, later), can_write=can_write
        )
        == denial
    )


@pytest.mark.parametrize(('received', 'observed', 'used', 'empty'), ACTIONS['provider_slot_empty'])
def test_provider_slot_empty(received: float, observed: float, *, used: int | None, empty: bool) -> None:
    """Only a report received after the cleanup and observed beyond the clock skew shows the slot free."""
    cleaned = datetime(2026, 1, 1, tzinfo=UTC)
    assert (
        actions.provider_slot_empty(
            cleaned_at=cleaned,
            received_at=cleaned + timedelta(seconds=received),
            observed_at=cleaned + timedelta(seconds=observed),
            used=used,
        )
        is empty
    )


@pytest.mark.parametrize(
    ('run_ended', 'received', 'connection', 'termination', 'later', 'left', 'expected_phase', 'unconfirmed', 'pending'),
    ACTIONS['stop_phases'],
)
def test_stop_phases(
    *,
    run_ended: bool,
    received: bool,
    connection: str,
    termination: str | None,
    later: bool,
    left: int,
    expected_phase: str,
    unconfirmed: bool,
    pending: int | None,
) -> None:
    """A stop's phase, unconfirmed exit and pending file count are decided when read."""
    assert (
        stop.phase(
            run_ended=run_ended,
            received=received,
            connection=connection,
            termination=termination,
            later_confirmed=later,
        )
        == expected_phase
    )
    assert (
        stop.exit_unconfirmed(
            run_status='aborted' if run_ended else 'running',
            granted=True,
            connection=connection,
            termination=termination,
            later_confirmed=later,
        )
        is unconfirmed
    )
    assert (
        stop.pending_evidence(
            run_ended=run_ended,
            stop_requested=True,
            has_result=termination is not None,
            count=left,
        )
        == pending
    )


@pytest.mark.parametrize(
    ('status', 'granted', 'connection', 'termination', 'later', 'unconfirmed'), ACTIONS['exit_views']
)
def test_exit_views(
    status: str,
    *,
    granted: bool,
    connection: str,
    termination: str | None,
    later: bool,
    unconfirmed: bool,
) -> None:
    """A running launch is unconfirmed when the PC was cut off or reported an unconfirmed exit."""
    assert (
        stop.exit_unconfirmed(
            run_status=status,
            granted=granted,
            connection=connection,
            termination=termination,
            later_confirmed=later,
        )
        is unconfirmed
    )


@pytest.mark.parametrize(('state', 'reason', 'known', 'valid', 'expected'), ACTIONS['stopping_causes'])
def test_stopping_causes(
    state: str | None, reason: str | None, *, known: bool, valid: bool, expected: str | None
) -> None:
    """While stopping, omit causes when the exit is unknown, the state is canceled, or there is a verdict."""
    assert (
        stop.stopping_cause(
            state,
            reason,
            producer='daemon',
            assigned_provider='daemon',
            observed_model=None,
            requested_model='',
            exit_confirmed=known,
            valid_output=valid,
        )
        == expected
    )


@pytest.mark.parametrize(
    ('state', 'reason'),
    [('succeeded', None), ('failed', 'cli_error')],
    ids=['verdict-from-another-model', 'failure-from-another-model'],
)
def test_stopping_causes_report_another_model(state: str, reason: str | None) -> None:
    """A stored result that ran on another model shows model_mismatch whether it passed or failed."""
    assert (
        stop.stopping_cause(
            state,
            reason,
            producer='claude_code',
            assigned_provider='claude_code',
            observed_model='other-model',
            requested_model='requested-model',
            exit_confirmed=True,
            valid_output=True,
        )
        == 'model_mismatch'
    )


@pytest.mark.parametrize(('closer', 'stored', 'same', 'answer'), ACTIONS['closed_results'])
def test_closed_results(closer: str, *, stored: bool, same: bool, answer: str) -> None:
    """A report for a closed assignment repeats its accepted result or is refused."""
    closed_by = 'result' if closer == 'by_result' else 'server'
    assert actions.closed_result_answer(closed_by=closed_by, stored=stored, same=same) == answer


@pytest.mark.parametrize(
    ('assignment', 'stop_requested', 'waiting_cancelled', 'cancelled', 'resolved'), ACTIONS['reconcile_views']
)
def test_reconcile_views(
    assignment: Literal['open', 'closed_by_result', 'closed_by_server'],
    *,
    stop_requested: bool,
    waiting_cancelled: bool,
    cancelled: bool,
    resolved: bool,
) -> None:
    """A closed-by-server assignment is called resolved, and cancel requested follows the run's state."""
    assert actions.reconcile_answer(assignment, stop_requested=stop_requested, waiting_cancelled=waiting_cancelled) == (
        cancelled,
        resolved,
    )


@pytest.mark.parametrize(
    ('assignment', 'granted', 'termination', 'same_seq', 'confirmed', 'expected'),
    ACTIONS['termination_updates'],
)
def test_termination_updates(
    assignment: Literal['open', 'closed_by_result', 'closed_by_server', 'unknown'],
    *,
    granted: bool,
    termination: str | None,
    same_seq: bool,
    confirmed: bool,
    expected: str,
) -> None:
    """A late confirmation ends an open run, records a server-closed one, or is left out."""
    assert (
        actions.termination_update_outcome(
            known_assignment=assignment != 'unknown',
            granted=granted,
            stored_termination=termination,
            same_result_seq=same_seq,
            already_confirmed=confirmed,
            closed_by_server=assignment == 'closed_by_server',
            open_assignment=assignment == 'open',
        )
        == expected
    )


def test_a_late_confirmation_only_ends_an_unconfirmed_result() -> None:
    """Leave an already ended result alone unless it was unconfirmed, while resends and cleanup stay the same."""
    for termination, already_confirmed, closed_by_server in (
        ('not_started', False, False),
        ('confirmed', False, False),
        (None, False, False),
        ('confirmed', True, False),
        (None, True, False),
        ('not_started', False, True),
    ):
        expected = 'accept_without_change' if already_confirmed else 'record_only' if closed_by_server else 'ignore'
        assert (
            actions.termination_update_outcome(
                known_assignment=True,
                granted=True,
                stored_termination=termination,
                same_result_seq=True,
                already_confirmed=already_confirmed,
                closed_by_server=closed_by_server,
                open_assignment=True,
            )
            == expected
        )
    assert (
        actions.termination_update_outcome(
            known_assignment=True,
            granted=True,
            stored_termination='unconfirmed',
            same_result_seq=True,
            already_confirmed=False,
            closed_by_server=False,
            open_assignment=True,
        )
        == 'end_run'
    )


@pytest.mark.parametrize(
    ('status', 'granted', 'connection', 'unsettled', 'after_result', 'expected'),
    ACTIONS['evidence_recovery_views'],
)
def test_evidence_recovery_views(
    status: str,
    *,
    granted: bool,
    connection: str,
    unsettled: int,
    after_result: bool,
    expected: str,
) -> None:
    """Recovery shows in progress only in a connected new session with files still to come."""
    assert (
        stop.evidence_recovery(
            run_status=status,
            granted=granted,
            connection=connection,
            unsettled_files=unsettled,
            session_started_after_result=after_result,
        )
        == expected
    )
