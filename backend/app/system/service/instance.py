from typing import TYPE_CHECKING

from backend.app.system.crud import instance as instance_crud

if TYPE_CHECKING:
    from backend.database import AsyncSession
    from backend.database.query import Predicate


async def read_instance_id(db: AsyncSession, *, lock: bool = False) -> str | None:
    return await instance_crud.read_instance_id(db, lock=lock)


async def read_instance_with_check(db: AsyncSession, check: Predicate) -> tuple[str | None, bool]:
    """Evaluate a caller's condition in the same statement as the instance read."""
    return await instance_crud.read_instance_with_check(db, check)
