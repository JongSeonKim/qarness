from typing import TYPE_CHECKING, Literal

from backend.app.release.crud import checks
from backend.app.release.model import ReleaseCheck

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession

type RejectionKind = Literal['legacy_cookie', 'author_credential', 'database_instance', 'evidence_bucket']


async def record_rejection(db: AsyncSession, *, kind: RejectionKind, request_id: UUID, at: datetime) -> bool:
    return await checks.insert_rejection(db, ReleaseCheck(request_id=request_id, kind=kind, checked_at=at))
