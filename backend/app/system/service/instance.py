from typing import TYPE_CHECKING

from backend.app.system.crud import instance as instance_crud

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def read_instance_id(db: AsyncSession, *, lock: bool = False) -> str | None:
    return await instance_crud.read_instance_id(db, lock=lock)
