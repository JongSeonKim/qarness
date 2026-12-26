from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

from backend.app.user import model as user_model
from backend.app.user.crud import daemon as daemon_crud
from backend.app.user.domain import daemon as daemon_domain
from backend.app.user.service import accounts as accounts_service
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
    from collections.abc import Collection
    from uuid import UUID

    from backend.app.user.model import (
        DaemonObservation,
        DaemonRegistration,
        DaemonSession,
    )
    from backend.database import AsyncSession

from backend.app.user.domain.daemon import CurrentDevice as CurrentDevice
from backend.app.user.domain.daemon import DeviceRecord as DeviceRecord
from backend.app.user.domain.daemon import EnvironmentFacts as EnvironmentFacts
from backend.app.user.domain.daemon import Link as Link
from backend.app.user.domain.daemon import ProviderSetting as ProviderSetting
from backend.app.user.service.accounts import ProfileRecord as ProfileRecord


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


async def read_environment_facts(
    db: AsyncSession, owner_id: UUID, *, now: datetime, read_snapshot: bool = False
) -> daemon_domain.EnvironmentFacts:
    """Collect what the owner's environment screens are judged from, with the connection computed at ``now``."""
    if read_snapshot:
        snapshot = await daemon_crud.read_environment_snapshot(db, owner_id)
        if snapshot is None:
            raise ContractFailureError('UNAVAILABLE')
        owner, registrations, session, observation = snapshot
    else:
        owner = await daemon_crud.read_owner(db, owner_id)
        if owner is None:
            raise ContractFailureError('UNAVAILABLE')
        registrations = await daemon_crud.list_registrations(db, owner_id)
        session = observation = None
        if registrations:
            session = await daemon_crud.read_session(db, owner_id, registrations[0].epoch)
            observation = await daemon_crud.read_observation(db, owner_id, registrations[0].epoch)
    return daemon_domain.EnvironmentFacts(
        last_epoch=owner.last_epoch,
        view_version=owner.view_version,
        setup_completed_at=owner.setup_completed_at,
        device=await _current_device(db, registrations[0], session, observation, now) if registrations else None,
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
        announced_connection=owner.announced_connection,
        announced_session_id=owner.announced_session_id,
    )


async def _current_device(
    db: AsyncSession,
    registration: DaemonRegistration,
    session: DaemonSession | None,
    observation: DaemonObservation | None,
    now: datetime,
) -> daemon_domain.CurrentDevice:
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


async def mark_registered_views_due(db: AsyncSession, now: datetime) -> None:
    """Have the next check look at every owner with a live registration."""
    await daemon_crud.mark_registered_views_due(db, now)


async def list_due_owners(db: AsyncSession, now: datetime) -> list[UUID]:
    return await daemon_crud.list_due_owners(db, now)


async def lock_view_if_free(db: AsyncSession, owner_id: UUID) -> bool:
    """Take the daemon owner lock without waiting for whoever holds it."""
    return await daemon_crud.lock_owner_if_free(db, owner_id)
