from typing import TYPE_CHECKING, Literal

from backend.app.system.service import instance
from backend.core.conf import settings

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def instance_mismatch(
    db: AsyncSession, *, lock: bool = False
) -> Literal['missing_instance', 'instance_id_mismatch'] | None:
    instance_id = await instance.read_instance_id(db, lock=lock)
    if instance_id is None:
        return 'missing_instance'
    if instance_id != settings.INSTANCE_ID:
        return 'instance_id_mismatch'
    return None
