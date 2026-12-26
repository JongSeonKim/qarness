from dataclasses import asdict
from datetime import UTC, datetime
from itertools import starmap
from typing import TYPE_CHECKING

from backend.app.user import model as user_model
from backend.app.user.crud import daemon as daemon_crud
from backend.app.user.domain import daemon as daemon_domain
from backend.app.user.service import accounts as accounts_service
from backend.common.control_connections import WakeTarget
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from collections.abc import Collection
    from uuid import UUID

    from backend.app.user.model import (
        DaemonObservation,
        DaemonRegistration,
    )
    from backend.common.daemon_report import (
        HeartbeatReport,
    )
    from backend.database import AsyncSession

from backend.app.user.domain.daemon import ControlCredential as ControlCredential
from backend.app.user.domain.daemon import HeartbeatReceipt as HeartbeatReceipt
from backend.app.user.domain.daemon import LockedControlCredential as LockedControlCredential
from backend.app.user.domain.daemon import ReceivedReport as ReceivedReport
from backend.app.user.domain.daemon import SessionSnapshot as SessionSnapshot
from backend.app.user.service.daemon_view import _stored_report


def now_utc() -> datetime:
    return datetime.now(UTC)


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


async def find_wake_sessions(db: AsyncSession, owner_ids: Collection[UUID]) -> list[WakeTarget]:
    """The current PC sessions of those owners that negotiated wake notices."""
    return list(starmap(WakeTarget, await daemon_crud.list_wake_sessions(db, owner_ids)))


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
    replaced = None
    if verdict == 'adopt':
        if row is not None:
            replaced = daemon_domain.ReceivedReport(_stored_report(row), row.last_seen_at)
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
        replaced=replaced,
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
