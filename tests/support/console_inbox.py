"""Read the home screen and the inbox, and store items the server does not make yet."""

from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from jsonschema import Draft202012Validator
from sqlalchemy import select

from backend.app.console.model.changes import Change
from backend.app.console.model.inbox import InboxItem, InboxState
from backend.app.console.service import task_claims
from backend.app.execution.model import rounds as round_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.service import actions, launches
from tests.support.console_accounts import API
from tests.support.contract_tables import HOME_INBOX

if TYPE_CHECKING:
    import httpx

    from jsonschema.protocols import Validator

    from tests.support.console_execution import Factory
    from tests.support.daemon_person import Person


def _validator(name: str) -> Validator:
    return Draft202012Validator({'$defs': HOME_INBOX['$defs'], '$ref': f'#/$defs/{name}'})


_HOME = _validator('View')
_INBOX = _validator('InboxView')
_ITEM = _validator('InboxItem')


async def read_home(person: Person, project: UUID, headers: dict[str, str] | None = None) -> dict[str, Any]:
    """Read the home screen and check it against the contract."""
    response = await person.client.get(
        f'{API}/projects/{project}/execution-view', params={'screen': 'S3'}, headers=headers or person.headers
    )
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'no-store'
    _HOME.validate(response.json())
    return response.json()


async def read_inbox(
    person: Person, project: UUID, headers: dict[str, str] | None = None, **params: str
) -> dict[str, Any]:
    """Read the inbox and check it against the contract."""
    response = await person.client.get(
        f'{API}/projects/{project}/inbox', params=params, headers=headers or person.headers
    )
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'no-store'
    _INBOX.validate(response.json())
    return response.json()


async def change_item(
    person: Person, project: UUID, item_id: UUID | str, body: dict[str, Any], headers: dict[str, str] | None = None
) -> httpx.Response:
    """Send one mark, checking an accepted answer against the contract."""
    response = await person.client.patch(
        f'{API}/projects/{project}/inbox/{item_id}', json=body, headers=headers or person.headers
    )
    if response.status_code == 200:
        _ITEM.validate(response.json())
    return response


async def stored_items(isolated_db: Factory) -> list[tuple[UUID, str, UUID, bool, bool]]:
    """Each item's recipient, kind, subject and whether it is resolved and withdrawn, oldest first."""
    async with isolated_db() as db:
        rows = await db.scalars(select(InboxItem).order_by(InboxItem.updated_at, InboxItem.subject_id))
        return [
            (
                row.recipient_id,
                row.kind,
                row.subject_id,
                row.resolved_at is not None,
                row.withdrawn_at is not None,
            )
            for row in rows
        ]


async def inbox_signals(isolated_db: Factory) -> list[UUID]:
    """Whose inbox was said to read differently, in the order of each person's stream."""
    async with isolated_db() as db:
        query = select(Change.entity_id).where(Change.type == 'inbox.changed').order_by(Change.id, Change.seq)
        return list(await db.scalars(query))


async def store_item(
    isolated_db: Factory,
    person: Person,
    project: UUID,
    kind: str,
    subject: UUID | None = None,
    *,
    recipient: UUID | None = None,
    item_id: UUID | None = None,
    grade: str = 'action_required',
    state: tuple[str, ...] = (),
    resolved: bool = False,
    withdrawn: bool = False,
    round_id: str | None = None,
) -> UUID:
    """Store an item as it is, with ``state`` naming the recipient's marks that are set."""
    key = item_id or uuid4()
    owner = recipient or person.owner_id
    now = person.clock[0]
    notice = kind == 'notice'
    async with isolated_db.begin() as db:
        db.add(
            InboxItem(
                id=key,
                project_id=project,
                recipient_id=owner,
                kind=kind,
                subject_id=subject or uuid4(),
                notice_code='round_ready' if notice else None,
                round_id=UUID(round_id) if notice and round_id else None,
                grade=grade,
                updated_at=now,
                resolved_at=now if resolved else None,
                withdrawn_at=now if withdrawn else None,
            )
        )
        await db.flush()
        if state:
            db.add(InboxState(item_id=key, recipient_id=owner, **{f'{name}_at': now for name in state}))
    return key


async def end_run(
    person: Person,
    isolated_db: Factory,
    run_id: UUID,
    cause: str,
    *,
    stop_requested: bool = False,
    round_finalized: bool = False,
) -> None:
    """End a running attempt for ``cause`` through the services every end of a run goes through."""
    async with person.sessions.begin() as db:
        run = await db.get_one(run_model.Run, run_id)
        case = await db.get_one(round_model.RoundCase, run.case_id)
        job = (await db.scalars(select(run_model.Job).where(run_model.Job.run_id == run_id))).one()
        ended = launches.Ended(
            job.id,
            run_id,
            case.round_id,
            case.project_id,
            stop_requested=stop_requested,
            round_finalized=round_finalized,
        )
        if cause == 'cleanup':
            # A cleanup has its own service, which also records what it preserved.
            cleaned = await actions.record_cleanup(
                db,
                run_id,
                expected_attempt_no=run.attempt,
                actor_id=run.requester_id,
                reason=None,
                connection='offline',
                now=person.clock[0],
            )
            changes = cleaned.changes
        else:
            changes = await launches.end_runs(db, run.requester_id, [ended], cause=cause, now=person.clock[0])
        await task_claims.signal(db, run.requester_id, changes, person.clock[0])
