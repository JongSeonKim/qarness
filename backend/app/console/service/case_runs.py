"""The latest run of each TC and the run history of one TC, as anyone who may read the project's QA work sees them."""

from typing import TYPE_CHECKING

import msgspec

from backend.app.catalog.service import test_cases
from backend.app.console.crud import changes as changes_crud
from backend.app.console.domain import stream as stream_rules
from backend.app.console.schema import case_runs as schema
from backend.app.console.schema.runs import Observation
from backend.app.console.service import page_cursor, project_access, run_view
from backend.app.execution.service import history, runs
from backend.app.user.service import daemon as user_daemon
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema.runs import Attempt
    from backend.app.user.service import sessions
    from backend.database import AsyncSession

PAGE_SIZE = 50


async def _require_reader(db: AsyncSession, actor: sessions.Principal, project_id: UUID) -> None:
    await project_access.require_qa(db, actor)
    await project_access.project_for(db, actor, project_id)


async def _position(db: AsyncSession, actor: sessions.Principal, project_id: UUID) -> stream_rules.Cursor:
    """Where the streams stand in the snapshot the response was read from."""
    heads = await changes_crud.read_heads(db, [('project', project_id), ('self', actor.account.id)])
    return stream_rules.Cursor(
        actor.account.id, project_id, heads['project', project_id], heads['self', actor.account.id]
    )


async def _attempts(db: AsyncSession, run_ids: list[UUID]) -> dict[UUID, Attempt]:
    found = await runs.attempts_by_id(db, run_ids)
    return await run_view.listed(db, found.values(), now=user_daemon.now_utc())


async def latest(db: AsyncSession, actor: sessions.Principal, project_id: UUID) -> schema.CaseRuns:
    await _require_reader(db, actor, project_id)
    found = await history.latest(db, project_id)
    attempts = await _attempts(db, [item.run_id for item in found])
    items = []
    for item in found:
        attempt = attempts[item.run_id]
        shown = schema.LatestRun(
            tc_id=item.tc_id,
            run_id=item.run_id,
            status=attempt.status,
            abort_cause=attempt.abort_cause,
            requested_at=item.queued_at,
            started_at=attempt.started_at,
        )
        if attempt.stop is not None and attempt.status == 'running':
            shown.stopping = True
        if attempt.exit_unconfirmed:
            shown.exit_unconfirmed = True
        items.append(shown)
    position = await _position(db, actor, project_id)
    return schema.CaseRuns(
        cursor=stream_rules.encode(position),
        project_seq=position.project_seq,
        self_seq=position.self_seq,
        items=items,
    )


async def read_history(
    db: AsyncSession,
    actor: sessions.Principal,
    project_id: UUID,
    tc_id: UUID,
    query: schema.RunHistoryQuery,
    *,
    instance_id: str,
    cursor_key: bytes | None,
) -> schema.RunHistory:
    await _require_reader(db, actor, project_id)
    if not await test_cases.case_labels(db, project_id, {tc_id}):
        raise ContractFailureError('NOT_FOUND')
    # A key answers only the TC of the project it was issued for.
    context = msgspec.json.encode(['qarness-web/case-runs-cursor/v1', instance_id, project_id, tc_id])
    after = None
    if query.page_after is not None:
        # Only this server writes a payload that its signature accepts.
        after = msgspec.json.decode(page_cursor.unseal(cursor_key, context, query.page_after), type=history.Position)
    # One more than a page says whether another one follows.
    found = await history.read(db, project_id, tc_id, after=after, limit=PAGE_SIZE + 1)
    page = found[:PAGE_SIZE]
    attempts = await _attempts(db, [entry.run_id for entry in page])
    items = [
        schema.RunHistoryItem(
            round_id=entry.round_id,
            round_no=entry.round_no,
            round_name=entry.round_name,
            tc_revision=entry.tc_revision,
            tools=[schema.HistoryTool.model_validate(tool, from_attributes=True) for tool in entry.tools],
            requested_model=entry.requested_model,
            requested_at=entry.queued_at,
            ended_at=entry.ended_at,
            attempt=attempts[entry.run_id],
            observations=[Observation.model_validate(seen, from_attributes=True) for seen in entry.observations],
        )
        for entry in page
    ]
    position = await _position(db, actor, project_id)
    return schema.RunHistory(
        cursor=stream_rules.encode(position),
        project_seq=position.project_seq,
        self_seq=position.self_seq,
        items=items,
        next_page=page_cursor.seal(cursor_key, context, msgspec.json.encode(page[-1].position))
        if len(found) > PAGE_SIZE
        else None,
    )
