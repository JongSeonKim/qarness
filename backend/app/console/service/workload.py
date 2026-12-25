"""The header chip's totals and job list, and the signal of a changed label.

Only the person's own work in the projects they can read now is counted. Everything of one response is read from the
caller's snapshot with a number of statements that does not depend on how much work there is.
"""

from datetime import datetime
from typing import TYPE_CHECKING, cast
from uuid import UUID

import msgspec

from backend.app.catalog.service import projects, test_cases
from backend.app.console.crud import changes as changes_crud
from backend.app.console.domain import stream as stream_rules
from backend.app.console.domain import workload as rules
from backend.app.console.schema import workload as schema
from backend.app.console.service import environment, page_cursor
from backend.app.execution.service import open_work
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service import sessions

if TYPE_CHECKING:
    from backend.app.console.domain.environment import SlotState, WebProvider
    from backend.database import AsyncSession

PAGE_SIZE = 50

# Running work comes first, then each group from the oldest; the ID settles equal times.
type _Position = tuple[bool, datetime, UUID]


def _position(item: open_work.Work) -> _Position:
    return item.waiting, item.since, item.job_id


async def read(
    db: AsyncSession,
    actor: sessions.Principal,
    query: schema.WorkloadQuery,
    *,
    instance_id: str,
    cursor_key: bytes | None,
) -> schema.Workload:
    owner = actor.account.id
    # The clock the PC's reports are stored and judged by.
    now = user_daemon.now_utc()
    # Nothing is counted for someone who may not read QA work; a scope of nothing means every project.
    scope: list[UUID] | None = []
    if 'console.qa.read' in await sessions.effective_permissions(db, actor):
        scope = await sessions.project_scope(db, actor)
    facts = await user_daemon.read_environment_facts(db, owner, now=now)
    surroundings = environment.surroundings_of(facts, now=now)
    version, order_revision = await changes_crud.read_workload_head(db, owner)
    self_seq = (await changes_crud.read_heads(db, [('self', owner)]))['self', owner]
    readable = await projects.active_ids(db, scope)
    work = await open_work.read(db, owner, readable, connection=surroundings.connection)
    waiting = sum(item.waiting for item in work)
    shown = schema.Workload(
        view=query.view,
        as_of=now,
        cursor=stream_rules.encode(stream_rules.Cursor(owner, None, 0, self_seq)),
        self_seq=self_seq,
        version=version,
        connection=surroundings.connection,
        slots=environment.slots_view(surroundings.slots),
        running=len(work) - waiting,
        waiting=waiting,
        waiting_review=0,
        reserved=sum(item.phase == 'reserved' for item in work),
    )
    if query.view == 'summary':
        return shown

    # A key answers only the session, access, PC and list order it was issued under.
    context = msgspec.json.encode([
        'qarness-web/workload-cursor/v1',
        instance_id,
        actor.session.id,
        owner,
        None if scope is None else sorted(scope),
        facts.last_epoch,
        order_revision,
    ])
    ordered = sorted(work, key=_position)
    if query.page_after is not None:
        # Only this server writes a payload that its signature accepts.
        after = msgspec.json.decode(page_cursor.unseal(cursor_key, context, query.page_after), type=_Position)
        ordered = [item for item in ordered if _position(item) > after]
    page = ordered[:PAGE_SIZE]
    shown.items = await _jobs(db, page, surroundings.slots)
    shown.next_page = (
        page_cursor.seal(cursor_key, context, msgspec.json.encode(_position(page[-1])))
        if len(ordered) > PAGE_SIZE
        else None
    )
    return shown


async def _jobs(db: AsyncSession, page: list[open_work.Work], slots: SlotState | None) -> list[schema.WorkloadJob]:
    names = await projects.project_names(db, sorted({item.project_id for item in page}))
    cases = await test_cases.case_names(db, {item.tc_id for item in page})
    return [_job(item, names[item.project_id], cases[item.tc_id], slots) for item in page]


def _job(item: open_work.Work, project_name: str, case: tuple[str, str], slots: SlotState | None) -> schema.WorkloadJob:
    key, name = case
    fields: dict[str, object] = {
        'job_id': item.job_id,
        'project_id': item.project_id,
        'project_name': project_name,
        'round_id': item.round_id,
        'round_no': item.round_no,
        'round_name': item.round_name,
        'tc_id': item.tc_id,
        'tc_key': key,
        'tc_name': name,
        'run_id': item.run_id,
        'attempt_no': item.attempt_no,
        'role': 'tc',
        'state': 'waiting' if item.waiting else 'running',
        'phase': item.phase,
        'since': item.since,
    }
    if item.waiting:
        fields['wait_reason'] = item.wait_reason
    if item.wait_reason == 'slot':
        provider = cast('WebProvider', item.provider)
        fields['slot_wait'] = {'provider': provider, 'scope': rules.slot_scope(slots, provider)}
    if item.wait_reason == 'not_ready':
        fields['wait_provider'] = item.provider
    if item.phase == 'executing':
        fields['active_step'] = None
    return schema.WorkloadJob.model_validate(fields)


async def signal_label(db: AsyncSession, project_id: UUID, *, tc_id: UUID | None = None, now: datetime) -> None:
    """Tell everyone whose open work shows a renamed project or TC. No business row is locked after this."""
    owners = await open_work.owners(db, project_id, tc_id=tc_id)
    await changes_crud.record_changes(db, [], set(), now, work={owner: {'label'} for owner in owners})
