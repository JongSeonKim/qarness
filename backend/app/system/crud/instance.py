from typing import TYPE_CHECKING

from sqlalchemy import select, text

from backend.app.system.model import Instance

if TYPE_CHECKING:
    from backend.database import AsyncSession
    from backend.database.query import Predicate


async def read_instance_id(db: AsyncSession, *, lock: bool = False) -> str | None:
    stmt = select(Instance.instance_id).where(Instance.singleton.is_(True))
    return await db.scalar(stmt.with_for_update() if lock else stmt)


async def read_instance_with_check(db: AsyncSession, check: Predicate) -> tuple[str | None, bool]:
    stmt = select(Instance.instance_id, check).where(Instance.singleton.is_(True))
    row = (await db.execute(stmt)).one_or_none()
    return (row[0], row[1]) if row is not None else (None, False)


async def read_schema_revisions(db: AsyncSession) -> list[str]:
    return list(await db.scalars(text('SELECT version_num FROM alembic_version')))


async def read_postgres_version_number(db: AsyncSession) -> int:
    return int(await db.scalar(text("SELECT current_setting('server_version_num')")) or 0)
