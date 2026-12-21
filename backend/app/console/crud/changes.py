from typing import TYPE_CHECKING

from sqlalchemy.dialects.postgresql import insert

from backend.app.console.model.changes import Change, StreamHead

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def record_changes(
    db: AsyncSession, rounds: list[tuple[UUID, UUID, int]], users: set[UUID], now: datetime
) -> None:
    # Acquire stream rows in project, then user ID order.
    events = [('project', project, key, version) for project, key, version in sorted(rounds)]
    events.extend(('self', user, user, 0) for user in sorted(users))
    for scope, key, entity, version in events:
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
                entity_id=entity,
                version=seq if personal else version,
                at=now,
            )
        )
