from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from backend.app.system.crud import audit, installation
from backend.app.system.model import Audit

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def read_installation(db: AsyncSession, *, lock: bool = False) -> str | None:
    return await installation.read_instance_id(db, lock=lock)


async def has_baseline(db: AsyncSession) -> bool:
    # E05 freezes 0001 at first production deployment; prek requires it to be the sole revision until then.
    return await installation.read_schema_revisions(db) == ['0001']


async def has_admin_creation(db: AsyncSession) -> bool:
    return await audit.has_admin_creation(db)


def record_admin_creation(db: AsyncSession, account_id: UUID) -> None:
    audit.insert_event(
        db,
        Audit(
            id=uuid4(),
            event='first_admin_created',
            source='server_cli',
            subject_type='user',
            subject_id=account_id,
            request_id=uuid4(),
            outcome='success',
        ),
    )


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
    db.add(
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
        )
    )
