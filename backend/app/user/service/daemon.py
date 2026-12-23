import math

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from backend.app.user import model as user_model
from backend.app.user.crud import daemon as daemon_crud
from backend.app.user.domain import daemon as daemon_domain
from backend.app.user.service import accounts as accounts_service
from backend.common.daemon_contract import (
    AUTHORIZATION_CODE_TTL_SECONDS,
    AUTH_RATE_LIMIT_PER_IP,
    DEVICE_CODE_INTERVAL_SECONDS,
    DEVICE_CREDENTIAL_TTL_DAYS,
    PAIRING_CLEANUP_GRACE_SECONDS,
    PREFLIGHT_ACCEPTED_SECONDS,
    PREPARE_RATE_LIMIT_PER_IP,
    RATE_WINDOW_SECONDS,
    REQUEST_TTL_SECONDS,
)
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from backend.app.user.model import DaemonPairing, DaemonRegistration
    from backend.database import AsyncSession

from backend.app.user.domain.daemon import ApprovalOutcome as ApprovalOutcome
from backend.app.user.domain.daemon import AuthorizationRedirect as AuthorizationRedirect
from backend.app.user.domain.daemon import ControlCredential as ControlCredential
from backend.app.user.domain.daemon import DeviceSummary as DeviceSummary
from backend.app.user.domain.daemon import IssuedToken as IssuedToken
from backend.app.user.domain.daemon import LockedControlCredential as LockedControlCredential
from backend.app.user.domain.daemon import PairingCallback as PairingCallback
from backend.app.user.domain.daemon import PairingCancelled as PairingCancelled
from backend.app.user.domain.daemon import PairingConflict as PairingConflict
from backend.app.user.domain.daemon import PairingKind as PairingKind
from backend.app.user.domain.daemon import PairingProgress as PairingProgress
from backend.app.user.domain.daemon import PairingPrompt as PairingPrompt
from backend.app.user.domain.daemon import PairingUnavailable as PairingUnavailable
from backend.app.user.domain.daemon import PairingView as PairingView
from backend.app.user.domain.daemon import PreparedPairing as PreparedPairing
from backend.app.user.domain.daemon import Refusal as Refusal
from backend.app.user.domain.daemon import Replaces as Replaces
from backend.app.user.domain.daemon import SessionSnapshot as SessionSnapshot
from backend.app.user.domain.daemon import TokenRefused as TokenRefused
from backend.app.user.domain.daemon import device_subject_id as device_subject_id

_PREPARE_MARKER = 'daemon.prepare'
_AUTH_MARKER = 'daemon.auth'


def now_utc() -> datetime:
    return datetime.now(UTC)


async def _rate_limit(
    db: AsyncSession, *, marker: str, ip: str, limit: int, now: datetime
) -> daemon_domain.Refusal | None:
    ip_key = daemon_domain.secret_digest(f'{marker}:{ip}').hex()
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
    return await _rate_limit(db, marker=_AUTH_MARKER, ip=ip, limit=AUTH_RATE_LIMIT_PER_IP, now=now)


async def _purge_expired(db: AsyncSession, now: datetime) -> None:
    cutoff = now - timedelta(seconds=PAIRING_CLEANUP_GRACE_SECONDS)
    await daemon_crud.purge_expired_pairings(db, cutoff)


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
) -> daemon_domain.PreparedPairing | daemon_domain.Refusal:
    if refusal := await _rate_limit(db, marker=_PREPARE_MARKER, ip=ip, limit=PREPARE_RATE_LIMIT_PER_IP, now=now):
        return refusal
    if intent != 'register' or login_method != 'browser':
        return daemon_domain.Refusal('invalid_request')
    if error := daemon_domain.preflight_error(observed_at, now, ready=isolation_ready):
        return daemon_domain.Refusal(error)
    await _purge_expired(db, now)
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
        resume_of=None,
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
    if refusal := await _rate_limit(db, marker=_AUTH_MARKER, ip=ip, limit=AUTH_RATE_LIMIT_PER_IP, now=now_utc()):
        return refusal
    try:
        parsed_id = UUID(pairing_id)
    except ValueError:
        return daemon_domain.Refusal('invalid_request')
    pairing = await daemon_crud.find_pairing(db, parsed_id, lock=True)
    now = now_utc()
    if pairing is None or pairing.login_method != 'browser' or pairing.intent != 'register':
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


def _device_summary(registration: DaemonRegistration, now: datetime) -> daemon_domain.DeviceSummary:
    return daemon_domain.DeviceSummary(
        device_id=registration.device_id,
        name=registration.device_name,
        os=registration.os,
        arch=registration.arch,
        connection=daemon_domain.registration_connection(
            retired_at=registration.retired_at,
            update_reason=registration.update_reason,
            credential_expires_at=registration.credential_expires_at,
            approved_at=registration.approved_at,
            first_hello_at=registration.first_hello_at,
            now=now,
        ),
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
    try:
        parsed_id = UUID(pairing_id)
    except ValueError:
        return daemon_domain.Refusal('not_found')
    pairing = await daemon_crud.find_pairing(db, parsed_id)
    if pairing is None or not _web_accessible(pairing, actor_id):
        return daemon_domain.Refusal('not_found')
    return pairing


def _web_accessible(pairing: DaemonPairing, actor_id: UUID) -> bool:
    if pairing.login_method == 'browser':
        if pairing.redirect_uri is None or pairing.state_value is None or pairing.code_challenge is None:
            return False
        return pairing.owner_id is None or pairing.owner_id == actor_id
    if pairing.login_method == 'device_code':
        return pairing.owner_id == actor_id
    return False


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
    retired_before = (
        previous.retired_at is not None
        and pairing.approved_at is not None
        and previous.retired_at <= pairing.approved_at
    )
    replaces = daemon_domain.replaces_for(
        previous_retired_before_approval=retired_before, same_device=previous.device_id == pairing.device_id
    )
    return replaces, previous.device_name


async def _prompt_view(
    db: AsyncSession, pairing: DaemonPairing, owner_id: UUID, now: datetime
) -> daemon_domain.PairingView:
    previous = await daemon_crud.read_latest_registration(db, owner_id)
    current_generation = previous.epoch if previous is not None else 0
    if previous is not None and previous.retired_at is None and previous.device_id != pairing.device_id:
        return daemon_domain.PairingConflict(
            name=pairing.device_name,
            os=pairing.os,
            arch=pairing.arch,
            expires_at=pairing.expires_at,
            current_device=_device_summary(previous, now),
        )
    kind = daemon_domain.pairing_kind(pairing.intent, current_generation)
    previous_device = None
    replaces: daemon_domain.Replaces = None
    if kind == 'replacement' and previous is not None:
        previous_device = _device_summary(previous, now)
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
        return await _prompt_view(db, pairing, owner_id, now)
    if pairing.state == 'approved':
        assert pairing.approved_at is not None
        deadline = daemon_domain.approved_deadline(pairing.approved_at, pairing.expires_at)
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
                session is not None
                and session.compatible
                and session.closed_at is None
                and session.started_at >= pairing.exchanged_at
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
        latest = await daemon_crud.read_latest_registration(db, owner_id)
        approved_epoch = latest.epoch if latest is not None else 0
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


async def _lock_writer(db: AsyncSession, *, actor_id: UUID, pairing_id: str) -> DaemonPairing | daemon_domain.Refusal:
    owner = await daemon_crud.read_owner(db, actor_id, lock=True)
    if owner is None:
        raise ContractFailureError('UNAVAILABLE')
    try:
        parsed_id = UUID(pairing_id)
    except ValueError:
        return daemon_domain.Refusal('not_found')
    pairing = await daemon_crud.find_pairing(db, parsed_id, lock=True)
    if pairing is None or not _web_accessible(pairing, actor_id):
        return daemon_domain.Refusal('not_found')
    return pairing


async def approve(
    db: AsyncSession, *, actor_id: UUID, pairing_id: str, expected_generation: int
) -> daemon_domain.ApprovalOutcome | daemon_domain.Refusal:
    accessible = await _accessible_pairing(db, pairing_id, actor_id)
    if isinstance(accessible, daemon_domain.Refusal):
        return accessible
    await _purge_expired(db, now_utc())
    found = await _lock_writer(db, actor_id=actor_id, pairing_id=pairing_id)
    if isinstance(found, daemon_domain.Refusal):
        return found
    pairing = found
    if pairing.state not in ('prepared', 'bound'):
        return daemon_domain.Refusal('pairing_used')
    latest = await daemon_crud.read_latest_registration(db, actor_id, lock=True)
    now = now_utc()
    if now >= pairing.expires_at:
        return daemon_domain.Refusal('pairing_expired')
    current_generation = latest.epoch if latest is not None else 0
    if (
        pairing.intent == 'register'
        and latest is not None
        and latest.retired_at is None
        and latest.device_id != pairing.device_id
    ):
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
    callback = _browser_callback(pairing, code=code) if code is not None else None
    return daemon_domain.ApprovalOutcome(phase='approved', callback=callback)


async def cancel(
    db: AsyncSession, *, actor_id: UUID, pairing_id: str
) -> daemon_domain.ApprovalOutcome | daemon_domain.Refusal:
    accessible = await _accessible_pairing(db, pairing_id, actor_id)
    if isinstance(accessible, daemon_domain.Refusal):
        return accessible
    await _purge_expired(db, now_utc())
    found = await _lock_writer(db, actor_id=actor_id, pairing_id=pairing_id)
    if isinstance(found, daemon_domain.Refusal):
        return found
    pairing = found
    if pairing.state not in ('prepared', 'bound'):
        return daemon_domain.Refusal('pairing_used')
    now = now_utc()
    if now >= pairing.expires_at:
        return daemon_domain.Refusal('pairing_expired')
    pairing.owner_id = actor_id
    pairing.state = 'canceled'
    pairing.fail_reason = None
    await db.flush()
    callback = _browser_callback(pairing, error='access_denied') if pairing.login_method == 'browser' else None
    return daemon_domain.ApprovalOutcome(phase='cancelled', callback=callback)


async def exchange_authorization_code(
    db: AsyncSession,
    *,
    instance_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    ip: str,
) -> daemon_domain.IssuedToken | daemon_domain.TokenRefused | daemon_domain.Refusal:
    if refusal := await _rate_limit(db, marker=_AUTH_MARKER, ip=ip, limit=AUTH_RATE_LIMIT_PER_IP, now=now_utc()):
        return refusal
    code_hash = daemon_domain.secret_digest(code)
    initial = await daemon_crud.find_pairing_by_code_hash(db, code_hash)
    if initial is None or initial.login_method != 'browser' or initial.intent != 'register':
        return daemon_domain.TokenRefused('invalid_grant')
    if (
        initial.redirect_uri != redirect_uri
        or initial.code_challenge is None
        or not daemon_domain.verifier_matches(code_verifier, initial.code_challenge)
    ):
        return daemon_domain.TokenRefused('invalid_grant')
    owner_id = initial.owner_id
    if owner_id is None:
        return daemon_domain.TokenRefused('invalid_grant')
    locked_accounts = await accounts_service.lock_accounts(db, [owner_id])
    owner = await daemon_crud.read_owner(db, owner_id, lock=True)
    if owner is None:
        return daemon_domain.TokenRefused('access_denied')
    latest = await daemon_crud.read_latest_registration(db, owner_id, lock=True)
    active = await daemon_crud.read_active_registration(db, owner_id, lock=True)
    pairing = await daemon_crud.find_pairing(db, initial.id, lock=True)
    if pairing is None:
        return daemon_domain.TokenRefused('invalid_grant')
    now = now_utc()
    wrong_code_or_verifier = (
        pairing.code_hash != code_hash
        or pairing.login_method != 'browser'
        or pairing.intent != 'register'
        or pairing.redirect_uri != redirect_uri
        or pairing.code_challenge is None
        or not daemon_domain.verifier_matches(code_verifier, pairing.code_challenge)
    )
    current_generation = latest.epoch if latest is not None else 0
    locked_account = locked_accounts.get(owner_id)
    facts = daemon_domain.ExchangeFacts(
        wrong_code_or_verifier=wrong_code_or_verifier,
        code_used=pairing.state == 'completed',
        code_expired=daemon_domain.code_expired(
            code_expires_at=pairing.code_expires_at, expires_at=pairing.expires_at, now=now
        ),
        owner_disabled=locked_account is None or locked_account.status != 'active',
        other_device_registered=(
            pairing.intent == 'register' and active is not None and active.device_id != pairing.device_id
        ),
        request_closed=pairing.state in ('failed', 'canceled'),
        generation_changed=pairing.approved_epoch is None or pairing.approved_epoch != current_generation,
    )
    decision = daemon_domain.decide_exchange(facts)
    if decision.error is not None:
        if decision.close_reason is not None and pairing.state != 'failed':
            pairing.state = 'failed'
            pairing.fail_reason = decision.close_reason
            await db.flush()
        return daemon_domain.TokenRefused(decision.error)
    replaced = pairing.approved_epoch != 0
    new_epoch = owner.last_epoch + 1
    owner.last_epoch = new_epoch
    if active is not None:
        active.retired_at = now
        active.retire_reason = 'replaced'
    access_token = daemon_domain.new_secret()
    credential_expires_at = now + timedelta(days=DEVICE_CREDENTIAL_TTL_DAYS)
    registration = user_model.DaemonRegistration(
        owner_id=owner_id,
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
    )
    daemon_crud.insert_registration(db, registration)
    pairing.state = 'completed'
    pairing.exchanged_at = now
    pairing.epoch = new_epoch
    pairing.fail_reason = None
    await db.flush()
    role = await accounts_service.find_human_role(db, owner_id)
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


async def lock_control_credential(
    db: AsyncSession,
    *,
    token: object,
    device_id: str,
    device_epoch: int,
) -> daemon_domain.LockedControlCredential | daemon_domain.Refusal | None:
    digest = _credential_digest(token)
    if digest is None:
        return None
    found = await daemon_crud.find_registration_by_credential_hash(db, digest)
    if found is None:
        return None
    await accounts_service.lock_accounts(db, [found.owner_id])
    owner = await daemon_crud.read_owner(db, found.owner_id, lock=True)
    registration = await daemon_crud.find_registration_by_credential_hash(db, digest, lock=True)
    if owner is None or registration is None:
        return None
    now = now_utc()
    if now >= registration.credential_expires_at:
        return daemon_domain.Refusal('auth_expired')
    if registration.retired_at is not None:
        return daemon_domain.Refusal('stale_epoch')
    if registration.device_id != device_id or registration.epoch != device_epoch:
        return daemon_domain.Refusal('stale_epoch')
    return daemon_domain.LockedControlCredential(
        owner_id=registration.owner_id,
        epoch=registration.epoch,
        device_id=registration.device_id,
        now=now,
    )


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
) -> daemon_domain.SessionSnapshot:
    registration = await daemon_crud.read_registration(db, credential.owner_id, credential.epoch, lock=True)
    if registration is None:
        raise ContractFailureError('INTERNAL')
    registration.update_reason = None if compatible else 'capability'
    if compatible and registration.first_hello_at is None:
        registration.first_hello_at = now
    row = await daemon_crud.read_session(db, credential.owner_id, credential.epoch, lock=True)
    if row is None:
        row = user_model.DaemonSession(
            owner_id=credential.owner_id,
            epoch=credential.epoch,
            session_id=session_id,
            daemon_version=daemon_version,
            capabilities=list(capabilities),
            compatible=compatible,
            started_at=now,
            closed_at=None,
        )
        daemon_crud.insert_session(db, row)
    else:
        row.session_id = session_id
        row.daemon_version = daemon_version
        row.capabilities = list(capabilities)
        row.compatible = compatible
        row.started_at = now
        row.closed_at = None
    await db.flush()
    return daemon_domain.SessionSnapshot(
        session_id=row.session_id,
        daemon_version=row.daemon_version,
        capabilities=tuple(row.capabilities),
        compatible=row.compatible,
        started_at=row.started_at,
        closed_at=row.closed_at,
    )


async def read_control_session(db: AsyncSession, owner_id: UUID, epoch: int) -> daemon_domain.SessionSnapshot | None:
    row = await daemon_crud.read_session(db, owner_id, epoch)
    if row is None:
        return None
    return daemon_domain.SessionSnapshot(
        session_id=row.session_id,
        daemon_version=row.daemon_version,
        capabilities=tuple(row.capabilities),
        compatible=row.compatible,
        started_at=row.started_at,
        closed_at=row.closed_at,
    )
