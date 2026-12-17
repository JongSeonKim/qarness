from typing import TYPE_CHECKING

from sqlalchemy import select

from backend.app.system.model import Audit

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def has_admin_creation(db: AsyncSession) -> bool:
    creation = select(Audit.id).where(Audit.event == 'first_admin_created', Audit.outcome == 'success')
    return bool(await db.scalar(select(creation.exists())))


def insert_event(db: AsyncSession, audit: Audit) -> None:
    db.add(audit)
