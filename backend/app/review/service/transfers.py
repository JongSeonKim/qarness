from typing import TYPE_CHECKING

from backend.app.review.crud import transfers as transfers_crud

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def attempt_open(db: AsyncSession, attempt_id: UUID) -> bool:
    return await transfers_crud.attempt_state(db, attempt_id) in ('waiting', 'running')


async def record_sent(
    db: AsyncSession, attempt_id: UUID, evidence_id: UUID, run_id: UUID, *, sent_at: datetime
) -> None:
    # The first transfer keeps its time when the PC asks for the last chunk again.
    await transfers_crud.insert_sent_evidence(db, attempt_id, evidence_id, run_id, sent_at=sent_at)
