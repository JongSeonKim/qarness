"""The review every verdict brings with it, recorded in the transaction of the verdict.

No review is assigned to a PC yet, so each one is over as soon as it is recorded: held, with no work queued for it.
"""

from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.review.crud import attempts as attempts_crud

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def ensure_initial_review(
    db: AsyncSession, run_id: UUID, requester_id: UUID, seal_hash: bytes, *, now: datetime
) -> None:
    """Record the run's first review once; repeating it changes nothing."""
    await attempts_crud.insert_initial(
        db, uuid4(), run_id, requester_id, seal_hash, state='ended', end_reason='review_held', at=now
    )
