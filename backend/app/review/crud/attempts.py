from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from backend.app.review.model.attempts import ReviewAttempt

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def insert_initial(
    db: AsyncSession,
    attempt_id: UUID,
    run_id: UUID,
    requester_id: UUID,
    seal_hash: bytes,
    *,
    state: str,
    end_reason: str,
    at: datetime,
) -> None:
    """Add the run's first review unless it has one."""
    await db.execute(
        insert(ReviewAttempt)
        .values(
            id=attempt_id,
            run_id=run_id,
            requester_id=requester_id,
            seal_hash=seal_hash,
            initial=True,
            state=state,
            end_reason=end_reason,
            created_at=at,
            ended_at=at,
        )
        .on_conflict_do_nothing(index_elements=['run_id'], index_where=text('initial'))
    )
