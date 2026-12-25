from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

from sqlalchemy import and_, delete, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert

from backend.app.console.model.changes import Change, StreamHead

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from datetime import datetime
    from uuid import UUID

    from backend.app.console.domain.stream import ScopeName
    from backend.database import AsyncSession

# A stream scope and the account or project it belongs to.
type Scope = tuple[ScopeName, UUID]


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


@dataclass(frozen=True, slots=True)
class ChangeRow:
    scope: ScopeName
    id: UUID
    seq: int
    type: str
    entity_id: UUID
    version: int
    generation: int | None
    impact: Literal['summary', 'detail'] | None
    at: datetime


async def read_heads(db: AsyncSession, scopes: Collection[Scope]) -> dict[Scope, int]:
    """The last sequence number of each scope, zero where nothing was ever recorded."""
    rows = await db.execute(
        select(StreamHead.scope, StreamHead.id, StreamHead.seq).where(
            tuple_(StreamHead.scope, StreamHead.id).in_(list(scopes))
        )
    )
    found: dict[Scope, int] = dict.fromkeys(scopes, 0)
    found.update({(cast('ScopeName', scope), key): seq for scope, key, seq in rows})
    return found


async def read_changes(db: AsyncSession, after: Mapping[Scope, int]) -> list[ChangeRow]:
    """The changes of each scope following its position, in sequence order within a scope."""
    ranges = [and_(Change.scope == scope, Change.id == key, Change.seq > seq) for (scope, key), seq in after.items()]
    rows = await db.scalars(select(Change).where(or_(*ranges)).order_by(Change.scope, Change.id, Change.seq))
    return [
        ChangeRow(
            cast('ScopeName', row.scope),
            row.id,
            row.seq,
            row.type,
            row.entity_id,
            row.version,
            row.generation,
            cast("Literal['summary', 'detail'] | None", row.impact),
            row.at,
        )
        for row in rows
    ]


async def oldest_after(db: AsyncSession, scope: Scope, seq: int) -> int | None:
    return await db.scalar(
        select(func.min(Change.seq)).where(Change.scope == scope[0], Change.id == scope[1], Change.seq > seq)
    )


async def delete_recorded_before(db: AsyncSession, before: datetime) -> None:
    await db.execute(delete(Change).where(Change.at < before))
