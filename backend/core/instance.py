from typing import TYPE_CHECKING

from backend.app.system.service import instance
from backend.core.conf import settings

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def matches_instance(db: AsyncSession, *, lock: bool = False) -> bool:
    return await instance.read_instance_id(db, lock=lock) == settings.INSTANCE_ID
