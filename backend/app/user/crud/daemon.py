from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.dialects.postgresql import distinct_on

from backend.app.user.model import (
    DaemonObservation,
    DaemonOwner,
    DaemonPairing,
    DaemonRegistration,
    DaemonSession,
    LoginFailure,
    ProviderPolicy,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy import Row, Select

    from backend.database import AsyncSession


def _lock[T](query: Select[T]) -> Select[T]:
    return query.with_for_update().execution_options(populate_existing=True)


async def read_owner(db: AsyncSession, owner_id: UUID, *, lock: bool = False) -> DaemonOwner | None:
    query = select(DaemonOwner).where(DaemonOwner.owner_id == owner_id)
    return await db.scalar(_lock(query) if lock else query)


async def find_pairing(db: AsyncSession, pairing_id: UUID, *, lock: bool = False) -> DaemonPairing | None:
    query = select(DaemonPairing).where(DaemonPairing.id == pairing_id)
    return await db.scalar(_lock(query) if lock else query)


async def find_pairing_by_code_hash(db: AsyncSession, code_hash: bytes, *, lock: bool = False) -> DaemonPairing | None:
    query = select(DaemonPairing).where(DaemonPairing.code_hash == code_hash)
    return await db.scalar(_lock(query) if lock else query)


async def find_pairing_by_device_code_hash(
    db: AsyncSession, device_code_hash: bytes, *, lock: bool = False
) -> DaemonPairing | None:
    query = select(DaemonPairing).where(DaemonPairing.device_code_hash == device_code_hash)
    return await db.scalar(_lock(query) if lock else query)


async def find_pairing_by_user_code_hash(
    db: AsyncSession, user_code_hash: bytes, *, lock: bool = False
) -> DaemonPairing | None:
    query = select(DaemonPairing).where(DaemonPairing.user_code_hash == user_code_hash)
    return await db.scalar(_lock(query) if lock else query)


def insert_pairing(db: AsyncSession, pairing: DaemonPairing) -> None:
    db.add(pairing)


async def lock_owner_pairings(
    db: AsyncSession, owner_id: UUID, *, states: tuple[str, ...], intents: tuple[str, ...], now: datetime
) -> list[DaemonPairing]:
    query = (
        select(DaemonPairing)
        .where(
            DaemonPairing.owner_id == owner_id,
            DaemonPairing.state.in_(states),
            DaemonPairing.intent.in_(intents),
            # A purge only locks rows past their deadline, so this never waits for one.
            DaemonPairing.expires_at > now,
        )
        .order_by(DaemonPairing.id)
    )
    return list(await db.scalars(_lock(query)))


async def purge_expired_pairings(db: AsyncSession, cutoff: datetime) -> None:
    expired = select(DaemonPairing.id).where(DaemonPairing.expires_at < cutoff).with_for_update(skip_locked=True)
    await db.execute(delete(DaemonPairing).where(DaemonPairing.id.in_(expired)))


async def read_active_registration(
    db: AsyncSession, owner_id: UUID, *, lock: bool = False
) -> DaemonRegistration | None:
    query = select(DaemonRegistration).where(
        DaemonRegistration.owner_id == owner_id, DaemonRegistration.retired_at.is_(None)
    )
    return await db.scalar(_lock(query) if lock else query)


async def read_latest_registration(
    db: AsyncSession, owner_id: UUID, *, lock: bool = False
) -> DaemonRegistration | None:
    query = (
        select(DaemonRegistration)
        .where(DaemonRegistration.owner_id == owner_id)
        .order_by(DaemonRegistration.epoch.desc())
        .limit(1)
    )
    return await db.scalar(_lock(query) if lock else query)


async def read_registration(
    db: AsyncSession, owner_id: UUID, epoch: int, *, lock: bool = False
) -> DaemonRegistration | None:
    query = select(DaemonRegistration).where(DaemonRegistration.owner_id == owner_id, DaemonRegistration.epoch == epoch)
    return await db.scalar(_lock(query) if lock else query)


async def find_registration_by_credential_hash(
    db: AsyncSession, credential_hash: bytes, *, lock: bool = False
) -> DaemonRegistration | None:
    query = select(DaemonRegistration).where(DaemonRegistration.credential_hash == credential_hash)
    return await db.scalar(_lock(query) if lock else query)


def insert_registration(db: AsyncSession, registration: DaemonRegistration) -> None:
    db.add(registration)


async def read_session(db: AsyncSession, owner_id: UUID, epoch: int, *, lock: bool = False) -> DaemonSession | None:
    query = select(DaemonSession).where(DaemonSession.owner_id == owner_id, DaemonSession.epoch == epoch)
    return await db.scalar(_lock(query) if lock else query)


def insert_session(db: AsyncSession, session: DaemonSession) -> None:
    db.add(session)


async def read_observation(
    db: AsyncSession, owner_id: UUID, epoch: int, *, lock: bool = False
) -> DaemonObservation | None:
    query = select(DaemonObservation).where(DaemonObservation.owner_id == owner_id, DaemonObservation.epoch == epoch)
    return await db.scalar(_lock(query) if lock else query)


def insert_observation(db: AsyncSession, observation: DaemonObservation) -> None:
    db.add(observation)


async def reset_heartbeat_sequence(db: AsyncSession, owner_id: UUID, epoch: int) -> None:
    await db.execute(
        update(DaemonObservation)
        .where(DaemonObservation.owner_id == owner_id, DaemonObservation.epoch == epoch)
        .values(heartbeat_seq=0)
    )


async def list_registrations(db: AsyncSession, owner_id: UUID) -> list[DaemonRegistration]:
    return list(
        await db.scalars(
            select(DaemonRegistration)
            .where(DaemonRegistration.owner_id == owner_id)
            .order_by(DaemonRegistration.epoch.desc())
        )
    )


async def read_environment_snapshot(
    db: AsyncSession, owner_id: UUID
) -> tuple[DaemonOwner, list[DaemonRegistration], DaemonSession | None, DaemonObservation | None] | None:
    """Keep the full registration history but load live state only for the latest generation."""
    query = (
        select(DaemonOwner, DaemonRegistration, DaemonSession, DaemonObservation)
        .select_from(DaemonOwner)
        .outerjoin(DaemonRegistration, DaemonRegistration.owner_id == DaemonOwner.owner_id)
        .outerjoin(
            DaemonSession,
            and_(
                DaemonRegistration.epoch == DaemonOwner.last_epoch,
                DaemonSession.owner_id == DaemonRegistration.owner_id,
                DaemonSession.epoch == DaemonRegistration.epoch,
            ),
        )
        .outerjoin(
            DaemonObservation,
            and_(
                DaemonRegistration.epoch == DaemonOwner.last_epoch,
                DaemonObservation.owner_id == DaemonRegistration.owner_id,
                DaemonObservation.epoch == DaemonRegistration.epoch,
            ),
        )
        .where(DaemonOwner.owner_id == owner_id)
        .order_by(DaemonRegistration.epoch.desc())
    )
    rows = (await db.execute(query)).all()
    if not rows:
        return None
    owner, _, session, observation = rows[0]
    registrations = [registration for _, registration, _, _ in rows if registration is not None]
    return owner, registrations, session, observation


async def list_wake_sessions(db: AsyncSession, owner_ids: Collection[UUID]) -> Sequence[Row[UUID, int, str]]:
    """The owner, generation and session of each owner's current PC whose session negotiated wake notices.

    Current is the latest registration, unless it has been retired.
    """
    latest = (
        select(DaemonRegistration.owner_id, DaemonRegistration.epoch, DaemonRegistration.retired_at)
        .where(DaemonRegistration.owner_id.in_(owner_ids))
        .ext(distinct_on(DaemonRegistration.owner_id))
        .order_by(DaemonRegistration.owner_id, DaemonRegistration.epoch.desc())
        .subquery()
    )
    return (
        await db.execute(
            select(latest.c.owner_id, latest.c.epoch, DaemonSession.session_id)
            .join(
                DaemonSession,
                and_(DaemonSession.owner_id == latest.c.owner_id, DaemonSession.epoch == latest.c.epoch),
            )
            .where(latest.c.retired_at.is_(None), DaemonSession.capabilities.contains(['wake']))
            .order_by(latest.c.owner_id)
        )
    ).all()


async def list_links(db: AsyncSession, owner_ids: Collection[UUID]) -> Sequence[Row]:
    """What each owner's current registration says about its connection, one row for each owner who has one."""
    return (
        await db.execute(
            select(
                DaemonRegistration.owner_id,
                DaemonRegistration.retired_at,
                DaemonRegistration.update_reason,
                DaemonRegistration.credential_expires_at,
                DaemonRegistration.approved_at,
                DaemonRegistration.first_hello_at,
                DaemonSession.started_at,
                DaemonSession.closed_at,
                DaemonObservation.last_seen_at,
            )
            .join(
                DaemonOwner,
                and_(
                    DaemonOwner.owner_id == DaemonRegistration.owner_id,
                    DaemonOwner.last_epoch == DaemonRegistration.epoch,
                ),
            )
            .outerjoin(
                DaemonSession,
                and_(
                    DaemonSession.owner_id == DaemonRegistration.owner_id,
                    DaemonSession.epoch == DaemonRegistration.epoch,
                ),
            )
            .outerjoin(
                DaemonObservation,
                and_(
                    DaemonObservation.owner_id == DaemonRegistration.owner_id,
                    DaemonObservation.epoch == DaemonRegistration.epoch,
                ),
            )
            .where(DaemonOwner.owner_id.in_(owner_ids))
        )
    ).all()


async def read_last_exchange(db: AsyncSession, owner_id: UUID, epoch: int) -> DaemonPairing | None:
    return await db.scalar(
        select(DaemonPairing)
        .where(DaemonPairing.owner_id == owner_id, DaemonPairing.epoch == epoch, DaemonPairing.state == 'completed')
        .order_by(DaemonPairing.exchanged_at.desc())
        .limit(1)
    )


async def list_provider_policies(db: AsyncSession, owner_id: UUID) -> list[ProviderPolicy]:
    return list(await db.scalars(select(ProviderPolicy).where(ProviderPolicy.owner_id == owner_id)))


async def read_provider_policy(
    db: AsyncSession, owner_id: UUID, provider: str, *, lock: bool = False
) -> ProviderPolicy | None:
    query = select(ProviderPolicy).where(ProviderPolicy.owner_id == owner_id, ProviderPolicy.provider == provider)
    return await db.scalar(_lock(query) if lock else query)


def insert_provider_policy(db: AsyncSession, policy: ProviderPolicy) -> None:
    db.add(policy)


async def mark_registered_views_due(db: AsyncSession, now: datetime) -> None:
    registered = select(DaemonRegistration.owner_id).where(DaemonRegistration.retired_at.is_(None))
    await db.execute(update(DaemonOwner).where(DaemonOwner.owner_id.in_(registered)).values(view_due_at=now))


async def list_due_owners(db: AsyncSession, now: datetime) -> list[UUID]:
    return list(await db.scalars(select(DaemonOwner.owner_id).where(DaemonOwner.view_due_at <= now)))


async def lock_owner_if_free(db: AsyncSession, owner_id: UUID) -> bool:
    query = select(DaemonOwner).where(DaemonOwner.owner_id == owner_id).with_for_update(skip_locked=True)
    return await db.scalar(query.execution_options(populate_existing=True)) is not None


async def lock_rate_key(db: AsyncSession, key: int) -> None:
    await db.execute(select(func.pg_advisory_xact_lock(key)))


async def rate_window(db: AsyncSession, *, marker: str, ip_key: str, cutoff: datetime) -> tuple[int, datetime | None]:
    condition = (
        LoginFailure.email_key == marker,
        LoginFailure.ip_key == ip_key,
        LoginFailure.at > cutoff,
    )
    count = int(await db.scalar(select(func.count()).select_from(LoginFailure).where(*condition)) or 0)
    oldest = await db.scalar(select(LoginFailure.at).where(*condition).order_by(LoginFailure.at).limit(1))
    return count, oldest


async def record_rate_event(db: AsyncSession, *, marker: str, ip_key: str, now: datetime, cutoff: datetime) -> None:
    await db.execute(delete(LoginFailure).where(LoginFailure.email_key == marker, LoginFailure.at <= cutoff))
    db.add(LoginFailure(id=uuid4(), email_key=marker, ip_key=ip_key, at=now))
