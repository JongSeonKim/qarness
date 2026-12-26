# Reviews end immediately as held because no PC can run them yet.

from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.review.crud import attempts as attempts_crud

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def ensure_initial_review(
    db: AsyncSession,
    run_id: UUID,
    case_id: UUID,
    round_id: UUID,
    requester_id: UUID,
    seal_hash: bytes,
    *,
    now: datetime,
) -> None:
    await attempts_crud.insert_initial(
        db,
        uuid4(),
        run_id,
        case_id,
        round_id,
        requester_id,
        seal_hash,
        state='ended',
        end_reason='review_held',
        at=now,
    )
