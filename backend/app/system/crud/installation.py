from typing import TYPE_CHECKING

from sqlalchemy import select, text

from backend.app.system.model import Installation

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def read_instance_id(db: AsyncSession, *, lock: bool = False) -> str | None:
    stmt = select(Installation.instance_id).where(Installation.singleton.is_(True))
    return await db.scalar(stmt.with_for_update() if lock else stmt)


async def read_schema_revisions(db: AsyncSession) -> list[str]:
    return list(await db.scalars(text('SELECT version_num FROM alembic_version')))


async def read_postgres_version_number(db: AsyncSession) -> int:
    return int(await db.scalar(text("SELECT current_setting('server_version_num')")) or 0)
