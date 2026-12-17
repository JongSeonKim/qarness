from typing import TYPE_CHECKING

from sqlalchemy.dialects.postgresql import insert

from backend.app.release.model import ReleaseCheck

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def insert_rejection(db: AsyncSession, row: ReleaseCheck) -> bool:
    stmt = (
        insert(ReleaseCheck)
        .values(request_id=row.request_id, checked_at=row.checked_at, kind=row.kind)
        .on_conflict_do_nothing(index_elements=[ReleaseCheck.request_id, ReleaseCheck.kind])
        .returning(ReleaseCheck.request_id)
    )
    return await db.scalar(stmt) is not None
