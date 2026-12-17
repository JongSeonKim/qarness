from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.system.crud import audit
from backend.app.system.model import Audit

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


def record_account_event(
    db: AsyncSession,
    *,
    request_id: UUID,
    event: str,
    source: str,
    actor_id: UUID | None = None,
    subject_id: UUID | None = None,
    reason_code: str | None = None,
    outcome: str = 'success',
) -> None:
    audit.insert_event(
        db,
        Audit(
            id=uuid4(),
            event=event,
            source=source,
            actor_id=actor_id,
            subject_type='user',
            subject_id=subject_id,
            request_id=request_id,
            outcome=outcome,
            reason_code=reason_code,
        ),
    )
