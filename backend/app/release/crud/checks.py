from typing import TYPE_CHECKING

from sqlalchemy.dialects.postgresql import insert

from backend.app.release.model import ReleaseCheck

if TYPE_CHECKING:
    from backend.app.release.domain.checks import RejectionRecord
    from backend.database import AsyncSession


async def insert_rejection(db: AsyncSession, row: RejectionRecord) -> bool:
    stmt = (
        insert(ReleaseCheck)
        .values(
            request_id=row.request_id,
            kind=row.kind,
            target=row.target,
            window_start=row.window_start,
            window_end=row.window_end,
            phase=row.phase,
            checked_at=row.checked_at,
            count=row.count,
        )
        .on_conflict_do_nothing(
            index_elements=[
                ReleaseCheck.kind,
                ReleaseCheck.target,
                ReleaseCheck.window_start,
                ReleaseCheck.phase,
            ]
        )
        .returning(ReleaseCheck.request_id)
    )
    return await db.scalar(stmt) is not None
