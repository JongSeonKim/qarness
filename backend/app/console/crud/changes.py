from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

from sqlalchemy import (
    BigInteger,
    Boolean,
    Integer,
    Text,
    Uuid,
    and_,
    case,
    column,
    delete,
    func,
    literal,
    or_,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import ARRAY, insert

from backend.app.console.domain import workload as workload_rules
from backend.app.console.model.changes import Change, StreamHead
from backend.app.console.model.workload import WorkloadHead

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy import CTE

    from backend.app.console.domain.stream import ScopeName
    from backend.database import AsyncSession

# A stream scope and the account or project it belongs to.
type Scope = tuple[ScopeName, UUID]


async def record_view_changes(
    db: AsyncSession,
    user_id: UUID,
    now: datetime,
    *,
    daemon: tuple[str, int, int] | None = None,
    workload: Collection[workload_rules.Cause] = (),
    rounds: Sequence[tuple[UUID, UUID, int]] = (),
    runs: Sequence[tuple[UUID, UUID, int]] = (),
    inbox: Collection[UUID] = (),
) -> None:
    """Record in one statement everything a transaction that looked at the owner's PC changed.

    ``daemon`` is the type, generation and version of the owner's own view signal and ``workload`` what changed of
    the work and slots shown to the owner. ``rounds`` and ``runs`` hold each one's project, ID and new version; one
    named more than once is signalled once with its latest. ``inbox`` holds whose received work changed.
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
    entries.extend(_workload_entries({user_id: workload}))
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
    # Whether the person's work list changed what it lists or in which order.
    reorder: bool = False


def _workload_entries(work: Mapping[UUID, Collection[workload_rules.Cause]]) -> list[_Entry]:
    """One ``workload.changed`` for each owner whose work or slots read differently."""
    return [
        _Entry('self', owner, 'workload.changed', owner, None, impact=signal.impact, reorder=signal.reorder)
        for owner, causes in sorted(work.items())
        if (signal := workload_rules.signal_for(causes)) is not None
    ]


async def _record(db: AsyncSession, entries: Sequence[_Entry], now: datetime) -> None:
    """Number and store any number of changes with one statement, in the order given within each scope.

    Stream heads are taken in scope and ID order, so that projects come before people. The same statement keeps the
    sequence number of each owner's last workload change; that row is only written under the owner's stream head.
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
            literal([entry.reorder for entry in entries], ARRAY(Boolean)),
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
            column('reorder', Boolean),
        )
        .render_derived(name='new')
    )
    numbered = (
        select(
            new.c.scope,
            new.c.id,
            (heads.c.seq - new.c.back).label('seq'),
            new.c.type,
            new.c.entity_id,
            new.c.version,
            new.c.generation,
            new.c.impact,
            new.c.reorder,
        )
        .join_from(new, heads, and_(heads.c.scope == new.c.scope, heads.c.id == new.c.id))
        .cte('numbered')
    )
    statement = insert(Change).from_select(
        ['scope', 'id', 'seq', 'type', 'entity_id', 'version', 'generation', 'impact', 'at'],
        select(
            numbered.c.scope,
            numbered.c.id,
            numbered.c.seq,
            numbered.c.type,
            numbered.c.entity_id,
            func.coalesce(numbered.c.version, numbered.c.seq),
            numbered.c.generation,
            numbered.c.impact,
            literal(now, Change.at.type),
        ),
    )
    if any(entry.type == 'workload.changed' for entry in entries):
        statement = statement.add_cte(_keep_workload_heads(numbered))
    await db.execute(statement)


def _keep_workload_heads(numbered: CTE) -> CTE:
    # The row of an owner is first written by a transaction that holds the owner's account lock, a PC sign-in or a run
    # request, so its foreign key check never makes a heartbeat wait for that lock.
    listed = insert(WorkloadHead).from_select(
        ['owner_id', 'version', 'order_revision'],
        select(numbered.c.id, numbered.c.seq, case((numbered.c.reorder, numbered.c.seq), else_=0)).where(
            numbered.c.type == 'workload.changed'
        ),
    )
    return listed.on_conflict_do_update(
        index_elements=['owner_id'],
        set_={
            'version': listed.excluded.version,
            'order_revision': func.greatest(WorkloadHead.order_revision, listed.excluded.order_revision),
        },
    ).cte('listed')


async def record_run_added(
    db: AsyncSession,
    project_id: UUID,
    round_id: UUID,
    round_version: int,
    run_id: UUID,
    now: datetime,
    *,
    requester_id: UUID,
    inbox: Collection[UUID] = (),
) -> None:
    """Signal one new attempt: the run at its first version, the round it changed and the requester's new work.

    ``inbox`` holds whose received work the attempt resolved.
    """
    entries = [
        _Entry('project', project_id, 'run.changed', run_id, 1),
        _Entry('project', project_id, 'round.changed', round_id, round_version),
        *_workload_entries({requester_id: {'membership'}}),
        *(_Entry('self', user, 'inbox.changed', user, None) for user in sorted(inbox)),
    ]
    await _record(db, entries, now)


async def record_changes(
    db: AsyncSession,
    rounds: list[tuple[UUID, UUID, int]],
    users: set[UUID],
    now: datetime,
    *,
    runs: Sequence[tuple[UUID, UUID, int]] = (),
    work: Mapping[UUID, Collection[workload_rules.Cause]] | None = None,
) -> None:
    """Signal what reads differently; ``rounds`` and ``runs`` hold each one's project, ID and new version.

    ``work`` says what changed of each owner's own work.
    """
    shared = [(*item, 'round.changed') for item in rounds] + [(*item, 'run.changed') for item in runs]
    entries = [_Entry('project', project, kind, key, version) for project, key, version, kind in sorted(shared)]
    entries.extend(_workload_entries(work or {}))
    entries.extend(_Entry('self', user, 'inbox.changed', user, None) for user in sorted(users))
    await _record(db, entries, now)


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


async def read_workload_head(db: AsyncSession, owner_id: UUID) -> tuple[int, int]:
    """The owner's last workload change and last change of the list's order, zero before the first."""
    row = (
        await db.execute(
            select(WorkloadHead.version, WorkloadHead.order_revision).where(WorkloadHead.owner_id == owner_id)
        )
    ).one_or_none()
    return (0, 0) if row is None else (row.version, row.order_revision)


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
