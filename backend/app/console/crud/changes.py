from typing import TYPE_CHECKING

from sqlalchemy.dialects.postgresql import insert

from backend.app.console.model.changes import Change, StreamHead

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def _next_seq(db: AsyncSession, scope: str, key: UUID) -> int:
    seq = await db.scalar(
        insert(StreamHead)
        .values(scope=scope, id=key, seq=1)
        .on_conflict_do_update(index_elements=['scope', 'id'], set_={'seq': StreamHead.seq + 1})
        .returning(StreamHead.seq)
    )
    assert seq is not None
    return seq


async def record_daemon_change(
    db: AsyncSession, user_id: UUID, kind: str, generation: int, version: int, now: datetime
) -> None:
    seq = await _next_seq(db, 'self', user_id)
    db.add(
        Change(
            scope='self',
            id=user_id,
            seq=seq,
            type=kind,
            entity_id=user_id,
            version=version,
            generation=generation,
            at=now,
        )
    )


async def record_run_added(
    db: AsyncSession, project_id: UUID, round_id: UUID, round_version: int, run_id: UUID, now: datetime
) -> None:
    """Signal one new attempt: the run at its first version, then the round it changed."""
    for kind, entity, version in (('run.changed', run_id, 1), ('round.changed', round_id, round_version)):
        seq = await _next_seq(db, 'project', project_id)
        db.add(Change(scope='project', id=project_id, seq=seq, type=kind, entity_id=entity, version=version, at=now))


async def record_changes(
    db: AsyncSession,
    rounds: list[tuple[UUID, UUID, int]],
    users: set[UUID],
    now: datetime,
    *,
    runs: Sequence[tuple[UUID, UUID, int]] = (),
) -> None:
    """Signal what reads differently; ``rounds`` and ``runs`` hold each one's project, ID and new version."""
    # Acquire stream rows in project, then user ID order.
    shared = [(*item, 'round.changed') for item in rounds] + [(*item, 'run.changed') for item in runs]
    events = [('project', project, key, version, kind) for project, key, version, kind in sorted(shared)]
    events.extend(('self', user, user, 0, 'inbox.changed') for user in sorted(users))
    for scope, key, entity, version, kind in events:
        seq = await _next_seq(db, scope, key)
        db.add(
            Change(
                scope=scope,
                id=key,
                seq=seq,
                type=kind,
                entity_id=entity,
                version=seq if scope == 'self' else version,
                at=now,
            )
        )
