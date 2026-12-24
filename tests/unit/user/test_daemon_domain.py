from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

import pytest
import yaml

from backend.app.user.domain import daemon

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)
_TABLES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures/contracts/environment.yaml').read_text(encoding='utf-8')
)
_VERIFIER = 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'
_CHALLENGE = 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM'


def test_pkce_challenge_matches_the_rfc_example() -> None:
    """Derive the S256 challenge from the verifier and reject another verifier."""
    assert daemon.pkce_challenge(_VERIFIER) == _CHALLENGE
    assert daemon.verifier_matches(_VERIFIER, _CHALLENGE)
    assert not daemon.verifier_matches('x' * 43, _CHALLENGE)


@pytest.mark.parametrize(
    ('age_seconds', 'ready', 'expected'),
    [
        (0, True, None),
        (-5, True, None),
        (-5.001, True, 'preflight_stale'),
        (59.999, True, None),
        (60, True, 'preflight_stale'),
        (0, False, 'preflight_not_ready'),
        (60, False, 'preflight_stale'),
        (-5.001, False, 'preflight_stale'),
    ],
)
def test_preflight_age_and_readiness_are_checked_in_order(
    age_seconds: float,
    ready: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    expected: str | None,
) -> None:
    """Treat a five-second skew as fresh and a stale check as stale before readiness."""
    observed_at = _NOW - timedelta(seconds=age_seconds)
    assert daemon.preflight_error(observed_at, _NOW, ready=ready) == expected


def test_approved_deadline_uses_the_earlier_of_code_and_request_expiry() -> None:
    """Cap the approval deadline at one minute after approval and at request expiry."""
    expires_at = _NOW + timedelta(minutes=5)
    assert daemon.approved_deadline(_NOW, expires_at) == _NOW + timedelta(seconds=60)
    assert daemon.approved_deadline(expires_at - timedelta(seconds=10), expires_at) == expires_at
    assert daemon.approved_deadline(_NOW, expires_at, login_method='device_code') == expires_at


def test_code_expires_at_the_earlier_bound() -> None:
    """Expire authorization codes at the code deadline or the request deadline."""
    request_expiry = _NOW + timedelta(minutes=5)
    code_expiry = _NOW + timedelta(seconds=60)
    assert not daemon.code_expired(
        code_expires_at=code_expiry, expires_at=request_expiry, now=_NOW + timedelta(seconds=59)
    )
    assert daemon.code_expired(code_expires_at=code_expiry, expires_at=request_expiry, now=_NOW + timedelta(seconds=60))
    assert daemon.code_expired(
        code_expires_at=code_expiry,
        expires_at=_NOW + timedelta(seconds=30),
        now=_NOW + timedelta(seconds=30),
    )
    assert daemon.code_expired(code_expires_at=None, expires_at=request_expiry, now=_NOW)
    assert not daemon.code_expired(
        code_expires_at=None,
        expires_at=request_expiry,
        now=request_expiry - timedelta(seconds=1),
        login_method='device_code',
    )
    assert daemon.code_expired(
        code_expires_at=None,
        expires_at=request_expiry,
        now=request_expiry,
        login_method='device_code',
    )


def test_pairing_kind_and_replacement_reason() -> None:
    """Classify requests from intent and approved generation, then map replacement reasons."""
    assert daemon.pairing_kind('register', 0) == 'initial'
    assert daemon.pairing_kind('register', 3) == 'replacement'
    assert daemon.pairing_kind('resume', 3) == 'resume'
    assert daemon.replaces_for(previous_retired_before_approval=True, same_device=False) == 'disconnected'
    assert daemon.replaces_for(previous_retired_before_approval=False, same_device=True) == 'same_device'
    assert daemon.replaces_for(previous_retired_before_approval=False, same_device=False) == 'other_device'


@pytest.mark.parametrize(
    ('seconds', 'hello', 'update', 'retired', 'expected'),
    [
        (0, True, 'capability', True, 'disconnected'),
        (0, True, 'capability', False, 'update_required'),
        (0, True, None, False, 'activated'),
        (59.999, False, None, False, 'connecting'),
        (60, False, None, False, 'reconnect_required'),
    ],
)
def test_after_exchange_phase_prefers_contract_conditions_in_order(
    seconds: float,
    hello: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    update: str | None,
    retired: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    expected: str,
) -> None:
    """Choose the first matching completed phase after token exchange."""
    assert (
        daemon.after_exchange_phase(
            registration_retired=retired,
            update_reason=update,
            hello_accepted_since_exchange=hello,
            seconds_since_exchange=seconds,
        )
        == expected
    )


@pytest.mark.parametrize(
    ('retired_at', 'update_reason', 'expired', 'hello', 'age_seconds', 'expected'),
    [
        (_NOW, 'capability', True, True, 100, 'disconnected'),
        (None, 'capability', False, False, 100, 'update_required'),
        (None, None, False, False, 59.999, 'unconfirmed'),
        (None, None, False, False, 60, 'reconnect_required'),
    ],
)
def test_registration_connection_reports_the_first_matching_state(
    retired_at: datetime | None,
    update_reason: str | None,
    expired: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    hello: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    age_seconds: float,
    expected: str,
) -> None:
    """Judge the sign-in before the heartbeats, which here are recent."""
    approved_at = _NOW - timedelta(seconds=age_seconds)
    assert (
        daemon.registration_connection(
            retired_at=retired_at,
            update_reason=update_reason,
            credential_expires_at=_NOW - timedelta(days=1) if expired else _NOW + timedelta(days=30),
            approved_at=approved_at,
            first_hello_at=_NOW if hello else None,
            heard_at=_NOW,
            closed_at=None,
            now=_NOW,
        )
        == expected
    )


@pytest.mark.parametrize(('seconds', 'closed', 'valid', 'compatible', 'expected'), _TABLES['connection_state'])
def test_connection_follows_the_contract_table(
    seconds: float | None,
    closed: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    valid: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    compatible: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    expected: str,
) -> None:
    """Compute the connection from when the PC was last heard, a closed WebSocket and the sign-in."""
    # The table's missing time is a sign-in that has not negotiated yet.
    heard_at = None if seconds is None else _NOW - timedelta(seconds=seconds)
    assert (
        daemon.registration_connection(
            retired_at=None,
            update_reason=None if compatible else 'capability',
            credential_expires_at=_NOW + timedelta(days=1) if valid else _NOW,
            approved_at=_NOW - timedelta(seconds=10),
            first_hello_at=heard_at,
            heard_at=heard_at,
            closed_at=_NOW if closed else None,
            now=_NOW,
        )
        == expected
    )


@pytest.mark.parametrize(('method', 'intent', 'proven', 'registration', 'expected'), _TABLES['auto_approve'])
def test_auto_approval_follows_the_contract_table(
    method: str,
    intent: str,
    proven: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    registration: str,
    expected: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
) -> None:
    """Skip the confirmation only for a proven browser resume of a live registration."""
    allowed = daemon.auto_approve_allowed(
        login_method=method, intent=intent, device_proven=proven, registration_active=registration == 'active'
    )
    assert allowed is expected


@pytest.mark.parametrize(('valid', 'greeted', 'age', 'expected'), _TABLES['reconnect_reason'])
def test_reconnect_reason_follows_the_contract_table(
    valid: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    greeted: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    age: float,
    expected: str | None,
) -> None:
    """Name why a PC needs attention, putting the expired credential before the missing first negotiation."""
    signed_in = _NOW - timedelta(seconds=age)
    expires_at = _NOW + timedelta(days=1) if valid else _NOW
    heard_at = _NOW if greeted else None
    connection = daemon.registration_connection(
        retired_at=None,
        update_reason=None,
        credential_expires_at=expires_at,
        approved_at=signed_in,
        first_hello_at=signed_in if greeted else None,
        heard_at=heard_at,
        closed_at=None,
        now=_NOW,
    )
    assert daemon.reconnect_reason(connection, credential_expires_at=expires_at, now=_NOW) == expected


@pytest.mark.parametrize(('started', 'signal', 'closed', 'seen', 'expected'), _TABLES['last_heard'])
def test_a_negotiation_counts_as_hearing_from_the_pc(
    started: float,
    signal: float | None,
    closed: float | None,
    seen: float,
    expected: str,
) -> None:
    """Judge from the later of the session's start and the last heartbeat; a new session forgets the close."""

    def ago(seconds: float | None) -> datetime | None:
        return None if seconds is None else _NOW - timedelta(seconds=seconds)

    heard_at = daemon.last_heard(ago(started), ago(signal))
    assert heard_at == ago(seen)
    # A close older than the current session belongs to an earlier one, which the negotiation replaced.
    closed_at = None if closed is None or closed > started else ago(closed)
    connection = daemon.registration_connection(
        retired_at=None,
        update_reason=None,
        credential_expires_at=_NOW + timedelta(days=1),
        approved_at=_NOW - timedelta(days=1),
        first_hello_at=_NOW - timedelta(days=1),
        heard_at=heard_at,
        closed_at=closed_at,
        now=_NOW,
    )
    assert connection == expected


@pytest.mark.parametrize(
    ('sequence', 'stored', 'age', 'expected'),
    [
        (1, 0, 0, 'adopt'),
        (4, 3, 44.999, 'adopt'),
        (4, 3, 45, 'reject'),
        (4, 3, -30, 'adopt'),
        (3, 3, 0, 'replay'),
        (3, 3, 120, 'replay'),
        (2, 3, 0, 'reject'),
    ],
)
def test_heartbeat_verdict_separates_replays_from_old_samples(
    sequence: int, stored: int, age: float, expected: str
) -> None:
    """Adopt only a later, fresh sample and answer a repeated sequence without changing anything."""
    observed_at = _NOW - timedelta(seconds=age)
    verdict = daemon.heartbeat_verdict(sequence=sequence, stored_sequence=stored, observed_at=observed_at, now=_NOW)
    assert verdict == expected


def test_exchange_checks_follow_the_contract_order() -> None:
    """Return the first failing exchange check and whether it closes the request."""

    def facts(
        *,
        login_method: Literal['browser', 'device_code'] = 'browser',
        intent: Literal['register', 'replace', 'resume'] = 'register',
        wrong_code_or_verifier: bool = False,
        code_used: bool = False,
        code_expired: bool = False,
        owner_disabled: bool = False,
        other_device_registered: bool = False,
        registration_missing: bool = False,
        registration_retired: bool = False,
        request_closed: bool = False,
        generation_changed: bool = False,
    ) -> daemon.ExchangeFacts:
        return daemon.ExchangeFacts(
            login_method=login_method,
            intent=intent,
            wrong_code_or_verifier=wrong_code_or_verifier,
            code_used=code_used,
            code_expired=code_expired,
            owner_disabled=owner_disabled,
            other_device_registered=other_device_registered,
            registration_missing=registration_missing,
            registration_retired=registration_retired,
            request_closed=request_closed,
            generation_changed=generation_changed,
        )

    cases = [
        (
            facts(
                wrong_code_or_verifier=True,
                code_used=True,
                code_expired=True,
                owner_disabled=True,
                other_device_registered=True,
                registration_missing=True,
                registration_retired=True,
                request_closed=True,
                generation_changed=True,
            ),
            daemon.ExchangeDecision('invalid_grant'),
        ),
        (
            facts(
                code_used=True,
                code_expired=True,
                owner_disabled=True,
                other_device_registered=True,
                registration_missing=True,
                registration_retired=True,
                request_closed=True,
                generation_changed=True,
            ),
            daemon.ExchangeDecision('invalid_grant'),
        ),
        (
            facts(
                code_expired=True,
                owner_disabled=True,
                other_device_registered=True,
                registration_missing=True,
                registration_retired=True,
                request_closed=True,
                generation_changed=True,
            ),
            daemon.ExchangeDecision('invalid_grant', 'expired'),
        ),
        (
            facts(
                owner_disabled=True,
                other_device_registered=True,
                registration_missing=True,
                registration_retired=True,
                request_closed=True,
                generation_changed=True,
            ),
            daemon.ExchangeDecision('access_denied', 'changed'),
        ),
        (
            facts(
                other_device_registered=True,
                registration_missing=True,
                registration_retired=True,
                request_closed=True,
                generation_changed=True,
            ),
            daemon.ExchangeDecision('registration_conflict', 'changed'),
        ),
        (
            facts(
                registration_missing=True,
                registration_retired=True,
                request_closed=True,
                generation_changed=True,
            ),
            daemon.ExchangeDecision('invalid_grant', 'changed'),
        ),
        (
            facts(request_closed=True, generation_changed=True),
            daemon.ExchangeDecision('invalid_grant', 'changed'),
        ),
        (facts(generation_changed=True), daemon.ExchangeDecision('invalid_grant', 'changed')),
        (facts(), daemon.ExchangeDecision()),
        (
            facts(login_method='device_code', code_expired=True, request_closed=True),
            daemon.ExchangeDecision('expired_token', 'expired'),
        ),
        (
            facts(intent='resume', registration_missing=True, registration_retired=True),
            daemon.ExchangeDecision('not_registered', 'changed'),
        ),
        (
            facts(intent='resume', registration_retired=True, request_closed=True),
            daemon.ExchangeDecision('revoked', 'changed'),
        ),
        (
            facts(intent='resume', generation_changed=True, request_closed=True),
            daemon.ExchangeDecision('invalid_grant', 'changed'),
        ),
        (
            facts(intent='resume', generation_changed=True),
            daemon.ExchangeDecision(),
        ),
    ]
    for built, expected in cases:
        assert daemon.decide_exchange(built) == expected


@pytest.mark.parametrize(
    ('owner_id', 'device_id', 'expected'),
    [
        ('11111111-1111-4111-8111-111111111111', 'D2', '57cd43f9-a212-5f11-bebc-e8a0e95da1cb'),
        (
            '11111111-1111-4111-8111-111111111111',
            '6f1c2a9e-0d5b-4c7e-9a43-2f0b8e7d1c55',
            '6b5cd79b-8e34-51a1-ba8f-b37cb057b17a',
        ),
        ('22222222-2222-4222-8222-222222222222', 'D2', '939852a8-5dd5-5536-bb6c-630ff1215744'),
    ],
)
def test_device_audit_subject_uses_the_owner_namespace_and_stored_device_id(
    owner_id: str, device_id: str, expected: str
) -> None:
    """Derive the stable device audit subject from the owner UUID and the PC's stored ID."""
    assert daemon.device_subject_id(UUID(owner_id), device_id) == UUID(expected)
