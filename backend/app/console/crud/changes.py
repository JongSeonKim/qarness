from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

from sqlalchemy import (
    BigInteger,
    Integer,
    Text,
    Uuid,
    and_,
    column,
    delete,
    func,
    literal,
    or_,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import ARRAY, insert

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


async def record_view_changes(
    db: AsyncSession,
    user_id: UUID,
    now: datetime,
    *,
    daemon: tuple[str, int, int] | None = None,
    workload: bool = False,
    rounds: Sequence[tuple[UUID, UUID, int]] = (),
    runs: Sequence[tuple[UUID, UUID, int]] = (),
    inbox: Collection[UUID] = (),
) -> None:
    """Record in one statement everything a transaction that looked at the owner's PC changed.

    ``daemon`` is the type, generation and version of the owner's own view signal and ``workload`` whether the
    connection shown with the owner's work changed. ``rounds`` and ``runs`` hold each one's project, ID and new
    version; one named more than once is signalled once with its latest. ``inbox`` holds whose received work changed.
    """
    latest: dict[tuple[UUID, UUID, str], int] = {}
    for kind, items in (('round.changed', rounds), ('run.changed', runs)):
        for project, key, version in items:
            latest[project, key, kind] = max(version, latest.get((project, key, kind), version))
    entries = [
        _Entry('project', project, kind, key, version) for (project, key, kind), version in sorted(latest.items())
    ]
    if daemon is not None:
        kind, generation, version = daemon
        entries.append(_Entry('self', user_id, kind, user_id, version, generation=generation))
    if workload:
        entries.append(_Entry('self', user_id, 'workload.changed', user_id, None, impact='summary'))
    entries.extend(_Entry('self', user, 'inbox.changed', user, None) for user in sorted(inbox))
    await _record(db, entries, now)


@dataclass(frozen=True, slots=True)
class _Entry:
    scope: str
    key: UUID
    type: str
    entity_id: UUID
    # None numbers the signal with its own position in the scope.
    version: int | None
    generation: int | None = None
    impact: str | None = None


async def _record(db: AsyncSession, entries: Sequence[_Entry], now: datetime) -> None:
    """Number and store any number of changes with one statement, in the order given within each scope.

    Stream heads are taken in scope and ID order, so that projects come before people.
    """
    if not entries:
        return
    counts = Counter((entry.scope, entry.key) for entry in entries)
    taken = insert(StreamHead).values([
        {'scope': scope, 'id': key, 'seq': count} for (scope, key), count in sorted(counts.items())
    ])
    heads = (
        taken
        .on_conflict_do_update(index_elements=['scope', 'id'], set_={'seq': StreamHead.seq + taken.excluded.seq})
        .returning(StreamHead.scope, StreamHead.id, StreamHead.seq)
        .cte('heads')
    )
    # How far before the new head of its scope each change sits.
    left = dict(counts)
    back = []
    for entry in entries:
        scope = (entry.scope, entry.key)
        left[scope] -= 1
        back.append(left[scope])
    # One array for each column, so that no number of changes reaches the limit on statement parameters.
    new = (
        func
        .unnest(
            literal([entry.scope for entry in entries], ARRAY(Text)),
            literal([entry.key for entry in entries], ARRAY(Uuid)),
            literal(back, ARRAY(BigInteger)),
            literal([entry.type for entry in entries], ARRAY(Text)),
            literal([entry.entity_id for entry in entries], ARRAY(Uuid)),
            literal([entry.version for entry in entries], ARRAY(BigInteger)),
            literal([entry.generation for entry in entries], ARRAY(Integer)),
            literal([entry.impact for entry in entries], ARRAY(Text)),
        )
        .table_valued(
            column('scope', Text),
            column('id', Uuid),
            column('back', BigInteger),
            column('type', Text),
            column('entity_id', Uuid),
            column('version', BigInteger),
            column('generation', Integer),
            column('impact', Text),
        )
        .render_derived(name='new')
    )
    seq = heads.c.seq - new.c.back
    await db.execute(
        insert(Change).from_select(
            ['scope', 'id', 'seq', 'type', 'entity_id', 'version', 'generation', 'impact', 'at'],
            select(
                new.c.scope,
                new.c.id,
                seq,
                new.c.type,
                new.c.entity_id,
                func.coalesce(new.c.version, seq),
                new.c.generation,
                new.c.impact,
                literal(now, Change.at.type),
            ).join_from(new, heads, and_(heads.c.scope == new.c.scope, heads.c.id == new.c.id)),
        )
    )


async def record_run_added(
    db: AsyncSession, project_id: UUID, round_id: UUID, round_version: int, run_id: UUID, now: datetime
) -> None:
    """Signal one new attempt: the run at its first version, then the round it changed."""
    entries = [
        _Entry('project', project_id, 'run.changed', run_id, 1),
        _Entry('project', project_id, 'round.changed', round_id, round_version),
    ]
    await _record(db, entries, now)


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
