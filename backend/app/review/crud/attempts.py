from typing import TYPE_CHECKING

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
    case_id: UUID,
    round_id: UUID,
    requester_id: UUID,
    seal_hash: bytes,
    *,
    state: str,
    end_reason: str,
    at: datetime,
) -> None:
    await db.execute(
        insert(ReviewAttempt)
        .values(
            id=attempt_id,
            run_id=run_id,
            case_id=case_id,
            round_id=round_id,
            requester_id=requester_id,
            seal_hash=seal_hash,
            no=1,
            state=state,
            end_reason=end_reason,
            created_at=at,
            ended_at=at,
        )
        .on_conflict_do_nothing(index_elements=['run_id', 'no'])
    )
