from typing import TYPE_CHECKING

from sqlalchemy.dialects.postgresql import insert

from backend.app.console.model.changes import Change, StreamHead

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def record_creation(db: AsyncSession, project_id: UUID, round_id: UUID, users: list[UUID], now: datetime) -> None:
    # Acquire stream rows in project, then user ID order.
    for scope, key in [('project', project_id), *(('self', user) for user in sorted(users))]:
        seq = await db.scalar(
            insert(StreamHead)
            .values(scope=scope, id=key, seq=1)
            .on_conflict_do_update(index_elements=['scope', 'id'], set_={'seq': StreamHead.seq + 1})
            .returning(StreamHead.seq)
        )
        personal = scope == 'self'
        db.add(
            Change(
                scope=scope,
                id=key,
                seq=seq,
                type='inbox.changed' if personal else 'round.changed',
                entity_id=key if personal else round_id,
                version=seq if personal else 1,
                at=now,
            )
        )
