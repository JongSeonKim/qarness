from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.app.review.model.attempts import ReviewAttempt, ReviewEvidence

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def attempt_state(db: AsyncSession, attempt_id: UUID) -> str | None:
    return await db.scalar(select(ReviewAttempt.state).where(ReviewAttempt.id == attempt_id))


async def insert_sent_evidence(
    db: AsyncSession, attempt_id: UUID, evidence_id: UUID, run_id: UUID, *, sent_at: datetime
) -> None:
    await db.execute(
        insert(ReviewEvidence)
        .values(review_attempt_id=attempt_id, evidence_id=evidence_id, run_id=run_id, sent_at=sent_at)
        .on_conflict_do_nothing(index_elements=['review_attempt_id', 'evidence_id'])
    )
