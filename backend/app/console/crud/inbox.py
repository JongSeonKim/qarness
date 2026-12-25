"""Queries of the inbox items and of what their recipients did with them."""

from dataclasses import dataclass
from itertools import starmap
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy import DateTime, Uuid, and_, case, column, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY, insert

from backend.app.console.domain.inbox import SHOWN_KINDS
from backend.app.console.model.inbox import InboxItem, InboxState

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy import Select

    from backend.database import AsyncSession

# A resolved or completed item is done whatever else is set, and a snoozed one is put aside.
_tab = case(
    (or_(InboxItem.resolved_at.is_not(None), InboxState.completed_at.is_not(None)), 'done'),
    (InboxState.snoozed_at.is_not(None), 'snoozed'),
    else_='inbox',
)
_OPEN = and_(InboxItem.resolved_at.is_(None), InboxItem.withdrawn_at.is_(None))


@dataclass(frozen=True, slots=True)
class Listed:
    """An item of one of the recipient's tabs."""

    id: UUID
    kind: str
    grade: str
    subject_id: UUID
    notice_code: str | None
    round_id: UUID | None
    run_id: UUID | None
    updated_at: datetime
    resolved_at: datetime | None
    tab: str
    read_at: datetime | None


def _listed(project_id: UUID, recipient_id: UUID, *columns: Any) -> Select:
    """What the recipient's tabs of one project show."""
    return (
        select(*columns)
        .select_from(InboxItem)
        .outerjoin(InboxState, and_(InboxState.item_id == InboxItem.id, InboxState.recipient_id == recipient_id))
        .where(
            InboxItem.project_id == project_id,
            InboxItem.recipient_id == recipient_id,
            InboxItem.withdrawn_at.is_(None),
            InboxItem.kind.in_(SHOWN_KINDS),
        )
    )


def _shown(project_id: UUID, recipient_id: UUID) -> Select:
    """The columns an item is shown from."""
    return _listed(
        project_id,
        recipient_id,
        InboxItem.id,
        InboxItem.kind,
        InboxItem.grade,
        InboxItem.subject_id,
        InboxItem.notice_code,
        InboxItem.round_id,
        InboxItem.run_id,
        InboxItem.updated_at,
        InboxItem.resolved_at,
        _tab.label('tab'),
        InboxState.read_at,
    )


async def find_listed(db: AsyncSession, project_id: UUID, recipient_id: UUID, item_id: UUID) -> Listed | None:
    query = _shown(project_id, recipient_id).where(InboxItem.id == item_id)
    row = (await db.execute(query)).one_or_none()
    return None if row is None else Listed(*row)


async def counts(db: AsyncSession, project_id: UUID, recipient_id: UUID) -> tuple[int, int]:
    """How many items of the inbox tab need action, and how many are snoozed."""
    query = _listed(
        project_id,
        recipient_id,
        func.count().filter(_tab == 'inbox', InboxItem.grade == 'action_required').label('action_required'),
        func.count().filter(_tab == 'snoozed').label('snoozed'),
    )
    action_required, snoozed = (await db.execute(query)).one()
    return action_required, snoozed


async def page(
    db: AsyncSession,
    project_id: UUID,
    recipient_id: UUID,
    *,
    tab: str,
    after: tuple[datetime, UUID] | None = None,
    action_only: bool = False,
    limit: int,
) -> list[Listed]:
    """The newest items of a tab following ``after``, each with its state."""
    query = _shown(project_id, recipient_id).where(_tab == tab)
    if action_only:
        query = query.where(InboxItem.grade == 'action_required')
    if after is not None:
        at, key = after
        query = query.where(or_(InboxItem.updated_at < at, and_(InboxItem.updated_at == at, InboxItem.id > key)))
    rows = await db.execute(query.order_by(InboxItem.updated_at.desc(), InboxItem.id).limit(limit))
    return list(starmap(Listed, rows))


async def lock_item(db: AsyncSession, item_id: UUID, project_id: UUID, recipient_id: UUID) -> InboxItem | None:
    """Lock the recipient's item of the project that was not withdrawn."""
    query = select(InboxItem).where(
        InboxItem.id == item_id,
        InboxItem.project_id == project_id,
        InboxItem.recipient_id == recipient_id,
        InboxItem.withdrawn_at.is_(None),
    )
    return await db.scalar(query.with_for_update(key_share=True).execution_options(populate_existing=True))


async def read_state(db: AsyncSession, item_id: UUID, recipient_id: UUID) -> InboxState | None:
    query = select(InboxState).where(InboxState.item_id == item_id, InboxState.recipient_id == recipient_id)
    return await db.scalar(query.execution_options(populate_existing=True))


async def write_state(db: AsyncSession, item_id: UUID, recipient_id: UUID, field: str, value: datetime | None) -> None:
    """Set one of the recipient's marks and leave the other two."""
    name = f'{field}_at'
    written = insert(InboxState).values({'item_id': item_id, 'recipient_id': recipient_id, name: value})
    await db.execute(written.on_conflict_do_update(index_elements=['item_id', 'recipient_id'], set_={name: value}))


async def add_failures(db: AsyncSession, failures: Sequence[tuple[UUID, UUID, UUID]], now: datetime) -> None:
    """Deliver any number of failed runs with one statement; each holds its project, requester and run ID."""
    projects, recipients, runs = zip(*failures, strict=True)
    new = (
        func
        .unnest(
            literal([uuid4() for _ in failures], ARRAY(Uuid)),
            literal(list(projects), ARRAY(Uuid)),
            literal(list(recipients), ARRAY(Uuid)),
            literal(list(runs), ARRAY(Uuid)),
        )
        .table_valued(
            column('id', Uuid), column('project_id', Uuid), column('recipient_id', Uuid), column('run_id', Uuid)
        )
        .render_derived(name='new')
    )
    await db.execute(
        insert(InboxItem).from_select(
            ['id', 'project_id', 'recipient_id', 'kind', 'subject_id', 'grade', 'updated_at'],
            select(
                new.c.id,
                new.c.project_id,
                new.c.recipient_id,
                literal('execution_failed'),
                new.c.run_id,
                literal('action_required'),
                literal(now, DateTime(timezone=True)),
            ),
        )
    )


async def resolve_failure(db: AsyncSession, project_id: UUID, recipient_id: UUID, run_id: UUID, now: datetime) -> bool:
    """Resolve the open item of a failed run, found by the unique index of open items."""
    found = await db.execute(
        update(InboxItem)
        .where(
            InboxItem.recipient_id == recipient_id,
            InboxItem.project_id == project_id,
            InboxItem.kind == 'execution_failed',
            InboxItem.subject_id == run_id,
            _OPEN,
        )
        .values(resolved_at=now)
        .returning(InboxItem.id)
    )
    return found.first() is not None


async def add_stalled(db: AsyncSession, recipient_id: UUID, project_ids: Sequence[UUID], now: datetime) -> bool:
    """Deliver a stalled wait to each project that has none open, with one statement, and say whether one was."""
    rows = [
        {
            'id': uuid4(),
            'project_id': project_id,
            'recipient_id': recipient_id,
            'kind': 'wait_stalled',
            'subject_id': project_id,
            'grade': 'action_required',
            'updated_at': now,
        }
        for project_id in project_ids
    ]
    found = await db.execute(
        insert(InboxItem)
        .values(rows)
        .on_conflict_do_nothing(
            index_elements=['recipient_id', 'project_id', 'kind', 'subject_id'],
            index_where=text('resolved_at IS NULL AND withdrawn_at IS NULL'),
        )
        .returning(InboxItem.id)
    )
    return found.first() is not None


async def withdraw_stalled(db: AsyncSession, recipient_id: UUID, now: datetime) -> bool:
    """Withdraw every open stalled wait of the recipient."""
    found = await db.execute(
        update(InboxItem)
        .where(InboxItem.recipient_id == recipient_id, InboxItem.kind == 'wait_stalled', _OPEN)
        .values(withdrawn_at=now)
        .returning(InboxItem.id)
    )
    return found.first() is not None


async def recount_stalled(
    db: AsyncSession, recipient_id: UUID, *, left: Collection[UUID], waiting: Collection[UUID], now: datetime
) -> bool:
    """Say whether a project that lost waiting work has an open stalled wait, and withdraw it if nothing waits."""
    found = await db.execute(
        update(InboxItem)
        .where(
            InboxItem.recipient_id == recipient_id,
            InboxItem.kind == 'wait_stalled',
            InboxItem.project_id.in_(left),
            _OPEN,
        )
        .values(
            withdrawn_at=case((InboxItem.project_id.in_(waiting), None), else_=literal(now, DateTime(timezone=True)))
        )
        .returning(InboxItem.id)
    )
    return found.first() is not None
