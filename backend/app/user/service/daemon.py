import math

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from hmac import compare_digest
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID, uuid4

from backend.app.user import model as user_model
from backend.app.user.crud import daemon as daemon_crud
from backend.app.user.domain import daemon as daemon_domain
from backend.app.user.service import accounts as accounts_service
from backend.common.daemon_contract import (
    AUTHORIZATION_CODE_TTL_SECONDS,
    AUTH_RATE_LIMIT_PER_IP,
    DEVICE_CODE_INTERVAL_SECONDS,
    DEVICE_CODE_SLOW_DOWN_ADD_SECONDS,
    DEVICE_CREDENTIAL_TTL_DAYS,
    PAIRING_CLEANUP_GRACE_SECONDS,
    PREFLIGHT_ACCEPTED_SECONDS,
    PREPARE_RATE_LIMIT_PER_IP,
    RATE_WINDOW_SECONDS,
    REQUEST_TTL_SECONDS,
    USER_CODE_ATTEMPTS_PER_ACCOUNT,
)
from backend.common.daemon_report import (
    HeartbeatReport,
    ProviderUsage,
    ReportedCapacity,
    ReportedModel,
    ReportedProvider,
    ReportedRole,
    Usage,
)
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection

    from backend.app.user.model import (
        DaemonObservation,
        DaemonOwner,
        DaemonPairing,
        DaemonRegistration,
        DaemonSession,
    )
    from backend.database import AsyncSession

from backend.app.user.domain.daemon import ApprovalOutcome as ApprovalOutcome
from backend.app.user.domain.daemon import AuthorizationRedirect as AuthorizationRedirect
from backend.app.user.domain.daemon import ControlCredential as ControlCredential
from backend.app.user.domain.daemon import CurrentDevice as CurrentDevice
from backend.app.user.domain.daemon import DeviceAuthorization as DeviceAuthorization
from backend.app.user.domain.daemon import DeviceRecord as DeviceRecord
from backend.app.user.domain.daemon import DeviceSummary as DeviceSummary
from backend.app.user.domain.daemon import EnvironmentFacts as EnvironmentFacts
from backend.app.user.domain.daemon import HeartbeatReceipt as HeartbeatReceipt
from backend.app.user.domain.daemon import IssuedToken as IssuedToken
from backend.app.user.domain.daemon import Link as Link
from backend.app.user.domain.daemon import LockedControlCredential as LockedControlCredential
from backend.app.user.domain.daemon import PairingCallback as PairingCallback
from backend.app.user.domain.daemon import PairingCancelled as PairingCancelled
from backend.app.user.domain.daemon import PairingConflict as PairingConflict
from backend.app.user.domain.daemon import PairingKind as PairingKind
from backend.app.user.domain.daemon import PairingProgress as PairingProgress
from backend.app.user.domain.daemon import PairingPrompt as PairingPrompt  # ruff:ignore[typing-only-first-party-import]
from backend.app.user.domain.daemon import PairingReference as PairingReference
from backend.app.user.domain.daemon import (
    PairingUnavailable as PairingUnavailable,  # ruff:ignore[typing-only-first-party-import]
)
from backend.app.user.domain.daemon import PairingView as PairingView
from backend.app.user.domain.daemon import PreparedPairing as PreparedPairing
from backend.app.user.domain.daemon import ProviderSetting as ProviderSetting
from backend.app.user.domain.daemon import Refusal as Refusal
from backend.app.user.domain.daemon import Replaces as Replaces
from backend.app.user.domain.daemon import RetiredDevice as RetiredDevice
from backend.app.user.domain.daemon import SessionSnapshot as SessionSnapshot
from backend.app.user.domain.daemon import TokenRefused as TokenRefused
from backend.app.user.domain.daemon import device_subject_id as device_subject_id
from backend.app.user.service.accounts import ProfileRecord as ProfileRecord

_PREPARE_MARKER = 'daemon.prepare'
_AUTH_MARKER = 'daemon.auth'
_USER_CODE_MARKER = 'daemon.user_code'
_REGISTRATION_EPOCH_MAX = 2**31 - 1


def now_utc() -> datetime:
    return datetime.now(UTC)


async def _rate_limit(
    db: AsyncSession, *, marker: str, key: str, limit: int, now: datetime
) -> daemon_domain.Refusal | None:
    ip_key = daemon_domain.secret_digest(f'{marker}:{key}').hex()
    lock_key = int.from_bytes(daemon_domain.secret_digest(f'rate-lock:{ip_key}')[:8], 'big', signed=True)
    await daemon_crud.lock_rate_key(db, lock_key)
    cutoff = now - timedelta(seconds=RATE_WINDOW_SECONDS)
    count, oldest = await daemon_crud.rate_window(db, marker=marker, ip_key=ip_key, cutoff=cutoff)
    if count >= limit:
        assert oldest is not None
        retry_after = max(1, math.ceil((oldest + timedelta(seconds=RATE_WINDOW_SECONDS) - now).total_seconds()))
        return daemon_domain.Refusal('rate_limited', retry_after)
    await daemon_crud.record_rate_event(db, marker=marker, ip_key=ip_key, now=now, cutoff=cutoff)
    return None


async def check_auth_rate_limit(db: AsyncSession, *, now: datetime, ip: str) -> daemon_domain.Refusal | None:
    return await _rate_limit(db, marker=_AUTH_MARKER, key=ip, limit=AUTH_RATE_LIMIT_PER_IP, now=now)


async def _purge_expired(db: AsyncSession, now: datetime) -> None:
    cutoff = now - timedelta(seconds=PAIRING_CLEANUP_GRACE_SECONDS)
    await daemon_crud.purge_expired_pairings(db, cutoff)


def _parse_uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except ValueError:
        return None


async def _resolve_resume_reference(
    db: AsyncSession,
    *,
    instance_id: str,
    device_id: str,
    previous_request_id: str | None,
    known_controller_id: str | None,
    known_account_ref: str | None,
    known_device_epoch: int | None,
) -> DaemonRegistration | None:
    """Find the registration a resume asks for, ended or not."""
    if previous_request_id is not None:
        parsed = _parse_uuid(previous_request_id)
        if parsed is None:
            return None
        previous = await daemon_crud.find_pairing(db, parsed)
        if previous is None or previous.state != 'completed' or previous.owner_id is None or previous.epoch is None:
            return None
        owner_id, epoch = previous.owner_id, previous.epoch
    else:
        if known_controller_id != instance_id or known_account_ref is None or known_device_epoch is None:
            return None
        if not 1 <= known_device_epoch <= _REGISTRATION_EPOCH_MAX:
            return None
        candidate = _parse_uuid(known_account_ref)
        if candidate is None:
            return None
        owner_id, epoch = candidate, known_device_epoch
    target = await daemon_crud.read_registration(db, owner_id, epoch)
    if target is None or target.device_id != device_id:
        return None
    return target


def _proves_device(target: DaemonRegistration, credential: str | None) -> bool:
    """Whether prepare carried the credential of this live registration; an expired one still proves the PC."""
    digest = _credential_digest(credential)
    return target.retired_at is None and digest is not None and compare_digest(digest, target.credential_hash)


async def prepare(
    db: AsyncSession,
    *,
    now: datetime,
    instance_id: str,
    intent: str,
    login_method: str,
    device_id: str,
    device_name: str,
    os: str,
    arch: str,
    observed_at: datetime,
    isolation_ready: bool,
    ip: str,
    previous_request_id: str | None = None,
    known_controller_id: str | None = None,
    known_account_ref: str | None = None,
    known_device_epoch: int | None = None,
    credential: str | None = None,
) -> daemon_domain.PreparedPairing | daemon_domain.Refusal:
    if refusal := await _rate_limit(db, marker=_PREPARE_MARKER, key=ip, limit=PREPARE_RATE_LIMIT_PER_IP, now=now):
        return refusal
    if login_method not in ('browser', 'device_code'):
        return daemon_domain.Refusal('invalid_request')
    if error := daemon_domain.preflight_error(observed_at, now, ready=isolation_ready):
        return daemon_domain.Refusal(error)
    target = None
    if intent == 'resume':
        target = await _resolve_resume_reference(
            db,
            instance_id=instance_id,
            device_id=device_id,
            previous_request_id=previous_request_id,
            known_controller_id=known_controller_id,
            known_account_ref=known_account_ref,
            known_device_epoch=known_device_epoch,
        )
    expires_at = now + timedelta(seconds=REQUEST_TTL_SECONDS)
    pairing = user_model.DaemonPairing(
        id=uuid4(),
        intent=intent,
        login_method=login_method,
        device_id=device_id,
        device_name=device_name,
        os=os,
        arch=arch,
        checked_at=observed_at,
        expires_at=expires_at,
        owner_id=None,
        state='prepared',
        approved_epoch=None,
        approved_at=None,
        exchanged_at=None,
        fail_reason=None,
        epoch=None,
        resume_owner_id=target.owner_id if target is not None else None,
        resume_epoch=target.epoch if target is not None else None,
        device_proven=target is not None and _proves_device(target, credential),
        redirect_uri=None,
        state_value=None,
        code_challenge=None,
        code_hash=None,
        code_expires_at=None,
        device_code_hash=None,
        user_code_hash=None,
        last_poll_at=None,
        poll_interval=DEVICE_CODE_INTERVAL_SECONDS,
    )
    daemon_crud.insert_pairing(db, pairing)
    await db.flush()
    await _purge_expired(db, now)
    check_expires_at = now + timedelta(seconds=PREFLIGHT_ACCEPTED_SECONDS)
    return daemon_domain.PreparedPairing(
        controller_id=instance_id,
        registration_request_id=str(pairing.id),
        expires_at=expires_at,
        check_expires_at=check_expires_at,
    )


async def authorize_browser(
    db: AsyncSession,
    *,
    pairing_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    ip: str,
) -> daemon_domain.AuthorizationRedirect | daemon_domain.Refusal:
    if refusal := await check_auth_rate_limit(db, now=now_utc(), ip=ip):
        return refusal
    parsed_id = _parse_uuid(pairing_id)
    if parsed_id is None:
        return daemon_domain.Refusal('invalid_request')
    pairing = await daemon_crud.find_pairing(db, parsed_id, lock=True)
    now = now_utc()
    if pairing is None or pairing.login_method != 'browser':
        return daemon_domain.Refusal('invalid_request')
    if pairing.state != 'prepared' or now >= pairing.expires_at:
        return daemon_domain.Refusal('invalid_request')
    if pairing.redirect_uri is None and pairing.state_value is None and pairing.code_challenge is None:
        pairing.redirect_uri = redirect_uri
        pairing.state_value = state
        pairing.code_challenge = code_challenge
    elif (
        pairing.redirect_uri != redirect_uri or pairing.state_value != state or pairing.code_challenge != code_challenge
    ):
        return daemon_domain.Refusal('invalid_request')
    await db.flush()
    return daemon_domain.AuthorizationRedirect(f'/daemon/connect?request={pairing.id}')


def _last_heard(session: DaemonSession | None, observation: DaemonObservation | None) -> datetime | None:
    return daemon_domain.last_heard(
        session.started_at if session is not None else None,
        observation.last_seen_at if observation is not None else None,
    )


def _connection(
    registration: DaemonRegistration,
    session: DaemonSession | None,
    observation: DaemonObservation | None,
    now: datetime,
) -> daemon_domain.ConnectionState:
    return daemon_domain.registration_connection(
        retired_at=registration.retired_at,
        update_reason=registration.update_reason,
        credential_expires_at=registration.credential_expires_at,
        approved_at=registration.approved_at,
        first_hello_at=registration.first_hello_at,
        heard_at=_last_heard(session, observation),
        closed_at=session.closed_at if session is not None else None,
        now=now,
    )


async def _device_summary(
    db: AsyncSession, registration: DaemonRegistration, now: datetime
) -> daemon_domain.DeviceSummary:
    session = await daemon_crud.read_session(db, registration.owner_id, registration.epoch)
    observation = await daemon_crud.read_observation(db, registration.owner_id, registration.epoch)
    return daemon_domain.DeviceSummary(
        device_id=registration.device_id,
        name=registration.device_name,
        os=registration.os,
        arch=registration.arch,
        connection=_connection(registration, session, observation, now),
    )


def _browser_callback(
    pairing: DaemonPairing, *, code: str | None = None, error: str | None = None
) -> daemon_domain.PairingCallback | None:
    if pairing.login_method != 'browser' or pairing.redirect_uri is None or pairing.state_value is None:
        return None
    return daemon_domain.PairingCallback(action=pairing.redirect_uri, state=pairing.state_value, code=code, error=error)


async def _accessible_pairing(
    db: AsyncSession, pairing_id: str, actor_id: UUID
) -> DaemonPairing | daemon_domain.Refusal:
    parsed_id = _parse_uuid(pairing_id)
    if parsed_id is None:
        return daemon_domain.Refusal('not_found')
    pairing = await daemon_crud.find_pairing(db, parsed_id)
    if pairing is None:
        return daemon_domain.Refusal('not_found')
    if refusal := _web_refusal(pairing, actor_id):
        return refusal
    return pairing


def _web_accessible(pairing: DaemonPairing, actor_id: UUID) -> bool:
    if pairing.login_method == 'browser':
        if pairing.redirect_uri is None or pairing.state_value is None or pairing.code_challenge is None:
            return False
        return pairing.owner_id is None or pairing.owner_id == actor_id
    if pairing.login_method == 'device_code':
        return pairing.owner_id == actor_id
    return False


def _web_refusal(pairing: DaemonPairing, actor_id: UUID) -> daemon_domain.Refusal | None:
    if not _web_accessible(pairing, actor_id):
        return daemon_domain.Refusal('not_found')
    if _resume_wrong_owner(pairing, actor_id):
        return daemon_domain.Refusal('wrong_owner')
    return None


async def _resume_target(db: AsyncSession, pairing: DaemonPairing, *, lock: bool = False) -> DaemonRegistration | None:
    if pairing.resume_owner_id is None or pairing.resume_epoch is None:
        return None
    target = await daemon_crud.read_registration(db, pairing.resume_owner_id, pairing.resume_epoch, lock=lock)
    if target is None or target.device_id != pairing.device_id:
        return None
    return target


def _auto_approvable(pairing: DaemonPairing, target: DaemonRegistration | None) -> bool:
    return daemon_domain.auto_approve_allowed(
        login_method=pairing.login_method,
        intent=pairing.intent,
        device_proven=pairing.device_proven,
        registration_active=target is not None and target.retired_at is None,
    )


def _resume_wrong_owner(pairing: DaemonPairing, actor_id: UUID) -> bool:
    return pairing.intent == 'resume' and pairing.resume_owner_id is not None and pairing.resume_owner_id != actor_id


async def _resume_view(db: AsyncSession, pairing: DaemonPairing) -> PairingPrompt | PairingUnavailable:
    target = await _resume_target(db, pairing)
    if target is None:
        return daemon_domain.PairingUnavailable(
            reason='not_registered', name=pairing.device_name, expires_at=pairing.expires_at
        )
    if target.retired_at is not None:
        return daemon_domain.PairingUnavailable(
            reason='revoked', name=pairing.device_name, expires_at=pairing.expires_at
        )
    return daemon_domain.PairingPrompt(
        kind='resume',
        name=pairing.device_name,
        os=pairing.os,
        arch=pairing.arch,
        checked_at=pairing.checked_at,
        created_at=pairing.expires_at - timedelta(seconds=REQUEST_TTL_SECONDS),
        expires_at=pairing.expires_at,
        generation=target.epoch,
        previous_device=None,
        replaces=None,
        auto_approve=_auto_approvable(pairing, target),
    )


async def _replacement_details(
    db: AsyncSession, pairing: DaemonPairing, kind: daemon_domain.PairingKind
) -> tuple[daemon_domain.Replaces, str | None]:
    if kind != 'replacement' or pairing.approved_epoch is None or pairing.approved_epoch == 0:
        return None, None
    owner_id = pairing.owner_id
    if owner_id is None:
        return None, None
    previous = await daemon_crud.read_registration(db, owner_id, pairing.approved_epoch)
    if previous is None:
        return None, None
    # Only the exchange of a later approval replaces a registration, and ending one any other way after this approval
    # closes the request. So the reason tells whether it had already ended, whatever the clock read at each step.
    retired_before = previous.retired_at is not None and previous.retire_reason != 'replaced'
    replaces = daemon_domain.replaces_for(
        previous_retired_before_approval=retired_before, same_device=previous.device_id == pairing.device_id
    )
    return replaces, previous.device_name


def _generation(latest: DaemonRegistration | None) -> int:
    return latest.epoch if latest is not None else 0


def _holds_other_device(pairing: DaemonPairing, registration: DaemonRegistration | None) -> bool:
    """Whether a plain registration would collide with another PC that is still registered."""
    return (
        pairing.intent == 'register'
        and registration is not None
        and registration.retired_at is None
        and registration.device_id != pairing.device_id
    )


async def _prompt_view(
    db: AsyncSession, pairing: DaemonPairing, owner_id: UUID, now: datetime
) -> daemon_domain.PairingView:
    previous = await daemon_crud.read_latest_registration(db, owner_id)
    current_generation = _generation(previous)
    if previous is not None and _holds_other_device(pairing, previous):
        return daemon_domain.PairingConflict(
            name=pairing.device_name,
            os=pairing.os,
            arch=pairing.arch,
            expires_at=pairing.expires_at,
            current_device=await _device_summary(db, previous, now),
        )
    kind = daemon_domain.pairing_kind(pairing.intent, current_generation)
    previous_device = None
    replaces: daemon_domain.Replaces = None
    if kind == 'replacement' and previous is not None:
        previous_device = await _device_summary(db, previous, now)
        replaces = daemon_domain.replaces_for(
            previous_retired_before_approval=previous.retired_at is not None,
            same_device=previous.device_id == pairing.device_id,
        )
    return daemon_domain.PairingPrompt(
        kind=kind,
        name=pairing.device_name,
        os=pairing.os,
        arch=pairing.arch,
        checked_at=pairing.checked_at,
        created_at=pairing.expires_at - timedelta(seconds=REQUEST_TTL_SECONDS),
        expires_at=pairing.expires_at,
        generation=current_generation,
        previous_device=previous_device,
        replaces=replaces,
    )


async def read_pairing(
    db: AsyncSession, *, now: datetime, actor_id: UUID, pairing_id: str
) -> daemon_domain.PairingView | daemon_domain.Refusal:
    accessible = await _accessible_pairing(db, pairing_id, actor_id)
    if isinstance(accessible, daemon_domain.Refusal):
        return accessible
    pairing = accessible
    owner_id = pairing.owner_id or actor_id
    if pairing.state in ('prepared', 'bound'):
        if now >= pairing.expires_at:
            return daemon_domain.Refusal('pairing_expired')
        if pairing.intent == 'resume':
            return await _resume_view(db, pairing)
        return await _prompt_view(db, pairing, owner_id, now)
    if pairing.state == 'approved':
        assert pairing.approved_at is not None
        deadline = daemon_domain.approved_deadline(
            pairing.approved_at, pairing.expires_at, login_method=pairing.login_method
        )
        kind = daemon_domain.pairing_kind(pairing.intent, pairing.approved_epoch or 0)
        if now >= deadline:
            return daemon_domain.PairingProgress(
                phase='failed',
                kind=kind,
                name=pairing.device_name,
                replaces=None,
                previous_name=None,
                expires_at=None,
                generation=None,
                reason='expired',
            )
        replaces, previous_name = await _replacement_details(db, pairing, kind)
        return daemon_domain.PairingProgress(
            phase='approved',
            kind=kind,
            name=pairing.device_name,
            replaces=replaces,
            previous_name=previous_name,
            expires_at=deadline,
            generation=None,
            reason=None,
        )
    if pairing.state == 'completed':
        assert pairing.epoch is not None and pairing.owner_id is not None and pairing.exchanged_at is not None
        registration = await daemon_crud.read_registration(db, pairing.owner_id, pairing.epoch)
        session = await daemon_crud.read_session(db, pairing.owner_id, pairing.epoch)
        kind = daemon_domain.pairing_kind(pairing.intent, pairing.approved_epoch or 0)
        replaces, previous_name = await _replacement_details(db, pairing, kind)
        phase = daemon_domain.after_exchange_phase(
            registration_retired=registration is None or registration.retired_at is not None,
            update_reason=registration.update_reason if registration is not None else None,
            hello_accepted_since_exchange=(
                session is not None and session.compatible and session.started_at >= pairing.exchanged_at
            ),
            seconds_since_exchange=(now - pairing.exchanged_at).total_seconds(),
        )
        return daemon_domain.PairingProgress(
            phase=phase,
            kind=kind,
            name=pairing.device_name,
            replaces=replaces,
            previous_name=previous_name,
            expires_at=None,
            generation=pairing.epoch,
            reason=None,
        )
    if pairing.state == 'canceled':
        return daemon_domain.PairingCancelled(pairing.device_name)
    assert pairing.state == 'failed'
    approved_epoch = pairing.approved_epoch
    if approved_epoch is None:
        approved_epoch = _generation(await daemon_crud.read_latest_registration(db, owner_id))
    kind = daemon_domain.pairing_kind(pairing.intent, approved_epoch)
    reason = pairing.fail_reason
    assert reason in ('expired', 'changed')
    return daemon_domain.PairingProgress(
        phase='failed',
        kind=kind,
        name=pairing.device_name,
        replaces=None,
        previous_name=None,
        expires_at=None,
        generation=None,
        reason=reason,
    )


async def _lock_open_pairing(
    db: AsyncSession, *, actor_id: UUID, pairing_id: str
) -> DaemonPairing | daemon_domain.Refusal:
    """Lock a request the person can still decide; its deadline is judged by the caller after its own locks."""
    accessible = await _accessible_pairing(db, pairing_id, actor_id)
    if isinstance(accessible, daemon_domain.Refusal):
        return accessible
    await _purge_expired(db, now_utc())
    await lock_view(db, actor_id)
    pairing = await daemon_crud.find_pairing(db, accessible.id, lock=True)
    if pairing is None:
        return daemon_domain.Refusal('not_found')
    if refusal := _web_refusal(pairing, actor_id):
        return refusal
    if pairing.state not in ('prepared', 'bound'):
        return daemon_domain.Refusal('pairing_used')
    return pairing


async def approve(
    db: AsyncSession, *, actor_id: UUID, pairing_id: str, expected_generation: int, automatic: bool = False
) -> daemon_domain.ApprovalOutcome | daemon_domain.Refusal:
    pairing = await _lock_open_pairing(db, actor_id=actor_id, pairing_id=pairing_id)
    if isinstance(pairing, daemon_domain.Refusal):
        return pairing
    latest = await daemon_crud.read_latest_registration(db, actor_id, lock=True)
    now = now_utc()
    if now >= pairing.expires_at:
        return daemon_domain.Refusal('pairing_expired')
    current_generation = _generation(latest)
    if _holds_other_device(pairing, latest):
        return daemon_domain.Refusal('registration_conflict')
    target = None
    if pairing.intent == 'resume':
        target = await _resume_target(db, pairing, lock=True)
        if target is None or target.retired_at is not None:
            return daemon_domain.Refusal('registration_conflict')
    # What the screen was told may no longer hold, so an approval nobody confirmed is judged again under the locks.
    if automatic and not _auto_approvable(pairing, target):
        return daemon_domain.Refusal('registration_conflict')
    if expected_generation != current_generation:
        return daemon_domain.Refusal('stale_generation')
    code = daemon_domain.new_secret() if pairing.login_method == 'browser' else None
    pairing.owner_id = actor_id
    pairing.approved_epoch = current_generation
    pairing.approved_at = now
    pairing.state = 'approved'
    pairing.fail_reason = None
    if code is not None:
        pairing.code_hash = daemon_domain.secret_digest(code)
        pairing.code_expires_at = now + timedelta(seconds=AUTHORIZATION_CODE_TTL_SECONDS)
    await db.flush()
    callback = _browser_callback(pairing, code=code)
    return daemon_domain.ApprovalOutcome(phase='approved', callback=callback)


async def cancel(
    db: AsyncSession, *, actor_id: UUID, pairing_id: str
) -> daemon_domain.ApprovalOutcome | daemon_domain.Refusal:
    pairing = await _lock_open_pairing(db, actor_id=actor_id, pairing_id=pairing_id)
    if isinstance(pairing, daemon_domain.Refusal):
        return pairing
    now = now_utc()
    if now >= pairing.expires_at:
        return daemon_domain.Refusal('pairing_expired')
    pairing.owner_id = actor_id
    pairing.state = 'canceled'
    pairing.fail_reason = None
    await db.flush()
    callback = _browser_callback(pairing, error='access_denied')
    return daemon_domain.ApprovalOutcome(phase='cancelled', callback=callback)


async def start_device_code(
    db: AsyncSession, *, pairing_id: str, verification_uri: str
) -> daemon_domain.DeviceAuthorization | daemon_domain.Refusal:
    parsed_id = _parse_uuid(pairing_id)
    if parsed_id is None:
        return daemon_domain.Refusal('invalid_request')
    pairing = await daemon_crud.find_pairing(db, parsed_id, lock=True)
    if pairing is None or pairing.login_method != 'device_code':
        return daemon_domain.Refusal('invalid_request')
    now = now_utc()
    if pairing.state == 'prepared' and now >= pairing.expires_at:
        return daemon_domain.Refusal('expired_token')
    if pairing.state != 'prepared' or pairing.device_code_hash is not None:
        return daemon_domain.Refusal('invalid_request')
    device_code = daemon_domain.new_secret()
    user_code = daemon_domain.new_user_code()
    for _ in range(5):
        if await daemon_crud.find_pairing_by_user_code_hash(db, daemon_domain.secret_digest(user_code)) is None:
            break
        user_code = daemon_domain.new_user_code()
    else:
        raise ContractFailureError('INTERNAL')
    pairing.device_code_hash = daemon_domain.secret_digest(device_code)
    pairing.user_code_hash = daemon_domain.secret_digest(user_code)
    pairing.poll_interval = DEVICE_CODE_INTERVAL_SECONDS
    pairing.last_poll_at = now
    await db.flush()
    expires_in = max(1, int((pairing.expires_at - now).total_seconds()))
    return daemon_domain.DeviceAuthorization(
        device_code=device_code,
        user_code=user_code,
        verification_uri=verification_uri,
        expires_in=expires_in,
        interval=pairing.poll_interval,
    )


async def enter_user_code(
    db: AsyncSession, *, actor_id: UUID, user_code: str
) -> daemon_domain.PairingReference | daemon_domain.Refusal:
    early_now = now_utc()
    if refusal := await _rate_limit(
        db,
        marker=_USER_CODE_MARKER,
        key=str(actor_id),
        limit=USER_CODE_ATTEMPTS_PER_ACCOUNT,
        now=early_now,
    ):
        return refusal
    code_hash = daemon_domain.secret_digest(user_code)
    candidate = await daemon_crud.find_pairing_by_user_code_hash(db, code_hash)
    if candidate is None:
        return daemon_domain.Refusal('not_found')
    locked = await _lock_user_code_pairing(db, actor_id=actor_id, candidate_id=candidate.id, code_hash=code_hash)
    if isinstance(locked, daemon_domain.Refusal):
        return locked
    pairing = locked
    now = now_utc()
    # Another account's request stays hidden even after its deadline.
    if pairing.owner_id is not None and pairing.owner_id != actor_id:
        return daemon_domain.Refusal('not_found')
    if pairing.state in ('prepared', 'bound'):
        if now >= pairing.expires_at:
            return daemon_domain.Refusal('pairing_expired')
        if pairing.owner_id is None:
            pairing.owner_id = actor_id
            pairing.state = 'bound'
            await db.flush()
        return daemon_domain.PairingReference(pairing.id)
    if pairing.owner_id == actor_id:
        return daemon_domain.PairingReference(pairing.id)
    return daemon_domain.Refusal('not_found')


async def _lock_user_code_pairing(
    db: AsyncSession, *, actor_id: UUID, candidate_id: UUID, code_hash: bytes
) -> DaemonPairing | daemon_domain.Refusal:
    await lock_view(db, actor_id)
    pairing = await daemon_crud.find_pairing(db, candidate_id, lock=True)
    if pairing is None or pairing.user_code_hash != code_hash or pairing.login_method != 'device_code':
        return daemon_domain.Refusal('not_found')
    if _resume_wrong_owner(pairing, actor_id):
        return daemon_domain.Refusal('wrong_owner')
    return pairing


async def _device_poll_result(db: AsyncSession, pairing: DaemonPairing, now: datetime) -> daemon_domain.TokenRefused:
    previous = pairing.last_poll_at
    too_soon = previous is not None and (now - previous).total_seconds() < pairing.poll_interval
    if too_soon:
        pairing.poll_interval += DEVICE_CODE_SLOW_DOWN_ADD_SECONDS
    pairing.last_poll_at = now
    await db.flush()
    return daemon_domain.TokenRefused('slow_down' if too_soon else 'authorization_pending')


async def _device_unapproved_result(
    db: AsyncSession, pairing: DaemonPairing, now: datetime
) -> daemon_domain.TokenRefused:
    if pairing.state == 'canceled':
        return daemon_domain.TokenRefused('access_denied')
    if pairing.state == 'completed':
        return daemon_domain.TokenRefused('invalid_grant')
    if now >= pairing.expires_at:
        if pairing.state != 'failed':
            pairing.state = 'failed'
            pairing.fail_reason = 'expired'
            await db.flush()
        return daemon_domain.TokenRefused('expired_token')
    if pairing.state in ('prepared', 'bound'):
        return await _device_poll_result(db, pairing, now)
    if pairing.state == 'failed':
        return daemon_domain.TokenRefused('invalid_grant')
    return daemon_domain.TokenRefused('authorization_pending')


async def _finish_exchange(
    db: AsyncSession,
    *,
    pairing: DaemonPairing,
    owner: DaemonOwner,
    active: DaemonRegistration | None,
    target: DaemonRegistration | None,
    now: datetime,
) -> tuple[str, datetime, int]:
    access_token = daemon_domain.new_secret()
    credential_expires_at = now + timedelta(days=DEVICE_CREDENTIAL_TTL_DAYS)
    if pairing.intent == 'resume':
        assert target is not None
        new_epoch = target.epoch
        target.device_name = pairing.device_name
        target.os = pairing.os
        target.arch = pairing.arch
        target.approved_at = now
        target.credential_hash = daemon_domain.secret_digest(access_token)
        target.credential_expires_at = credential_expires_at
        target.first_hello_at = None
        target.update_reason = None
    else:
        new_epoch = owner.last_epoch + 1
        owner.last_epoch = new_epoch
        if active is not None:
            _retire(active, 'replaced', now)
        daemon_crud.insert_registration(
            db,
            user_model.DaemonRegistration(
                owner_id=owner.owner_id,
                epoch=new_epoch,
                device_id=pairing.device_id,
                device_name=pairing.device_name,
                os=pairing.os,
                arch=pairing.arch,
                approved_at=now,
                credential_hash=daemon_domain.secret_digest(access_token),
                credential_expires_at=credential_expires_at,
                first_hello_at=None,
                update_reason=None,
                retired_at=None,
                retire_reason=None,
            ),
        )
    pairing.state = 'completed'
    pairing.exchanged_at = now
    pairing.epoch = new_epoch
    pairing.fail_reason = None
    await db.flush()
    return access_token, credential_expires_at, new_epoch


async def _issued_token(
    db: AsyncSession,
    *,
    instance_id: str,
    owner_id: UUID,
    pairing: DaemonPairing,
    access_token: str,
    credential_expires_at: datetime,
    new_epoch: int,
    now: datetime,
) -> daemon_domain.IssuedToken:
    role = await accounts_service.find_human_role(db, owner_id)
    replaced = pairing.intent != 'resume' and (pairing.approved_epoch or 0) != 0
    return daemon_domain.IssuedToken(
        controller_id=instance_id,
        account_ref=str(owner_id),
        device_id=pairing.device_id,
        device_epoch=new_epoch,
        access_token=access_token,
        expires_at=credential_expires_at,
        exchanged_at=now,
        replaced=replaced,
        owner_id=owner_id,
        actor_role='admin' if role == 'admin' else 'user',
    )


async def _apply_exchange_decision(
    db: AsyncSession, pairing: DaemonPairing, decision: daemon_domain.ExchangeDecision
) -> daemon_domain.TokenRefused | None:
    if decision.error is None:
        return None
    if decision.close_reason is not None and pairing.state != 'failed':
        pairing.state = 'failed'
        pairing.fail_reason = decision.close_reason
        await db.flush()
    return daemon_domain.TokenRefused(decision.error)


async def _exchange_pairing(
    db: AsyncSession,
    *,
    instance_id: str,
    owner_id: UUID,
    login_method: Literal['browser', 'device_code'],
    lock_pairing: Callable[[], Awaitable[DaemonPairing | None]],
    wrong_code_or_verifier: Callable[[DaemonPairing], bool],
    check_state: Callable[[DaemonPairing, datetime], Awaitable[daemon_domain.TokenRefused | None]] | None = None,
) -> daemon_domain.IssuedToken | daemon_domain.TokenRefused | daemon_domain.Refusal:
    locked_accounts = await accounts_service.lock_accounts(db, [owner_id])
    owner = await daemon_crud.read_owner(db, owner_id, lock=True)
    if owner is None:
        return daemon_domain.TokenRefused('access_denied')
    latest = await daemon_crud.read_latest_registration(db, owner_id, lock=True)
    active = await daemon_crud.read_active_registration(db, owner_id, lock=True)
    pairing = await lock_pairing()
    if pairing is None:
        return daemon_domain.TokenRefused('invalid_grant')
    now = now_utc()
    if check_state is not None and (refused := await check_state(pairing, now)):
        return refused
    target = await _resume_target(db, pairing, lock=True) if pairing.intent == 'resume' else None
    current_generation = _generation(latest)
    locked_account = locked_accounts.get(owner_id)
    intent = cast('Literal["register", "replace", "resume"]', pairing.intent)
    facts = daemon_domain.ExchangeFacts(
        login_method=login_method,
        intent=intent,
        wrong_code_or_verifier=wrong_code_or_verifier(pairing),
        code_used=pairing.state == 'completed',
        code_expired=daemon_domain.code_expired(
            code_expires_at=pairing.code_expires_at,
            expires_at=pairing.expires_at,
            now=now,
            login_method=login_method,
        ),
        owner_disabled=locked_account is None or locked_account.status != 'active',
        other_device_registered=_holds_other_device(pairing, active),
        registration_missing=pairing.intent == 'resume' and target is None,
        registration_retired=(pairing.intent == 'resume' and target is not None and target.retired_at is not None),
        request_closed=pairing.state in ('failed', 'canceled'),
        generation_changed=pairing.approved_epoch is None or pairing.approved_epoch != current_generation,
    )
    decision = daemon_domain.decide_exchange(facts)
    if refused := await _apply_exchange_decision(db, pairing, decision):
        return refused
    access_token, credential_expires_at, new_epoch = await _finish_exchange(
        db, pairing=pairing, owner=owner, active=active, target=target, now=now
    )
    return await _issued_token(
        db,
        instance_id=instance_id,
        owner_id=owner_id,
        pairing=pairing,
        access_token=access_token,
        credential_expires_at=credential_expires_at,
        new_epoch=new_epoch,
        now=now,
    )


async def exchange_authorization_code(
    db: AsyncSession,
    *,
    instance_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    ip: str,
) -> daemon_domain.IssuedToken | daemon_domain.TokenRefused | daemon_domain.Refusal:
    if refusal := await check_auth_rate_limit(db, now=now_utc(), ip=ip):
        return refusal
    code_hash = daemon_domain.secret_digest(code)
    initial = await daemon_crud.find_pairing_by_code_hash(db, code_hash)

    def wrong_code_or_verifier(pairing: DaemonPairing) -> bool:
        return (
            pairing.code_hash != code_hash
            or pairing.login_method != 'browser'
            or pairing.redirect_uri != redirect_uri
            or pairing.code_challenge is None
            or not daemon_domain.verifier_matches(code_verifier, pairing.code_challenge)
        )

    if initial is None or wrong_code_or_verifier(initial):
        return daemon_domain.TokenRefused('invalid_grant')
    owner_id = initial.owner_id
    if owner_id is None:
        return daemon_domain.TokenRefused('invalid_grant')

    async def lock_pairing() -> DaemonPairing | None:
        return await daemon_crud.find_pairing(db, initial.id, lock=True)

    return await _exchange_pairing(
        db,
        instance_id=instance_id,
        owner_id=owner_id,
        login_method='browser',
        lock_pairing=lock_pairing,
        wrong_code_or_verifier=wrong_code_or_verifier,
    )


async def _exchange_unbound_device_code(
    db: AsyncSession, code_hash: bytes
) -> daemon_domain.TokenRefused | daemon_domain.Refusal:
    pairing = await daemon_crud.find_pairing_by_device_code_hash(db, code_hash, lock=True)
    if pairing is None or pairing.login_method != 'device_code' or pairing.device_code_hash != code_hash:
        return daemon_domain.TokenRefused('invalid_grant')
    return await _device_unapproved_result(db, pairing, now_utc())


async def _device_approved_state_result(
    db: AsyncSession, pairing: DaemonPairing, now: datetime
) -> daemon_domain.TokenRefused | None:
    if pairing.state == 'canceled':
        return daemon_domain.TokenRefused('access_denied')
    if pairing.state in ('prepared', 'bound'):
        if now >= pairing.expires_at:
            pairing.state = 'failed'
            pairing.fail_reason = 'expired'
            await db.flush()
            return daemon_domain.TokenRefused('expired_token')
        return await _device_poll_result(db, pairing, now)
    return None


async def exchange_device_code(
    db: AsyncSession,
    *,
    instance_id: str,
    device_code: str,
    ip: str,
) -> daemon_domain.IssuedToken | daemon_domain.TokenRefused | daemon_domain.Refusal:
    if refusal := await check_auth_rate_limit(db, now=now_utc(), ip=ip):
        return refusal
    code_hash = daemon_domain.secret_digest(device_code)
    initial = await daemon_crud.find_pairing_by_device_code_hash(db, code_hash)
    if initial is None or initial.login_method != 'device_code':
        return daemon_domain.TokenRefused('invalid_grant')
    owner_id = initial.owner_id
    if owner_id is None:
        return await _exchange_unbound_device_code(db, code_hash)

    async def lock_pairing() -> DaemonPairing | None:
        pairing = await daemon_crud.find_pairing_by_device_code_hash(db, code_hash, lock=True)
        if pairing is None or pairing.device_code_hash != code_hash or pairing.login_method != 'device_code':
            return None
        return pairing

    def wrong_code_or_verifier(pairing: DaemonPairing) -> bool:
        return pairing.owner_id != owner_id or pairing.login_method != 'device_code'

    async def check_state(pairing: DaemonPairing, now: datetime) -> daemon_domain.TokenRefused | None:
        return await _device_approved_state_result(db, pairing, now)

    return await _exchange_pairing(
        db,
        instance_id=instance_id,
        owner_id=owner_id,
        login_method='device_code',
        lock_pairing=lock_pairing,
        wrong_code_or_verifier=wrong_code_or_verifier,
        check_state=check_state,
    )


def _retire(registration: DaemonRegistration, reason: str, now: datetime) -> None:
    registration.retired_at = now
    registration.retire_reason = reason


async def _close_requests(
    db: AsyncSession, owner_id: UUID, *, states: tuple[str, ...], intents: tuple[str, ...], now: datetime
) -> None:
    """Fail the owner's requests that could still be exchanged; one past its deadline already reads as ended."""
    for pairing in await daemon_crud.lock_owner_pairings(db, owner_id, states=states, intents=intents, now=now):
        if pairing.state == 'approved':
            assert pairing.approved_at is not None
            if now >= daemon_domain.approved_deadline(
                pairing.approved_at, pairing.expires_at, login_method=pairing.login_method
            ):
                continue
        pairing.state = 'failed'
        pairing.fail_reason = 'changed'


async def revoke(
    db: AsyncSession, owner_id: UUID, *, device_id: str, expected_generation: int
) -> daemon_domain.RetiredDevice | daemon_domain.Refusal | None:
    """Disconnect the owner's current PC, or return None when that generation is already disconnected.

    The caller holds the account lock.
    """
    await lock_view(db, owner_id)
    latest = await daemon_crud.read_latest_registration(db, owner_id, lock=True)
    if latest is None or (latest.epoch, latest.device_id) != (expected_generation, device_id):
        return daemon_domain.Refusal('stale_generation')
    if latest.retired_at is not None:
        return None
    now = now_utc()
    _retire(latest, 'revoked', now)
    # A resume stays open so that its exchange tells the PC to drop the old credential.
    await _close_requests(db, owner_id, states=('approved',), intents=('register', 'replace'), now=now)
    await db.flush()
    return daemon_domain.RetiredDevice(device_id=latest.device_id, retired_at=now)


async def retire_for_disabled_account(db: AsyncSession, owner_id: UUID) -> daemon_domain.RetiredDevice | None:
    """Close a disabled account's open requests and end its registration, if it has one.

    The caller holds the account lock.
    """
    await lock_view(db, owner_id)
    active = await daemon_crud.read_active_registration(db, owner_id, lock=True)
    now = now_utc()
    if active is not None:
        _retire(active, 'account_disabled', now)
    await _close_requests(
        db, owner_id, states=('bound', 'approved'), intents=('register', 'replace', 'resume'), now=now
    )
    await db.flush()
    if active is None:
        return None
    return daemon_domain.RetiredDevice(device_id=active.device_id, retired_at=now)


def new_session_secret() -> str:
    """Create an unpredictable control session identifier."""
    return daemon_domain.new_secret()


def _credential_digest(token: object) -> bytes | None:
    if not isinstance(token, str) or not 1 <= len(token) <= 256 or '\x00' in token:
        return None
    return daemon_domain.secret_digest(token)


def _credential_snapshot(registration: DaemonRegistration) -> daemon_domain.ControlCredential:
    return daemon_domain.ControlCredential(
        owner_id=registration.owner_id,
        epoch=registration.epoch,
        device_id=registration.device_id,
        credential_expires_at=registration.credential_expires_at,
        retired_at=registration.retired_at,
    )


async def resolve_control_credential(db: AsyncSession, token: object) -> daemon_domain.ControlCredential | None:
    digest = _credential_digest(token)
    if digest is None:
        return None
    registration = await daemon_crud.find_registration_by_credential_hash(db, digest)
    if registration is None:
        return None
    return _credential_snapshot(registration)


async def _lock_credential(
    db: AsyncSession,
    *,
    token: object,
    device_id: str,
    device_epoch: int,
    lock_account: bool,
) -> daemon_domain.LockedControlCredential | daemon_domain.Refusal | None:
    digest = _credential_digest(token)
    if digest is None:
        return None
    found = await daemon_crud.find_registration_by_credential_hash(db, digest)
    if found is None:
        return None
    if lock_account:
        await accounts_service.lock_accounts(db, [found.owner_id])
    owner = await daemon_crud.read_owner(db, found.owner_id, lock=True)
    registration = await daemon_crud.find_registration_by_credential_hash(db, digest, lock=True)
    if owner is None or registration is None:
        return None
    now = now_utc()
    if fault := _credential_snapshot(registration).fault(now):
        return daemon_domain.Refusal(fault)
    if registration.device_id != device_id or registration.epoch != device_epoch:
        return daemon_domain.Refusal('stale_epoch')
    return daemon_domain.LockedControlCredential(
        owner_id=registration.owner_id,
        epoch=registration.epoch,
        now=now,
    )


async def lock_control_credential(
    db: AsyncSession,
    *,
    token: object,
    device_id: str,
    device_epoch: int,
) -> daemon_domain.LockedControlCredential | daemon_domain.Refusal | None:
    return await _lock_credential(db, token=token, device_id=device_id, device_epoch=device_epoch, lock_account=True)


async def mark_protocol_update_required(db: AsyncSession, credential: daemon_domain.LockedControlCredential) -> None:
    registration = await daemon_crud.read_registration(db, credential.owner_id, credential.epoch, lock=True)
    if registration is not None:
        registration.update_reason = 'protocol'
        await db.flush()


async def start_control_session(
    db: AsyncSession,
    credential: daemon_domain.LockedControlCredential,
    *,
    session_id: str,
    daemon_version: str,
    capabilities: list[str],
    compatible: bool,
    now: datetime,
) -> None:
    registration = await daemon_crud.read_registration(db, credential.owner_id, credential.epoch, lock=True)
    if registration is None:
        raise ContractFailureError('INTERNAL')
    registration.update_reason = None if compatible else 'capability'
    if compatible and registration.first_hello_at is None:
        registration.first_hello_at = now
    row = await daemon_crud.read_session(db, credential.owner_id, credential.epoch, lock=True)
    if row is None:
        row = user_model.DaemonSession(owner_id=credential.owner_id, epoch=credential.epoch)
        daemon_crud.insert_session(db, row)
    row.session_id = session_id
    row.daemon_version = daemon_version
    row.capabilities = list(capabilities)
    row.compatible = compatible
    row.started_at = now
    row.closed_at = None
    row.reconciled_at = None
    await daemon_crud.reset_heartbeat_sequence(db, credential.owner_id, credential.epoch)
    await db.flush()


async def read_control_session(db: AsyncSession, owner_id: UUID, epoch: int) -> daemon_domain.SessionSnapshot | None:
    row = await daemon_crud.read_session(db, owner_id, epoch)
    if row is None:
        return None
    return daemon_domain.SessionSnapshot(
        session_id=row.session_id,
        capabilities=tuple(row.capabilities),
        closed_at=row.closed_at,
        reconciled=row.reconciled_at is not None,
    )


async def find_wake_sessions(db: AsyncSession, owner_ids: Collection[UUID]) -> list[tuple[UUID, int, str]]:
    """The owner, generation and session of those owners' current PCs that negotiated wake notices."""
    return [
        (owner_id, epoch, session_id)
        for owner_id, epoch, session_id in await daemon_crud.list_wake_sessions(db, owner_ids)
    ]


async def mark_reconciled(db: AsyncSession, owner_id: UUID, epoch: int, *, now: datetime) -> None:
    """Note that the current session has compared what the PC holds."""
    row = await daemon_crud.read_session(db, owner_id, epoch, lock=True)
    if row is not None and row.reconciled_at is None:
        row.reconciled_at = now
        await db.flush()


async def record_heartbeat(
    db: AsyncSession,
    *,
    token: object,
    device_id: str,
    device_epoch: int,
    session_id: str,
    report: HeartbeatReport,
) -> daemon_domain.HeartbeatReceipt | daemon_domain.Refusal | None:
    """Keep the latest adopted report of the current session.

    The account row is left unlocked so that a heartbeat never makes a signed-in web request wait for it.
    """
    credential = await _lock_credential(
        db, token=token, device_id=device_id, device_epoch=device_epoch, lock_account=False
    )
    if credential is None or isinstance(credential, daemon_domain.Refusal):
        return credential
    session = await daemon_crud.read_session(db, credential.owner_id, credential.epoch, lock=True)
    if session is None or session.session_id != session_id:
        return daemon_domain.Refusal('stale_session')
    row = await daemon_crud.read_observation(db, credential.owner_id, credential.epoch, lock=True)
    verdict: daemon_domain.HeartbeatVerdict = 'reject'
    if session.compatible:
        verdict = daemon_domain.heartbeat_verdict(
            sequence=report.heartbeat_seq,
            stored_sequence=row.heartbeat_seq if row is not None else 0,
            observed_at=report.observed_at,
            now=credential.now,
        )
    if verdict == 'adopt':
        if row is None:
            row = user_model.DaemonObservation(owner_id=credential.owner_id, epoch=credential.epoch)
            _store_report(row, report, credential.now)
            daemon_crud.insert_observation(db, row)
        else:
            _store_report(row, report, credential.now)
        await db.flush()
    return daemon_domain.HeartbeatReceipt(
        accepted=verdict != 'reject',
        stored=verdict == 'adopt',
        owner_id=credential.owner_id,
        received_at=credential.now,
    )


def _store_report(row: DaemonObservation, report: HeartbeatReport, received_at: datetime) -> None:
    row.heartbeat_seq = report.heartbeat_seq
    row.last_seen_at = received_at
    row.observed_at = report.observed_at
    row.isolation = {'ready': report.isolation_ready, 'reason': report.isolation_reason}
    row.isolation_observed_at = report.isolation_observed_at
    row.providers = [
        {**asdict(provider), 'observed_at': provider.observed_at.isoformat()} for provider in report.providers
    ]
    row.capacity = asdict(report.capacity)


def _stored_provider(data: dict[str, Any]) -> ReportedProvider:
    return ReportedProvider(
        provider=data['provider'],
        installed=data['installed'],
        version=data['version'],
        login=data['login'],
        observed_at=datetime.fromisoformat(data['observed_at']),
        reason=data['reason'],
        models=tuple(
            ReportedModel(
                id=model['id'],
                roles=tuple(model['roles']),
                efforts=tuple(model['efforts']),
                default_effort=model['default_effort'],
            )
            for model in data['models']
        ),
        roles=tuple(ReportedRole(**role) for role in data['roles']),
    )


def _stored_report(row: DaemonObservation) -> HeartbeatReport:
    isolation = cast('dict[str, Any]', row.isolation)
    capacity = cast('dict[str, Any]', row.capacity)
    return HeartbeatReport(
        heartbeat_seq=row.heartbeat_seq,
        observed_at=row.observed_at,
        isolation_ready=isolation['ready'],
        isolation_reason=isolation['reason'],
        isolation_observed_at=row.isolation_observed_at,
        providers=tuple(_stored_provider(cast('dict[str, Any]', data)) for data in row.providers),
        capacity=ReportedCapacity(
            pc=Usage(**capacity['pc']),
            providers=tuple(ProviderUsage(**usage) for usage in capacity['providers']),
        ),
    )


async def close_control_session(db: AsyncSession, *, token: object, session_id: str) -> UUID | None:
    """Note that the current session's WebSocket was closed normally and return whose view it may change."""
    digest = _credential_digest(token)
    if digest is None:
        return None
    found = await daemon_crud.find_registration_by_credential_hash(db, digest)
    if found is None:
        return None
    if await daemon_crud.read_owner(db, found.owner_id, lock=True) is None:
        return None
    # A login or a replacement that held the lock first may have ended this credential.
    registration = await daemon_crud.find_registration_by_credential_hash(db, digest, lock=True)
    if registration is None or registration.retired_at is not None:
        return None
    session = await daemon_crud.read_session(db, registration.owner_id, registration.epoch, lock=True)
    if session is None or session.session_id != session_id:
        return None
    now = now_utc()
    if now >= registration.credential_expires_at:
        return None
    session.closed_at = now
    await db.flush()
    return registration.owner_id


async def read_environment_facts(db: AsyncSession, owner_id: UUID, *, now: datetime) -> daemon_domain.EnvironmentFacts:
    """Collect what the owner's environment screens are judged from, with the connection computed at ``now``."""
    owner = await daemon_crud.read_owner(db, owner_id)
    if owner is None:
        raise ContractFailureError('UNAVAILABLE')
    registrations = await daemon_crud.list_registrations(db, owner_id)
    return daemon_domain.EnvironmentFacts(
        last_epoch=owner.last_epoch,
        view_version=owner.view_version,
        setup_completed_at=owner.setup_completed_at,
        device=await _current_device(db, registrations[0], now) if registrations else None,
        history=tuple(
            daemon_domain.DeviceRecord(
                generation=registration.epoch,
                device_id=registration.device_id,
                name=registration.device_name,
                approved_at=registration.approved_at,
                retired_at=registration.retired_at,
            )
            for registration in registrations
        ),
        profiles=tuple(await accounts_service.list_profiles(db, owner_id)),
        providers=tuple(
            daemon_domain.ProviderSetting(provider=row.provider, revision=row.revision, enabled=row.enabled)
            for row in await daemon_crud.list_provider_policies(db, owner_id)
        ),
    )


async def _current_device(
    db: AsyncSession, registration: DaemonRegistration, now: datetime
) -> daemon_domain.CurrentDevice:
    session = await daemon_crud.read_session(db, registration.owner_id, registration.epoch)
    observation = await daemon_crud.read_observation(db, registration.owner_id, registration.epoch)
    awaiting_kind: daemon_domain.PairingKind | None = None
    if daemon_domain.awaiting_first_hello(
        retired_at=registration.retired_at,
        update_reason=registration.update_reason,
        credential_expires_at=registration.credential_expires_at,
        approved_at=registration.approved_at,
        first_hello_at=registration.first_hello_at,
        now=now,
    ):
        pairing = await daemon_crud.read_last_exchange(db, registration.owner_id, registration.epoch)
        awaiting_kind = daemon_domain.pairing_kind(pairing.intent, pairing.approved_epoch or 0) if pairing else 'resume'
    version_read = session is not None and registration.update_reason != 'protocol'
    connection = _connection(registration, session, observation, now)
    return daemon_domain.CurrentDevice(
        device_id=registration.device_id,
        name=registration.device_name,
        os=registration.os,
        arch=registration.arch,
        connection=connection,
        awaiting_kind=awaiting_kind,
        update_reason=registration.update_reason,
        reconnect_reason=daemon_domain.reconnect_reason(
            connection, credential_expires_at=registration.credential_expires_at, now=now
        ),
        daemon_version=session.daemon_version if session is not None and version_read else None,
        last_seen_at=_last_heard(session, observation),
        report=_stored_report(observation) if observation is not None else None,
        report_received_at=observation.last_seen_at if observation is not None else None,
        session_id=session.session_id if session is not None else None,
        credential_expires_at=registration.credential_expires_at if registration.retired_at is None else None,
        first_hello_pending_since=(
            registration.approved_at
            if registration.retired_at is None
            and registration.update_reason is None
            and registration.first_hello_at is None
            else None
        ),
    )


async def read_links(db: AsyncSession, owner_ids: Collection[UUID], *, now: datetime) -> dict[UUID, daemon_domain.Link]:
    """How each owner's PC is connected at ``now`` and when it was last heard; one never registered is left out.

    A PC that signs in again keeps its registration, so what was heard before is still there.
    """
    links: dict[UUID, daemon_domain.Link] = {}
    for row in await daemon_crud.list_links(db, owner_ids):
        heard_at = daemon_domain.last_heard(row.started_at, row.last_seen_at)
        connection = daemon_domain.registration_connection(
            retired_at=row.retired_at,
            update_reason=row.update_reason,
            credential_expires_at=row.credential_expires_at,
            approved_at=row.approved_at,
            first_hello_at=row.first_hello_at,
            heard_at=heard_at,
            closed_at=row.closed_at,
            now=now,
        )
        links[row.owner_id] = daemon_domain.Link(
            connection=connection, last_seen_at=heard_at, session_started_at=row.started_at
        )
    return links


async def read_view_record(db: AsyncSession, owner_id: UUID) -> daemon_domain.ViewRecord:
    owner = await daemon_crud.read_owner(db, owner_id)
    if owner is None:
        raise ContractFailureError('UNAVAILABLE')
    return daemon_domain.ViewRecord(
        owner.view_digest, owner.view_due_at, owner.announced_connection, owner.announced_session_id
    )


async def save_view(
    db: AsyncSession,
    owner_id: UUID,
    digest: bytes,
    *,
    due_at: datetime | None,
    announced_connection: str,
    announced_session_id: str | None,
    setup_completed_at: datetime | None = None,
) -> tuple[int, int] | None:
    """Store what the view was judged to be and return the generation and version to signal, if it reads differently.

    The caller holds the daemon owner lock. No version is counted while the view reads the same or no PC was ever
    registered. Everything is written with one update and ``setup_completed_at`` never replaces an earlier one:
    updating this row twice in one transaction would make PostgreSQL lock the account, which a heartbeat must
    not wait for.
    """
    owner = await daemon_crud.read_owner(db, owner_id, lock=True)
    if owner is None:
        return None
    owner.view_due_at = due_at
    owner.announced_connection = announced_connection
    owner.announced_session_id = announced_session_id
    changed = owner.last_epoch != 0 and owner.view_digest != digest
    if changed:
        if owner.setup_completed_at is None:
            owner.setup_completed_at = setup_completed_at
        owner.view_digest = digest
        owner.view_version += 1
    await db.flush()
    return (owner.last_epoch, owner.view_version) if changed else None


async def lock_view(db: AsyncSession, owner_id: UUID) -> None:
    """Take the daemon owner lock, after the account's and before any provider or profile."""
    if await daemon_crud.read_owner(db, owner_id, lock=True) is None:
        raise ContractFailureError('UNAVAILABLE')


async def lock_registration(db: AsyncSession, owner_id: UUID) -> None:
    """Lock the owner's current registration, if any, after its daemon owner."""
    await daemon_crud.read_latest_registration(db, owner_id, lock=True)


async def lock_provider_setting(db: AsyncSession, owner_id: UUID, provider: str) -> daemon_domain.ProviderSetting:
    """Lock the owner's switch for one provider."""
    row = await daemon_crud.read_provider_policy(db, owner_id, provider, lock=True)
    if row is None:
        return daemon_domain.ProviderSetting.unsaved(provider)
    return daemon_domain.ProviderSetting(provider=provider, revision=row.revision, enabled=row.enabled)


async def save_provider_setting(db: AsyncSession, owner_id: UUID, setting: daemon_domain.ProviderSetting) -> None:
    row = await daemon_crud.read_provider_policy(db, owner_id, setting.provider, lock=True)
    if row is None:
        row = user_model.ProviderPolicy(owner_id=owner_id, provider=setting.provider)
        daemon_crud.insert_provider_policy(db, row)
    row.revision = setting.revision
    row.enabled = setting.enabled
    await db.flush()


async def read_pairing_deadline(db: AsyncSession, owner_id: UUID, *, now: datetime) -> datetime | None:
    return await daemon_crud.read_pairing_deadline(db, owner_id, now=now)


async def mark_registered_views_due(db: AsyncSession, now: datetime) -> None:
    """Have the next check look at every owner with a live registration."""
    await daemon_crud.mark_registered_views_due(db, now)


async def list_due_owners(db: AsyncSession, now: datetime) -> list[UUID]:
    return await daemon_crud.list_due_owners(db, now)


async def move_view_due(db: AsyncSession, owner_id: UUID, due_at: datetime | None, *, seen: datetime | None) -> None:
    await daemon_crud.move_view_due(db, owner_id, due_at, seen=seen)


async def lock_view_if_free(db: AsyncSession, owner_id: UUID) -> bool:
    """Take the daemon owner lock without waiting for whoever holds it."""
    return await daemon_crud.lock_owner_if_free(db, owner_id)
