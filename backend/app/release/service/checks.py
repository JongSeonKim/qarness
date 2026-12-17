from typing import TYPE_CHECKING, Literal

from backend.app.release import model as release_model
from backend.app.release.crud import checks as checks_crud

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession

type RejectionKind = Literal['legacy_cookie', 'author_credential', 'database_instance', 'evidence_bucket']


async def record_rejection(db: AsyncSession, *, kind: RejectionKind, request_id: UUID, at: datetime) -> bool:
    return await checks_crud.insert_rejection(
        db, release_model.ReleaseCheck(request_id=request_id, kind=kind, checked_at=at)
    )
