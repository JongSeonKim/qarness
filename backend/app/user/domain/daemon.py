from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe
from typing import Literal
from uuid import UUID, uuid5

from backend.common.daemon_contract import (
    AUTHORIZATION_CODE_TTL_SECONDS,
    CLOCK_SKEW_SECONDS,
    FIRST_HELLO_SECONDS,
    PREFLIGHT_MAX_AGE_SECONDS,
)

type PairingKind = Literal['initial', 'replacement', 'resume']
type Replaces = Literal['other_device', 'same_device', 'disconnected'] | None
type ConnectionState = Literal[
    'connected', 'unconfirmed', 'offline', 'update_required', 'reconnect_required', 'disconnected'
]


@dataclass(frozen=True, slots=True)
class Refusal:
    code: str
    retry_after: int = 0


@dataclass(frozen=True, slots=True)
class PreparedPairing:
    controller_id: str
    registration_request_id: str
    expires_at: datetime
    check_expires_at: datetime


@dataclass(frozen=True, slots=True)
class AuthorizationRedirect:
    location: str


@dataclass(frozen=True, slots=True)
class IssuedToken:
    controller_id: str
    account_ref: str
    device_id: str
    device_epoch: int
    access_token: str = field(repr=False)
    expires_at: datetime
    exchanged_at: datetime
    replaced: bool
    owner_id: UUID
    actor_role: Literal['admin', 'user']


@dataclass(frozen=True, slots=True)
class ControlCredential:
    owner_id: UUID
    epoch: int
    device_id: str
    credential_expires_at: datetime
    retired_at: datetime | None


@dataclass(frozen=True, slots=True)
class LockedControlCredential:
    owner_id: UUID
    epoch: int
    device_id: str
    now: datetime


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    session_id: str
    daemon_version: str
    capabilities: tuple[str, ...]
    compatible: bool
    started_at: datetime
    closed_at: datetime | None


@dataclass(frozen=True, slots=True)
class TokenRefused:
    error: str


@dataclass(frozen=True, slots=True)
class PairingCallback:
    action: str
    state: str
    code: str | None = field(default=None, repr=False)
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ApprovalOutcome:
    phase: Literal['approved', 'cancelled']
    callback: PairingCallback | None


@dataclass(frozen=True, slots=True)
class DeviceSummary:
    device_id: str
    name: str
    os: str
    arch: str
    connection: ConnectionState


@dataclass(frozen=True, slots=True)
class PairingPrompt:
    kind: PairingKind
    name: str
    os: str
    arch: str
    checked_at: datetime
    created_at: datetime
    expires_at: datetime
    generation: int
    previous_device: DeviceSummary | None
    replaces: Replaces
    running: int = 0
    waiting: int = 0
    reviewing: int = 0
    waiting_review: int = 0


@dataclass(frozen=True, slots=True)
class PairingConflict:
    name: str
    os: str
    arch: str
    expires_at: datetime
    current_device: DeviceSummary


@dataclass(frozen=True, slots=True)
class PairingUnavailable:
    reason: Literal['not_registered', 'revoked']
    name: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class PairingProgress:
    phase: Literal[
        'approved', 'connecting', 'activated', 'reconnect_required', 'update_required', 'disconnected', 'failed'
    ]
    kind: PairingKind
    name: str
    replaces: Replaces
    previous_name: str | None
    expires_at: datetime | None
    generation: int | None
    reason: Literal['expired', 'changed'] | None


@dataclass(frozen=True, slots=True)
class PairingCancelled:
    name: str


type PairingView = PairingPrompt | PairingConflict | PairingUnavailable | PairingProgress | PairingCancelled


@dataclass(frozen=True, slots=True)
class ExchangeFacts:
    wrong_code_or_verifier: bool
    code_used: bool
    code_expired: bool
    owner_disabled: bool
    other_device_registered: bool
    request_closed: bool
    generation_changed: bool


@dataclass(frozen=True, slots=True)
class ExchangeDecision:
    error: str | None = None
    close_reason: Literal['expired', 'changed'] | None = None


def secret_digest(raw: str) -> bytes:
    return sha256(raw.encode()).digest()


def new_secret() -> str:
    return token_urlsafe(32)


def device_subject_id(owner_id: UUID, device_id: str) -> UUID:
    return uuid5(owner_id, device_id)


def pkce_challenge(verifier: str) -> str:
    return urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b'=').decode('ascii')


def verifier_matches(verifier: str, challenge: str) -> bool:
    return compare_digest(pkce_challenge(verifier), challenge)


def preflight_error(observed_at: datetime, now: datetime, *, ready: bool) -> str | None:
    age = (now - observed_at).total_seconds()
    if age >= PREFLIGHT_MAX_AGE_SECONDS or age < -CLOCK_SKEW_SECONDS:
        return 'preflight_stale'
    if not ready:
        return 'preflight_not_ready'
    return None


def approved_deadline(approved_at: datetime, request_expires_at: datetime) -> datetime:
    return min(approved_at + timedelta(seconds=AUTHORIZATION_CODE_TTL_SECONDS), request_expires_at)


def code_expired(*, code_expires_at: datetime | None, expires_at: datetime, now: datetime) -> bool:
    return code_expires_at is None or now >= min(code_expires_at, expires_at)


def pairing_kind(intent: str, approved_epoch: int) -> PairingKind:
    if intent == 'resume':
        return 'resume'
    return 'initial' if approved_epoch == 0 else 'replacement'


def replaces_for(
    *, previous_retired_before_approval: bool, same_device: bool
) -> Literal['disconnected', 'same_device', 'other_device']:
    if previous_retired_before_approval:
        return 'disconnected'
    return 'same_device' if same_device else 'other_device'


def after_exchange_phase(
    *,
    registration_retired: bool,
    update_reason: str | None,
    hello_accepted_since_exchange: bool,
    seconds_since_exchange: float,
) -> Literal['disconnected', 'update_required', 'activated', 'connecting', 'reconnect_required']:
    if registration_retired:
        return 'disconnected'
    if update_reason is not None:
        return 'update_required'
    if hello_accepted_since_exchange:
        return 'activated'
    if seconds_since_exchange < FIRST_HELLO_SECONDS:
        return 'connecting'
    return 'reconnect_required'


def registration_connection(
    *,
    retired_at: datetime | None,
    update_reason: str | None,
    credential_expires_at: datetime,
    approved_at: datetime,
    first_hello_at: datetime | None,
    now: datetime,
) -> ConnectionState:
    if retired_at is not None:
        return 'disconnected'
    if update_reason is not None:
        return 'update_required'
    if now >= credential_expires_at:
        return 'reconnect_required'
    if first_hello_at is not None:
        return 'connected'
    if (now - approved_at).total_seconds() < FIRST_HELLO_SECONDS:
        return 'unconfirmed'
    return 'reconnect_required'


def decide_exchange(facts: ExchangeFacts) -> ExchangeDecision:
    """Apply the register exchange checks in their contract order."""
    if facts.wrong_code_or_verifier:
        return ExchangeDecision('invalid_grant')
    if facts.code_used:
        return ExchangeDecision('invalid_grant')
    if facts.code_expired:
        return ExchangeDecision('invalid_grant', 'expired')
    if facts.owner_disabled:
        return ExchangeDecision('access_denied', 'changed')
    if facts.other_device_registered:
        return ExchangeDecision('registration_conflict', 'changed')
    if facts.request_closed:
        return ExchangeDecision('invalid_grant')
    if facts.generation_changed:
        return ExchangeDecision('invalid_grant', 'changed')
    return ExchangeDecision()
