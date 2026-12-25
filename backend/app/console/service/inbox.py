"""A person's inbox: what the commits that cause items deliver and take back, and what the person reads and marks.

Items are written in the transaction that causes them, after its business rows and before its stream heads. Whoever
writes returns whose inbox reads differently, to be signalled with the rest of the transaction.
"""

from datetime import datetime
from typing import TYPE_CHECKING, cast
from uuid import UUID

import msgspec

from backend.app.console.crud import changes as changes_crud
from backend.app.console.crud import inbox as inbox_crud
from backend.app.console.domain import inbox as rules
from backend.app.console.domain import stream as stream_rules
from backend.app.console.schema import inbox as schema
from backend.app.console.service import page_cursor, project_access
from backend.app.execution.service import rounds, runs
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service import sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import SessionFactory, request_transaction

if TYPE_CHECKING:
    from collections.abc import Sequence

    from backend.app.console.domain.environment import Connection
    from backend.app.execution.service.dispatch import RunChange
    from backend.database import AsyncSession

PAGE_SIZE = 50
PREVIEW_SIZE = 3


async def note_runs(db: AsyncSession, owner_id: UUID, changes: Sequence[RunChange], now: datetime) -> set[UUID]:
    """Deliver and take back what changes of the owner's runs cause, and return whose inbox reads differently.

    A run that ended without a verdict may be delivered to its requester, and work that stopped waiting may end or
    recount the owner's stalled wait. The caller holds the owner's daemon owner lock.
    """
    told: set[UUID] = set()
    failed = [
        (change.project_id, ended.requester_id, change.run_id)
        for change in changes
        if (ended := change.ended) is not None
        and rules.makes_failed_item(
            ended.cause, stop_requested=ended.stop_requested, round_finalized=ended.round_finalized
        )
    ]
    if failed:
        await inbox_crud.add_failures(db, failed, now)
        told.update(requester for _, requester, _ in failed)
    left = {change.project_id for change in changes if change.left_waiting}
    if left:
        waiting = await runs.waiting_by_project(db, owner_id)
        if await inbox_crud.recount_stalled(db, owner_id, left=left, waiting=waiting.keys(), now=now):
            told.add(owner_id)
    return told


async def deliver_stalled(
    db: AsyncSession,
    owner_id: UUID,
    connection: Connection,
    *,
    heard_at: datetime | None,
    approved_at: datetime,
    now: datetime,
) -> set[UUID]:
    """Tell the owner of waiting work in each project once the PC has been lost for long enough.

    The caller holds the owner's daemon owner lock and may not hold the account's: new items only check its key.
    """
    if not rules.stalled_wait_due(connection, heard_at=heard_at, approved_at=approved_at, now=now):
        return set()
    waiting = await runs.waiting_by_project(db, owner_id)
    if waiting and await inbox_crud.add_stalled(db, owner_id, sorted(waiting), now):
        return {owner_id}
    return set()


async def withdraw_stalled(db: AsyncSession, owner_id: UUID, now: datetime) -> set[UUID]:
    """Take back the owner's stalled waits now that the PC is connected again."""
    return {owner_id} if await inbox_crud.withdraw_stalled(db, owner_id, now) else set()


async def resolve_failure(
    db: AsyncSession, project_id: UUID, *, requester_id: UUID, run_id: UUID, now: datetime
) -> set[UUID]:
    """Resolve what was delivered of a failed run that a newer attempt replaces."""
    found = await inbox_crud.resolve_failure(db, project_id, requester_id, run_id, now)
    return {requester_id} if found else set()


def _run_of(row: inbox_crud.Listed, waiting: dict[UUID, runs.Waiting]) -> UUID | None:
    """The run an item is about: a notice names it, a stalled wait takes it from the queue, the rest are about it."""
    if row.kind == 'notice':
        return row.run_id
    return waiting[row.subject_id].run_id if row.kind == 'wait_stalled' else row.subject_id


def _item(
    row: inbox_crud.Listed, run_id: UUID | None, run: runs.Target | None, numbers: dict[UUID, int], waiting: int | None
) -> schema.InboxItem:
    said: dict[str, object] = {}
    target: dict[str, object] = {}
    if run is not None:
        said = {'run_id': run_id, 'round_id': run.round_id}
        target = {
            'round_no': run.round_no,
            'tc_key': run.tc_key,
            'tc_name': run.tc_name,
            'attempt_no': run.attempt_no,
        }
        if row.kind == 'execution_failed':
            said['abort_cause'] = run.end_cause
    if row.kind == 'notice':
        said |= {'notice_code': row.notice_code, 'round_id': row.round_id}
        if run is None and row.round_id is not None:
            target = {'round_no': numbers[row.round_id]}
    if waiting is not None:
        said['waiting_count'] = waiting
    if row.resolved_at is not None:
        said['resolved'] = True
    return schema.InboxItem.model_validate(
        said
        | {
            'item_id': row.id,
            'tab': row.tab,
            'grade': row.grade,
            'kind': row.kind,
            'target': schema.InboxTarget.model_validate(target),
            'updated_at': row.updated_at,
            'unread': row.read_at is None,
        }
    )


async def _items(db: AsyncSession, owner_id: UUID, rows: Sequence[inbox_crud.Listed]) -> dict[UUID, schema.InboxItem]:
    """Each row with what it points at, with a number of queries that does not depend on how many rows there are."""
    stalled = any(row.kind == 'wait_stalled' for row in rows)
    waiting = await runs.waiting_by_project(db, owner_id) if stalled else {}
    run_of = {row.id: _run_of(row, waiting) for row in rows}
    targets = await runs.targets(db, {run_id for run_id in run_of.values() if run_id is not None})
    numbers = await rounds.numbers(db, {row.round_id for row in rows if row.kind == 'notice' and row.round_id})
    items: dict[UUID, schema.InboxItem] = {}
    for row in rows:
        run_id = run_of[row.id]
        count = waiting[row.subject_id].count if row.kind == 'wait_stalled' else None
        items[row.id] = _item(row, run_id, None if run_id is None else targets[run_id], numbers, count)
    return items


async def _read(
    db: AsyncSession,
    owner_id: UUID,
    project_id: UUID,
    *,
    tab: str | None = None,
    after: tuple[datetime, UUID] | None = None,
) -> tuple[schema.InboxSummary, list[schema.InboxItem], inbox_crud.Listed | None]:
    """The counts and preview, and one page of ``tab`` with the row to continue after, if more follow."""
    action_required, snoozed = await inbox_crud.counts(db, project_id, owner_id)
    preview = await inbox_crud.page(db, project_id, owner_id, tab='inbox', action_only=True, limit=PREVIEW_SIZE)
    # One more than a page says whether another one follows.
    found = []
    if tab is not None:
        found = await inbox_crud.page(db, project_id, owner_id, tab=tab, after=after, limit=PAGE_SIZE + 1)
    shown = found[:PAGE_SIZE]
    items = await _items(db, owner_id, list({row.id: row for row in [*preview, *shown]}.values()))
    summary = schema.InboxSummary(
        action_required_count=action_required,
        snoozed_count=snoozed,
        preview=[items[row.id] for row in preview],
    )
    return summary, [items[row.id] for row in shown], shown[-1] if len(found) > PAGE_SIZE else None


async def summary(db: AsyncSession, owner_id: UUID, project_id: UUID) -> schema.InboxSummary:
    """The counts and preview the home screen, the sidebar and the inbox share."""
    shown, _, _ = await _read(db, owner_id, project_id)
    return shown


async def read(
    db: AsyncSession,
    actor: sessions.Principal,
    project_id: UUID,
    query: schema.InboxQuery,
    *,
    instance_id: str,
    cursor_key: bytes | None,
) -> schema.InboxView:
    await project_access.require_qa(db, actor)
    await project_access.project_for(db, actor, project_id)
    owner = actor.account.id
    now = user_daemon.now_utc()
    # A key answers only the account, project and tab it was issued for.
    context = msgspec.json.encode(['qarness-web/inbox-cursor/v1', instance_id, owner, project_id, query.tab])
    after = None
    if query.page_after is not None:
        # Only this server writes a payload that its signature accepts.
        payload = page_cursor.unseal(cursor_key, context, query.page_after)
        after = msgspec.json.decode(payload, type=tuple[datetime, UUID])
    counted, items, last = await _read(
        db, owner, project_id, tab=None if query.tab == 'summary' else query.tab, after=after
    )
    heads = await changes_crud.read_heads(db, [('project', project_id), ('self', owner)])
    position = stream_rules.Cursor(owner, project_id, heads['project', project_id], heads['self', owner])
    return schema.InboxView(
        as_of=now,
        cursor=stream_rules.encode(position),
        project_seq=position.project_seq,
        self_seq=position.self_seq,
        inbox=counted,
        tab=query.tab,
        items=items,
        next_page=page_cursor.seal(cursor_key, context, msgspec.json.encode((last.updated_at, last.id)))
        if last is not None
        else None,
    )


async def change(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    project_id: UUID,
    item_id: UUID,
    body: schema.InboxChange,
) -> schema.InboxItem:
    """Set one of the person's own marks; sending the same value again changes nothing."""
    field = cast('rules.Field', next(iter(body.model_fields_set)))
    wanted = bool(getattr(body, field))
    owner = identity.account_id
    async with request_transaction(factory) as db:
        # The account comes first: storing a mark checks its key, and a commit holding it may resolve this item.
        actor = await sessions.recheck_session(db, identity, lock=True)
        await project_access.require_qa(db, actor)
        await project_access.project_for(db, actor, project_id)
        item = await inbox_crud.lock_item(db, item_id, project_id, owner)
        if item is None:
            raise ContractFailureError('NOT_FOUND')
        state = await inbox_crud.read_state(db, item_id, owner)
        kind = cast('rules.Kind', item.kind)
        answer = rules.judge_change(
            kind,
            field=field,
            wanted=wanted,
            resolved=item.resolved_at is not None,
            held=state is not None and getattr(state, f'{field}_at') is not None,
        )
        if answer == 'INVALID_STATE':
            raise ContractFailureError(answer)
        if kind not in rules.SHOWN_KINDS:
            raise ContractFailureError('NOT_FOUND')
        now = user_daemon.now_utc()
        if answer == 'changed':
            await inbox_crud.write_state(db, item_id, owner, field, now if wanted else None)
        row = await inbox_crud.find_listed(db, project_id, owner, item_id)
        assert row is not None
        items = await _items(db, owner, [row])
        if answer == 'changed' and field != 'read':
            # Reading changes no count, so it is not signalled.
            await changes_crud.record_changes(db, [], {owner}, now)
        return items[item_id]
