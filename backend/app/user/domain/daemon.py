from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from secrets import choice, token_urlsafe
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid5

from backend.common.daemon_contract import (
    AUTHORIZATION_CODE_TTL_SECONDS,
    CLOCK_SKEW_SECONDS,
    FIRST_HELLO_SECONDS,
    OFFLINE_AFTER_SECONDS,
    PREFLIGHT_MAX_AGE_SECONDS,
    STALE_AFTER_SECONDS,
    USER_CODE_ALPHABET,
    USER_CODE_LENGTH,
)

if TYPE_CHECKING:
    from backend.app.user.domain.accounts import ProfileRecord
    from backend.common.daemon_report import HeartbeatReport

type PairingKind = Literal['initial', 'replacement', 'resume']
type Replaces = Literal['other_device', 'same_device', 'disconnected'] | None
type HeartbeatVerdict = Literal['adopt', 'replay', 'reject']
type ReconnectReason = Literal['credential_expired', 'no_first_hello']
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
class DeviceAuthorization:
    device_code: str = field(repr=False)
    user_code: str
    verification_uri: str
    expires_in: int
    interval: int


@dataclass(frozen=True, slots=True)
class PairingReference:
    pairing_id: UUID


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
class RetiredDevice:
    device_id: str
    retired_at: datetime


@dataclass(frozen=True, slots=True)
class ControlCredential:
    owner_id: UUID
    epoch: int
    device_id: str
    credential_expires_at: datetime
    retired_at: datetime | None

    def fault(self, now: datetime) -> Literal['auth_expired', 'stale_epoch'] | None:
        """Why this credential no longer authorizes anything at ``now``."""
        if now >= self.credential_expires_at:
            return 'auth_expired'
        if self.retired_at is not None:
            return 'stale_epoch'
        return None


@dataclass(frozen=True, slots=True)
class LockedControlCredential:
    owner_id: UUID
    epoch: int
    now: datetime


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    session_id: str
    capabilities: tuple[str, ...]
    closed_at: datetime | None
    reconciled: bool


@dataclass(frozen=True, slots=True)
class ReceivedReport:
    report: HeartbeatReport
    received_at: datetime


@dataclass(frozen=True, slots=True)
class HeartbeatReceipt:
    accepted: bool
    stored: bool
    owner_id: UUID
    received_at: datetime
    # What a stored report took the place of; nothing for the first one of a registration.
    replaced: ReceivedReport | None = None


@dataclass(frozen=True, slots=True)
class DeviceRecord:
    generation: int
    device_id: str
    name: str
    approved_at: datetime
    retired_at: datetime | None


@dataclass(frozen=True, slots=True)
class ProviderSetting:
    provider: str
    revision: int
    enabled: bool

    @classmethod
    def unsaved(cls, provider: str) -> ProviderSetting:
        """A provider never saved is on at revision 0."""
        return cls(provider=provider, revision=0, enabled=True)


@dataclass(frozen=True, slots=True)
class Link:
    """All that someone else may be told about a person's PC: whether it is connected and when it was last heard."""

    connection: ConnectionState
    last_seen_at: datetime | None
    session_started_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class CurrentDevice:
    device_id: str
    name: str
    os: str
    arch: str
    connection: ConnectionState
    awaiting_kind: PairingKind | None
    update_reason: str | None
    reconnect_reason: ReconnectReason | None
    daemon_version: str | None
    last_seen_at: datetime | None
    # When the report arrived. Its observation times are judged against this, not against a later negotiation.
    report_received_at: datetime | None
    report: HeartbeatReport | None
    session_id: str | None
    # Set while the registration lives: when its credential stops working, and since when it awaits a first hello.
    credential_expires_at: datetime | None
    first_hello_pending_since: datetime | None


@dataclass(frozen=True, slots=True)
class EnvironmentFacts:
    last_epoch: int
    view_version: int
    setup_completed_at: datetime | None
    device: CurrentDevice | None
    history: tuple[DeviceRecord, ...]
    profiles: tuple[ProfileRecord, ...]
    providers: tuple[ProviderSetting, ...]
    # The connection and session the owner's runs were last told of.
    announced_connection: str
    announced_session_id: str | None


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
    auto_approve: bool = False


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
    login_method: Literal['browser', 'device_code']
    intent: Literal['register', 'replace', 'resume']
    wrong_code_or_verifier: bool
    code_used: bool
    code_expired: bool
    owner_disabled: bool
    other_device_registered: bool
    registration_missing: bool
    registration_retired: bool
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


def new_user_code() -> str:
    raw = ''.join(choice(USER_CODE_ALPHABET) for _ in range(USER_CODE_LENGTH))
    return f'{raw[:4]}-{raw[4:]}'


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


def approved_deadline(
    approved_at: datetime, request_expires_at: datetime, *, login_method: str = 'browser'
) -> datetime:
    if login_method == 'device_code':
        return request_expires_at
    return min(approved_at + timedelta(seconds=AUTHORIZATION_CODE_TTL_SECONDS), request_expires_at)


def code_expired(
    *, code_expires_at: datetime | None, expires_at: datetime, now: datetime, login_method: str = 'browser'
) -> bool:
    if login_method == 'device_code':
        return now >= expires_at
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


def awaiting_first_hello(
    *,
    retired_at: datetime | None,
    update_reason: str | None,
    credential_expires_at: datetime,
    approved_at: datetime,
    first_hello_at: datetime | None,
    now: datetime,
) -> bool:
    """Whether the last sign-in of a live registration still waits for its first negotiation."""
    return (
        retired_at is None
        and update_reason is None
        and first_hello_at is None
        and now < credential_expires_at
        and (now - approved_at).total_seconds() < FIRST_HELLO_SECONDS
    )


def last_heard(started_at: datetime | None, last_seen_at: datetime | None) -> datetime | None:
    """When the PC was last known to be alive: the current session's start or a later adopted heartbeat."""
    return max((time for time in (started_at, last_seen_at) if time is not None), default=None)


def registration_connection(
    *,
    retired_at: datetime | None,
    update_reason: str | None,
    credential_expires_at: datetime,
    approved_at: datetime,
    first_hello_at: datetime | None,
    heard_at: datetime | None,
    closed_at: datetime | None,
    now: datetime,
) -> ConnectionState:
    """Judge a registration from its sign-in, when the PC was last heard and a normally closed WebSocket.

    While a sign-in waits for its first negotiation the earlier times are not looked at.
    """
    if retired_at is not None:
        return 'disconnected'
    if now >= credential_expires_at:
        return 'reconnect_required'
    if update_reason is not None:
        return 'update_required'
    if first_hello_at is None:
        if (now - approved_at).total_seconds() < FIRST_HELLO_SECONDS:
            return 'unconfirmed'
        return 'reconnect_required'
    if closed_at is not None and (heard_at is None or heard_at <= closed_at):
        return 'offline'
    if heard_at is None:
        return 'unconfirmed'
    silent_for = (now - heard_at).total_seconds()
    if silent_for >= OFFLINE_AFTER_SECONDS:
        return 'offline'
    if silent_for >= STALE_AFTER_SECONDS:
        return 'unconfirmed'
    return 'connected'


def reconnect_reason(
    connection: ConnectionState, *, credential_expires_at: datetime, now: datetime
) -> ReconnectReason | None:
    """Tell a PC that must sign in again from one that only has to be running."""
    if connection != 'reconnect_required':
        return None
    # An expired credential comes first: starting that PC would not connect it.
    return 'credential_expired' if now >= credential_expires_at else 'no_first_hello'


def auto_approve_allowed(*, login_method: str, intent: str, device_proven: bool, registration_active: bool) -> bool:
    """Whether a sign-in may be approved without asking the person.

    Only a browser sign-in qualifies that renews the live registration of a PC which showed its credential.
    Who may open the request is checked before this.
    """
    return login_method == 'browser' and intent == 'resume' and device_proven and registration_active


def heartbeat_verdict(*, sequence: int, stored_sequence: int, observed_at: datetime, now: datetime) -> HeartbeatVerdict:
    """Decide what one heartbeat of the current session changes. A stored sequence of zero means none yet."""
    if sequence == stored_sequence:
        return 'replay'
    if sequence < stored_sequence or (now - observed_at).total_seconds() >= STALE_AFTER_SECONDS:
        return 'reject'
    return 'adopt'


def decide_exchange(facts: ExchangeFacts) -> ExchangeDecision:
    """Apply the token exchange checks in their contract order."""
    if facts.wrong_code_or_verifier or facts.code_used:
        return ExchangeDecision('invalid_grant')
    if facts.code_expired:
        error = 'expired_token' if facts.login_method == 'device_code' else 'invalid_grant'
        return ExchangeDecision(error, 'expired')
    if facts.owner_disabled:
        return ExchangeDecision('access_denied', 'changed')
    if facts.intent == 'register' and facts.other_device_registered:
        return ExchangeDecision('registration_conflict', 'changed')
    if facts.intent == 'resume':
        if facts.registration_missing:
            return ExchangeDecision('not_registered', 'changed')
        if facts.registration_retired:
            return ExchangeDecision('revoked', 'changed')
    if facts.request_closed:
        return ExchangeDecision('invalid_grant', 'changed')
    if facts.intent in ('register', 'replace') and facts.generation_changed:
        return ExchangeDecision('invalid_grant', 'changed')
    return ExchangeDecision()
