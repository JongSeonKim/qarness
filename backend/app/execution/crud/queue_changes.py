from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession

_KEY = 'changed_queue_owners'


def note(db: AsyncSession, owner_id: UUID) -> None:
    db.info.setdefault(_KEY, set()).add(owner_id)


def take(db: AsyncSession) -> set[UUID]:
    return db.info.pop(_KEY, set())
