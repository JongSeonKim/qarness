from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import select, text

from backend.app.system.model import Audit, Installation

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def read_installation(db: AsyncSession, *, lock: bool = False) -> str | None:
    stmt = select(Installation.instance_id).where(Installation.singleton.is_(True))
    return await db.scalar(stmt.with_for_update() if lock else stmt)


async def has_baseline(db: AsyncSession) -> bool:
    # E05 freezes 0001 at first production deployment; prek requires it to be the sole revision until then.
    return (await db.scalars(text('SELECT version_num FROM alembic_version'))).all() == ['0001']


async def has_admin_creation(db: AsyncSession) -> bool:
    creation = select(Audit.id).where(Audit.event == 'first_admin_created', Audit.outcome == 'success')
    return bool(await db.scalar(select(creation.exists())))


def record_admin_creation(db: AsyncSession, account_id: UUID) -> None:
    db.add(
        Audit(
            id=uuid4(),
            event='first_admin_created',
            source='server_cli',
            subject_type='user',
            subject_id=account_id,
            request_id=uuid4(),
            outcome='success',
        )
    )
