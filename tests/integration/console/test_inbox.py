"""The inbox: what ended runs deliver to it, what takes it back, and what its owner reads and marks."""

import asyncio

from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID, uuid4

import pytest

from sqlalchemy import event, insert, select, text

from backend.app.catalog.service import tools as catalog_tools
from backend.app.console.crud import changes as changes_crud
from backend.app.console.crud import inbox as inbox_crud
from backend.app.console.model.inbox import InboxItem, InboxState
from backend.app.console.service import environment as console_environment
from backend.app.console.service import inbox as console_inbox
from backend.app.console.service import task_claims
from backend.app.execution.crud import actions as actions_crud
from backend.app.execution.model import rounds as round_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import Round, RoundAssignee
from backend.app.execution.service import runs as execution_runs
from backend.app.execution.service.dispatch import Ending, RunChange
from backend.app.user.model import AccountPermission, AccountProject
from backend.app.user.service import accounts
from backend.app.user.service import daemon as user_daemon
from backend.database.db import request_transaction
from tests.support.console_accounts import API, assert_contract_error, issue_session_headers
from tests.support.console_actions import cancel_run, clean_up_run, stop_run
from tests.support.console_execution import (
    World,
    build_world,
    deny_permission,
    in_another_project,
    leave_project,
    next_round,
    other_member,
    place_attempt,
    queued_world,
    replace_pc,
    request_new_attempt,
    send_control,
)
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.console_inbox import (
    change_item,
    end_run,
    inbox_signals,
    read_home,
    read_inbox,
    store_item,
    stored_items,
)
from tests.support.contract_tables import HOME_INBOX
from tests.support.evidence_uploads import declared_files, fail_upload, result_with
from tests.support.execution_reports import (
    closure_rows,
    confirmation_body,
    ended_report,
    given_offer,
    granted_run,
    late_confirmation,
    ran_report,
    start_task,
    unconfirmed_report,
)
from tests.support.project_locks import ordered_behind_row_lock
from tests.support.stored_runs import place_run

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine, Generator

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from backend.app.console.domain.environment import Connection
    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]
type Send = Callable[[], Coroutine[Any, Any, Any]]


def _sign_pages(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    signing = replace(app.state.audit_cursor_settings, cursor_key=b'synthetic-page-key')
    monkeypatch.setattr(app.state, 'audit_cursor_settings', signing)


async def _running(person: Person, project: UUID, isolated_db: Factory) -> tuple[World, UUID]:
    world = await queued_world(person, project)
    [(run_id, _, _)] = await world.runs()
    await place_run(isolated_db, person, run_id, 'executing')
    return world, run_id


async def _failed(person: Person, project: UUID, isolated_db: Factory) -> tuple[World, UUID, str]:
    """One run that failed, and the item it delivered to its requester."""
    world, run_id = await _running(person, project, isolated_db)
    await end_run(person, isolated_db, run_id, 'timeout')
    [item] = (await read_inbox(person, project))['items']
    return world, run_id, item['itemId']


@pytest.mark.parametrize(
    ('numbers', 'ended', 'shown', 'open_count'),
    [(row[1], row[2], row[7], row[6]) for row in HOME_INBOX['home_rounds'] if row[0] == '2.6'],
)
async def test_the_home_round_table(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    *,
    numbers: list[int],
    ended: list[int],
    shown: list[int],
    open_count: int,
) -> None:
    """Show the newest rounds and the newest ones in progress, and count all that are in progress."""
    worlds: dict[int, World] = {}
    for number in sorted(numbers):
        worlds[number] = (
            await next_round(person, worlds[1], f'Round {number}', worlds[1].cases)
            if worlds
            else await build_world(person, project)
        )
    # A round whose every case ended is no longer in progress.
    for number in ended:
        await place_attempt(worlds[number], isolated_db, 0, 'recorded', verdict='PASS')

    view = await read_home(person, project)

    assert [found['roundNo'] for found in view['rounds']] == shown
    assert view['openRoundCount'] == open_count


@pytest.mark.parametrize(
    ('cause', 'stopped', 'finalized', 'creates'),
    [row[:4] for row in HOME_INBOX['execution_failed_items']],
)
async def test_the_failure_table(
    person: Person, project: UUID, isolated_db: Factory, *, cause: str, stopped: bool, finalized: bool, creates: bool
) -> None:
    """Deliver an end without a verdict that the requester did not choose, and nothing else."""
    world, run_id = await _running(person, project, isolated_db)

    await end_run(person, isolated_db, run_id, cause, stop_requested=stopped, round_finalized=finalized)

    view = await read_inbox(person, project)
    assert await stored_items(isolated_db) == (
        [(person.owner_id, 'execution_failed', run_id, False, False)] if creates else []
    )
    assert await inbox_signals(isolated_db) == [person.owner_id] * (1 + creates)  # The first is the new round's.
    assert view['inbox']['actionRequiredCount'] == creates
    if creates:
        [item] = view['items']
        assert (item['abortCause'], item['runId'], item['roundId']) == (cause, str(run_id), world.round_id)
        assert item['target'] == {'roundNo': 1, 'tcKey': 'QA-001', 'tcName': 'Login 0', 'attemptNo': 1}


async def _denied(person: Person, project: UUID, _administrator: UUID) -> Send:
    _, given = await given_offer(person, project)
    await deny_permission(person)
    return lambda: start_task(person, given, request_id='start')


async def _refused_before_start(person: Person, project: UUID, _administrator: UUID) -> Send:
    _, given = await given_offer(person, project)
    return lambda: send_control(person, 'tasks.result', ended_report(given, reason='spawn_failed'))


async def _not_started_after_grant(person: Person, project: UUID, _administrator: UUID) -> Send:
    _, given = await granted_run(person, project)
    return lambda: send_control(person, 'tasks.result', ended_report(given))


async def _timed_out(person: Person, project: UUID, _administrator: UUID) -> Send:
    _, given = await granted_run(person, project)
    report = ran_report(given, state='timed_out', output={})
    return lambda: send_control(person, 'tasks.result', report)


async def _last_file(person: Person, project: UUID, _administrator: UUID) -> Send:
    _, given = await granted_run(person, project)
    files = declared_files(given)[:1]
    await send_control(person, 'tasks.result', result_with(given, files, observed_model='another-model'))
    return lambda: fail_upload(person, given, files[0])


async def _late_confirmation(person: Person, project: UUID, _administrator: UUID) -> Send:
    _, given = await granted_run(person, project)
    await send_control(person, 'tasks.result', unconfirmed_report(given))
    body = confirmation_body(late_confirmation(given, 4, observed_at='2026-12-23T01:00:59.000Z'))
    return lambda: send_control(person, 'tasks.reconcile', body)


async def _replaced(person: Person, project: UUID, administrator: UUID) -> Send:
    await granted_run(person, project)
    return await replace_pc(person, project, administrator)


@pytest.mark.parametrize(
    'ending',
    [_denied, _refused_before_start, _not_started_after_grant, _timed_out, _last_file, _late_confirmation, _replaced],
    ids=lambda ending: ending.__name__.strip('_'),
)
async def test_every_path_that_ends_a_run_delivers_it_once(
    person: Person,
    project: UUID,
    administrator: UUID,
    isolated_db: Factory,
    ending: Callable[[Person, UUID, UUID], Coroutine[Any, Any, Send]],
) -> None:
    """Deliver in the ending commit, and once however often the message that ended it is sent."""
    send = await ending(person, project, administrator)

    await send()

    [(cause, _, _)] = await closure_rows(isolated_db)
    async with isolated_db() as db:
        run_id = await db.scalar(select(run_model.Run.id))
    assert await stored_items(isolated_db) == [(person.owner_id, 'execution_failed', run_id, False, False)]
    [item] = (await read_inbox(person, project))['items']
    assert item['abortCause'] == cause
    signals = await inbox_signals(isolated_db)
    # A replacement cannot be exchanged twice.
    if ending is not _replaced:
        await send()
        assert len(await stored_items(isolated_db)) == 1
        assert await inbox_signals(isolated_db) == signals


@pytest.mark.parametrize('action', ['cancel', 'stop', 'cleanup', 'stop_then_replace'])
async def test_an_end_a_person_chose_delivers_nothing(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory, action: str
) -> None:
    """Say nothing of a run its requester or a colleague ended on purpose."""
    if action == 'cancel':
        world = await queued_world(person, project)
        [(run_id, _, _)] = await world.runs()
        assert (await cancel_run(person.client, person.headers, run_id)).status_code == 200
    else:
        _, given = await granted_run(person, project)
        run_id = UUID(given['attempt_id'])
        if action == 'cleanup':
            person.clock[0] += timedelta(seconds=90)
            response = await clean_up_run(person.client, person.headers, run_id)
            assert response.status_code == 200, response.text
        else:
            assert (await stop_run(person.client, person.headers, run_id)).status_code == 202
            if action == 'stop':
                await send_control(person, 'tasks.result', ran_report(given, state='canceled', output={}))
            else:
                await (await replace_pc(person, project, administrator))()

    async with isolated_db() as db:
        assert (await db.get_one(run_model.Run, run_id)).status == 'aborted'
    assert await stored_items(isolated_db) == []


async def test_a_new_attempt_by_anyone_resolves_the_item_of_the_one_before(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Resolve in the accepting commit, tell the earlier requester and keep the item among the done ones."""
    world, _, item_id = await _failed(person, project, isolated_db)
    assert (await change_item(person, project, item_id, {'snoozed': True})).status_code == 200
    other, seen = await other_member(person, project, isolated_db)
    signals = await inbox_signals(isolated_db)

    await request_new_attempt(world, other.headers, seen)

    assert await inbox_signals(isolated_db) == [*signals, person.owner_id]
    view = await read_inbox(person, project, tab='done')
    assert [(item['itemId'], item['resolved']) for item in view['items']] == [(item_id, True)]
    assert (view['inbox']['actionRequiredCount'], view['inbox']['snoozedCount']) == (0, 0)
    unchanged = await change_item(person, project, item_id, {'snoozed': False})
    assert (unchanged.status_code, unchanged.json()['tab']) == (200, 'done')
    assert await inbox_signals(isolated_db) == [*signals, person.owner_id]


@pytest.mark.parametrize(('withdrawn', 'resolved', 'completed', 'snoozed', 'tab'), HOME_INBOX['inbox_tabs'])
async def test_the_tab_table(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    *,
    withdrawn: bool,
    resolved: bool,
    completed: bool,
    snoozed: bool,
    tab: str | None,
) -> None:
    """Show each item in one tab at most, resolution before completion before snoozing."""
    world = await build_world(person, project)
    marks = tuple(name for name, held in (('completed', completed), ('snoozed', snoozed)) if held)
    item = await store_item(
        isolated_db,
        person,
        project,
        'notice',
        grade='info',
        round_id=world.round_id,
        state=marks,
        resolved=resolved,
        withdrawn=withdrawn,
    )

    shown = {name: (await read_inbox(person, project, tab=name))['items'] for name in ('inbox', 'snoozed', 'done')}

    assert [name for name, items in shown.items() if items] == ([tab] if tab else [])
    if tab:
        assert [entry['itemId'] for entry in shown[tab]] == [str(item)]


async def _seed(person: Person, project: UUID, isolated_db: Factory, kind: str) -> dict[str, Any]:
    """Make what an item of this kind points at, and say how to store it."""
    if kind == 'wait_stalled':
        await queued_world(person, project)
        return {'subject': project}
    if kind == 'notice':
        world = await build_world(person, project)
        return {'round_id': world.round_id, 'grade': 'info'}
    _, run_id = await _running(person, project, isolated_db)
    # An end of a finalized round delivers nothing, so the item under test is the only one.
    await end_run(person, isolated_db, run_id, 'timeout', round_finalized=True)
    return {'subject': run_id}


@pytest.mark.parametrize(
    ('kind', 'visible', 'resolved', 'state', 'body', 'answer', 'new_state', 'tab', 'signalled'),
    HOME_INBOX['inbox_changes'],
)
async def test_the_change_table(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    *,
    kind: str,
    visible: bool,
    resolved: bool,
    state: list[str],
    body: dict[str, bool],
    answer: str,
    new_state: list[str],
    tab: str | None,
    signalled: int,
) -> None:
    """Change one mark of one item, or answer why not."""
    stored = await _seed(person, project, isolated_db, kind)
    item = await store_item(
        isolated_db, person, project, kind, state=tuple(state), resolved=resolved, withdrawn=not visible, **stored
    )
    signals = await inbox_signals(isolated_db)

    response = await change_item(person, project, item, body)

    if answer in {'NOT_FOUND', 'INVALID_STATE'}:
        assert_contract_error(response, 404 if answer == 'NOT_FOUND' else 409, answer)
    else:
        assert response.status_code == 200, response.text
        assert (response.json()['tab'], response.json()['unread']) == (tab, 'read' not in new_state)
        assert response.json().get('resolved', False) == resolved
    async with isolated_db() as db:
        assert (await db.get_one(InboxItem, item)).updated_at == person.clock[0]
    assert await inbox_signals(isolated_db) == [*signals, *[person.owner_id] * signalled]


@pytest.mark.parametrize(
    'body',
    [
        {},
        {'read': False},
        {'read': 1},
        {'read': None},
        {'snoozed': 'yes'},
        {'snoozed': True, 'completed': True},
        {'done': True},
    ],
)
async def test_one_mark_is_changed_at_a_time(
    person: Person, project: UUID, isolated_db: Factory, body: dict[str, Any]
) -> None:
    """Refuse a body that does not name exactly one mark and its new value."""
    _, _, item_id = await _failed(person, project, isolated_db)

    assert_contract_error(await change_item(person, project, item_id, body), 422, 'INVALID_PAYLOAD')


async def test_an_item_one_may_not_see_does_not_show_that_it_exists(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """Answer alike for another person's item, another project's and one in a project no longer readable."""
    world, _, item_id = await _failed(person, project, isolated_db)
    other, _ = await other_member(person, project, isolated_db)
    elsewhere = await in_another_project(person, world)
    body = {'read': True}

    assert_contract_error(await change_item(other, project, item_id, body), 404, 'NOT_FOUND')
    assert_contract_error(await change_item(person, elsewhere.project_id, item_id, body), 404, 'NOT_FOUND')
    assert (await read_inbox(other, project))['items'] == []
    assert (await read_inbox(person, elsewhere.project_id))['items'] == []
    async with isolated_db.begin() as db:
        db.add(AccountPermission(account_id=other.owner_id, code='console.qa.read', effect='deny'))
    # Whoever may not read QA work is told so, as the inbox itself tells them.
    assert_contract_error(await change_item(other, project, item_id, body), 403, 'SCOPE_DENIED')

    await leave_project(person)
    assert_contract_error(await change_item(person, project, item_id, body), 404, 'NOT_FOUND')
    response = await person.client.get(f'/api/v1/console/projects/{project}/inbox', headers=person.headers)
    assert_contract_error(response, 404, 'NOT_FOUND')

    # What was delivered is kept, and shows again once the access is back.
    async with isolated_db.begin() as db:
        db.add(AccountProject(account_id=person.owner_id, project_id=project))
    assert [item['itemId'] for item in (await read_inbox(person, project))['items']] == [item_id]
    admin = await issue_session_headers(person.sessions, administrator)
    assert (await read_inbox(person, project, headers=admin))['items'] == []


@pytest.mark.parametrize(('user', 'scope', 'released', 'total', 'preview'), HOME_INBOX['personal_counts'])
async def test_the_personal_count_table(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    *,
    user: str,
    scope: str,
    released: int | None,
    total: int,
    preview: list[int],
) -> None:
    """Count what needs the person's action in the project, the same on every screen that says it."""
    first = await queued_world(person, project, 10)
    second = await in_another_project(person, first, case_count=1)
    assert (await second.send([second.item()], key=str(uuid4()))).status_code == 202
    other, _ = await other_member(person, project, isolated_db)
    async with isolated_db.begin() as db:
        db.add(AccountProject(account_id=other.owner_id, project_id=second.project_id))
    people = {'a': person, 'b': other}
    worlds = {'p': first, 'q': second}
    async with isolated_db() as db:
        query = select(round_model.RoundCase.project_id, run_model.Run.id).join(
            run_model.Run, run_model.Run.case_id == round_model.RoundCase.id
        )
        runs: dict[UUID, list[UUID]] = {}
        for project_id, run_id in await db.execute(query):
            runs.setdefault(project_id, []).append(run_id)
    # One row of the table is the same item joined twice.
    rows = {row[0]: row[1:] for row in HOME_INBOX['personal_items']}
    for number, (who, where, tab, grade, accessible) in rows.items():
        kind = 'judgment' if grade == 'action_required' else 'notice'
        project_runs = runs[worlds[where].project_id]
        await store_item(
            isolated_db,
            person,
            worlds[where].project_id,
            kind,
            project_runs[number % len(project_runs)] if kind == 'judgment' else None,
            recipient=people[who].owner_id,
            item_id=UUID(int=number),
            grade=grade,
            state={'snoozed': ('snoozed',), 'done': ('completed',)}.get(tab, ()),
            round_id=worlds[where].round_id,
            # The project is all the access a target needs, so an item out of reach is one taken back.
            withdrawn=not accessible,
        )
    reader = people[user]
    target = worlds[scope].project_id
    if released is not None:
        assert (await change_item(reader, target, UUID(int=released), {'snoozed': False})).status_code == 200

    view = await read_inbox(reader, target)

    assert view['inbox']['actionRequiredCount'] == total
    assert [item['itemId'] for item in view['inbox']['preview']] == [str(UUID(int=n)) for n in preview]
    assert (await read_inbox(reader, target, tab='summary'))['inbox'] == view['inbox']
    assert (await read_home(reader, target))['inbox'] == view['inbox']


async def test_completing_and_resolving_at_once_leave_one_done_item(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Order the completion, which came first, and the new attempt on the person's account."""
    world, _, item_id = await _failed(person, project, isolated_db)

    completed, accepted = await ordered_behind_row_lock(
        isolated_db,
        'inbox_item',
        UUID(item_id),
        lambda: change_item(person, project, item_id, {'completed': True}),
        lambda: world.send([world.item(0, expected=1)], key=str(uuid4())),
    )

    assert completed.status_code == 200, completed.text
    assert accepted.json()['items'][0]['state'] == 'accepted', accepted.text
    [item] = (await read_inbox(person, project, tab='done'))['items']
    assert (item['itemId'], item['resolved']) == (item_id, True)


async def test_resolving_first_leaves_the_completion_nothing_to_change(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Answer the later completion with the resolved item."""
    world, _, item_id = await _failed(person, project, isolated_db)

    accepted, completed = await ordered_behind_row_lock(
        isolated_db,
        'inbox_item',
        UUID(item_id),
        lambda: world.send([world.item(0, expected=1)], key=str(uuid4())),
        lambda: change_item(person, project, item_id, {'completed': True}),
    )

    assert accepted.json()['items'][0]['state'] == 'accepted', accepted.text
    assert (completed.status_code, completed.json()['resolved']) == (200, True)
    async with isolated_db() as db:
        state = (await db.scalars(select(InboxState))).all()
    assert state == []


@pytest.mark.parametrize('end_first', [True, False], ids=['end-first', 'request-first'])
async def test_a_new_request_and_the_end_of_the_attempt_before_it_do_not_leave_both_open(
    person: Person, project: UUID, isolated_db: Factory, *, end_first: bool
) -> None:
    """Either the request follows the end and resolves its item, or it is refused and the item stays."""
    world, given = await granted_run(person, project)

    async def end() -> Any:
        return await send_control(person, 'tasks.result', ran_report(given, state='timed_out', output={}))

    async def request() -> Any:
        return await world.send([world.item(0, expected=1)], key=str(uuid4()))

    order = (end, request) if end_first else (request, end)
    # Both lock the attempt's row, and the one that waits for it holds the account that the other needs.
    answers = await ordered_behind_row_lock(isolated_db, 'run', UUID(given['attempt_id']), *order)

    accepted = answers[1 if end_first else 0].json()['items'][0]['state']
    [(_, _, _, resolved, _)] = await stored_items(isolated_db)
    assert (accepted, resolved) == (('accepted', True) if end_first else ('rejected', False))


async def test_an_end_that_is_rolled_back_leaves_no_item_or_signal(
    person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Commit the item with the end of the run or not at all."""
    _, given = await granted_run(person, project)
    signals = await inbox_signals(isolated_db)
    record = changes_crud.record_changes

    async def fail(*_args: object, **_kwargs: object) -> None:  # ruff:ignore[unused-async]
        raise RuntimeError('signalling failed')

    monkeypatch.setattr(changes_crud, 'record_changes', fail)
    report = ran_report(given, state='timed_out', output={})
    with pytest.raises(RuntimeError):
        await send_control(person, 'tasks.result', report)

    assert (await stored_items(isolated_db), await inbox_signals(isolated_db)) == ([], signals)
    monkeypatch.setattr(changes_crud, 'record_changes', record)
    assert (await send_control(person, 'tasks.result', report))['ok'] is True
    assert len(await stored_items(isolated_db)) == 1


async def test_a_request_that_is_rolled_back_resolves_nothing(
    person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the item open while the new attempt is not committed."""
    world, _, _ = await _failed(person, project, isolated_db)
    signals = await inbox_signals(isolated_db)

    async def fail(*_args: object, **_kwargs: object) -> None:  # ruff:ignore[unused-async]
        raise RuntimeError('signalling failed')

    monkeypatch.setattr(changes_crud, 'record_run_added', fail)

    response = await world.send([world.item(0, expected=1)], key=str(uuid4()))

    assert response.json()['items'][0]['state'] == 'pending', response.text
    [(_, _, _, resolved, _)] = await stored_items(isolated_db)
    assert (resolved, await inbox_signals(isolated_db)) == (False, signals)


async def _stalled_with_two_waits(person: Person, project: UUID, isolated_db: Factory) -> tuple[list[UUID], str]:
    """Two waiting runs and the stalled wait the PC's absence would have delivered."""
    world = await queued_world(person, project, 2)
    async with isolated_db() as db:
        query = (
            select(run_model.Run.id)
            .join(run_model.Job, run_model.Job.run_id == run_model.Run.id)
            .order_by(run_model.Job.queue_no)
        )
        runs = list(await db.scalars(query))
    item = await store_item(isolated_db, person, world.project_id, 'wait_stalled', project)
    return runs, str(item)


async def test_a_stalled_wait_points_at_the_first_in_the_queue_until_nothing_waits(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Keep the item and its marks while one run waits, then take it back from every tab."""
    [first, second], item_id = await _stalled_with_two_waits(person, project, isolated_db)

    async def shown(tab: str = 'snoozed') -> list[tuple[str, str, int]]:
        view = await read_inbox(person, project, tab=tab)
        return [(item['itemId'], item['runId'], item['waitingCount']) for item in view['items']]

    assert (await change_item(person, project, item_id, {'snoozed': True})).status_code == 200
    assert await shown() == [(item_id, str(first), 2)]
    signals = await inbox_signals(isolated_db)

    assert (await cancel_run(person.client, person.headers, first)).status_code == 200
    assert await shown() == [(item_id, str(second), 1)]
    assert await inbox_signals(isolated_db) == [*signals, person.owner_id]

    assert (await cancel_run(person.client, person.headers, second)).status_code == 200
    assert [await shown(tab) for tab in ('inbox', 'snoozed', 'done')] == [[], [], []]
    assert await inbox_signals(isolated_db) == [*signals, person.owner_id, person.owner_id]
    [(_, _, _, resolved, withdrawn)] = await stored_items(isolated_db)
    assert (resolved, withdrawn) == (False, True)


async def test_the_last_two_waits_cancelled_at_once_take_the_item_back_once(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Order the two cancellations, the later of which finds nothing waiting."""
    [first, second], _ = await _stalled_with_two_waits(person, project, isolated_db)
    signals = await inbox_signals(isolated_db)

    answers = await ordered_behind_row_lock(
        isolated_db,
        'account',
        person.owner_id,
        lambda: cancel_run(person.client, person.headers, first),
        lambda: cancel_run(person.client, person.headers, second),
    )

    assert [answer.status_code for answer in answers] == [200, 200]
    [(_, _, _, _, withdrawn)] = await stored_items(isolated_db)
    assert (withdrawn, await inbox_signals(isolated_db)) == (True, [*signals, person.owner_id, person.owner_id])


async def test_reconnecting_takes_the_stalled_wait_back(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Withdraw when the PC is heard again, and add nothing for the heartbeats after that."""
    await _stalled_with_two_waits(person, project, isolated_db)
    person.clock[0] += timedelta(seconds=90)
    await console_environment.sweep_views(person.sessions, review_dispatch_enabled=False)
    signals = await inbox_signals(isolated_db)
    [(_, _, _, _, withdrawn)] = await stored_items(isolated_db)
    assert withdrawn is False

    await person.report()
    await person.report()

    [(_, _, _, _, withdrawn)] = await stored_items(isolated_db)
    assert withdrawn is True
    assert await inbox_signals(isolated_db) == [*signals, person.owner_id]


@pytest.mark.parametrize(
    ('connection', 'heard', 'approved', 'waiting', 'opened', 'made', 'withdrawn'), HOME_INBOX['wait_stalled_items']
)
async def test_the_stalled_wait_table(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    monkeypatch: pytest.MonkeyPatch,
    *,
    connection: str,
    heard: int | None,
    approved: int,
    waiting: dict[str, int],
    opened: list[str],
    made: list[str],
    withdrawn: list[str],
) -> None:
    """Judge who is to be told after ten minutes, and take back what a reconnection or an emptied queue ends."""
    other = await in_another_project(person, await build_world(person, project))
    projects = {'p': project, 'q': other.project_id}
    items = {key: await store_item(isolated_db, person, projects[key], 'wait_stalled', projects[key]) for key in opened}
    queued = {
        projects[key]: execution_runs.Waiting(run_id=uuid4(), count=count) for key, count in waiting.items() if count
    }

    async def stored_queue(*_args: object) -> dict[UUID, execution_runs.Waiting]:  # ruff:ignore[unused-async]
        return queued

    monkeypatch.setattr(execution_runs, 'waiting_by_project', stored_queue)
    now = person.clock[0]

    async with isolated_db.begin() as db:
        if connection == 'connected':
            await console_inbox.withdraw_stalled(db, person.owner_id, now)
        else:
            left = [RunChange(projects[key], uuid4(), 2, left_waiting=True) for key in opened]
            await console_inbox.note_runs(db, person.owner_id, left, now)
        await console_inbox.deliver_stalled(
            db,
            person.owner_id,
            cast('Connection', connection),
            heard_at=None if heard is None else now - timedelta(seconds=heard),
            approved_at=now - timedelta(seconds=approved),
            now=now,
        )

    async with isolated_db() as db:
        rows = {row.id: row for row in await db.scalars(select(InboxItem))}
    names = {project_id: key for key, project_id in projects.items()}
    assert sorted(names[row.project_id] for key, row in rows.items() if key not in items.values()) == made
    assert [key for key, item in items.items() if rows[item].withdrawn_at] == withdrawn


@dataclass(frozen=True)
class _Commit:
    """One side of a race: what sends it, and the call it is stopped at while it holds what it locked before."""

    send: Send
    hold: tuple[object, str]


type Check = Callable[[Any, Any], Coroutine[Any, Any, None]]


async def _overlapping(
    isolated_db: Factory, monkeypatch: pytest.MonkeyPatch, first: _Commit, second: _Commit
) -> tuple[Any, Any]:
    """Stop the first commit part way, run the second until it ends or waits for the first, then let both finish."""
    owner, name = first.hold
    held, release = asyncio.Event(), asyncio.Event()
    call = getattr(owner, name)

    async def hold_once(*args: object, **kwargs: object) -> object:
        if not held.is_set():
            held.set()
            await release.wait()
        return await call(*args, **kwargs)

    monkeypatch.setattr(owner, name, hold_once)
    blocked = text(
        'SELECT count(*) FROM pg_stat_activity '
        'WHERE datname = current_database() AND cardinality(pg_blocking_pids(pid)) > 0'
    )
    async with asyncio.timeout(20), asyncio.TaskGroup() as group:
        leading = group.create_task(first.send())
        await held.wait()
        following = group.create_task(second.send())
        async with isolated_db() as watch:
            while not following.done() and not await watch.scalar(blocked):
                await asyncio.sleep(0.01)
                await watch.rollback()
        release.set()
    return leading.result(), following.result()


def _sweeping(person: Person) -> _Commit:
    """The five second check, stopped with the daemon owner and the runs locked and nothing delivered yet."""
    send = partial(console_environment.sweep_views, person.sessions, review_dispatch_enabled=False)
    return _Commit(send, (console_inbox, 'deliver_stalled'))


async def _check_and_request(person: Person, project: UUID, isolated_db: Factory) -> tuple[_Commit, _Commit, Check]:
    world = await queued_world(person, project)
    person.clock[0] += timedelta(seconds=600)
    request = _Commit(partial(world.send, [world.item(0, expected=1)], key=str(uuid4())), (user_daemon, 'lock_view'))

    async def check(_swept: object, answer: Any) -> None:
        # A PC that is gone takes no new run, after the request locked all it would have changed.
        assert answer.json()['items'][0]['state'] == 'rejected', answer.text
        assert [kind for _, kind, *_ in await stored_items(isolated_db)] == ['wait_stalled']

    return _sweeping(person), request, check


async def _completion_and_rerun(
    person: Person, project: UUID, isolated_db: Factory, *, by_another: bool
) -> tuple[_Commit, _Commit, Check]:
    world, _, item_id = await _failed(person, project, isolated_db)
    headers, seen = person.headers, None
    if by_another:
        other, seen = await other_member(person, project, isolated_db)
        headers = other.headers
    completion = _Commit(
        partial(change_item, person, project, item_id, {'completed': True}), (inbox_crud, 'write_state')
    )
    send = (
        partial(request_new_attempt, world, headers, seen)
        if seen
        else partial(world.send, [world.item(0, expected=1)], key=str(uuid4()))
    )

    async def check(completed: Any, _requested: object) -> None:
        assert completed.status_code == 200, completed.text
        [item] = (await read_inbox(person, project, tab='done'))['items']
        assert (item['itemId'], item['resolved']) == (item_id, True)

    return completion, _Commit(send, (changes_crud, 'record_run_added')), check


async def _delivery_to_another_and_their_write(
    person: Person, project: UUID, isolated_db: Factory
) -> tuple[_Commit, _Commit, Check]:
    """Replay the order of a result delivered to another person, which no route of this server does yet."""
    _, run_id = await _running(person, project, isolated_db)
    other, _ = await other_member(person, project, isolated_db)
    mine, theirs, now = person.owner_id, other.owner_id, person.clock[0]

    async def deliver() -> None:
        async with request_transaction(person.sessions) as db:
            await accounts.lock_accounts(db, [mine])
            await user_daemon.lock_view(db, mine)
            await actions_crud.lock_run(db, run_id)
            await inbox_crud.add_failures(db, [(project, theirs, run_id)], now)
            await changes_crud.record_changes(db, [], {theirs}, now)

    async def write() -> None:
        async with request_transaction(person.sessions) as db:
            await accounts.lock_accounts(db, [theirs])
            await actions_crud.lock_run(db, run_id)
            await changes_crud.record_changes(db, [], {theirs}, now)

    async def check(_delivered: object, _written: object) -> None:
        assert await stored_items(isolated_db) == [(theirs, 'execution_failed', run_id, False, False)]

    return _Commit(deliver, (inbox_crud, 'add_failures')), _Commit(write, (actions_crud, 'lock_run')), check


async def _check_and_catalog_save(
    person: Person, project: UUID, isolated_db: Factory
) -> tuple[_Commit, _Commit, Check]:
    await queued_world(person, project)
    person.clock[0] += timedelta(seconds=600)
    tool = {'name': 'Inspect', 'purpose': 'Inspect layout', 'requiresBrowserSession': True, 'bodyMarkdown': 'Open it.'}
    send = partial(person.client.post, f'{API}/projects/{project}/tools', json=tool, headers=person.headers)

    async def check(_swept: object, saved: Any) -> None:
        assert saved.status_code == 201, saved.text
        assert [kind for _, kind, *_ in await stored_items(isolated_db)] == ['wait_stalled']

    return _sweeping(person), _Commit(send, (catalog_tools, 'create_tool')), check


_RACES = {
    '멈춘 대기 점검과 접수': _check_and_request,
    '완료와 새 시도 접수': partial(_completion_and_rerun, by_another=False),
    '완료와 다른 사람의 재실행': partial(_completion_and_rerun, by_another=True),
    '담당자에게 보내는 결과와 담당자의 쓰기': _delivery_to_another_and_their_write,
    '멈춘 대기 점검과 카탈로그 저장': _check_and_catalog_save,
}


@pytest.mark.parametrize('swapped', [False, True], ids=['as-listed', 'swapped'])
@pytest.mark.parametrize('race', [row[0] for row in HOME_INBOX['inbox_lock_races']])
async def test_the_lock_race_table(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    monkeypatch: pytest.MonkeyPatch,
    *,
    race: str,
    swapped: bool,
) -> None:
    """Commit both sides at once, whichever starts, without either being given up to a deadlock."""
    one, two, check = await _RACES[race](person, project, isolated_db)

    if swapped:
        second, first = await _overlapping(isolated_db, monkeypatch, two, one)
    else:
        first, second = await _overlapping(isolated_db, monkeypatch, one, two)

    await check(first, second)


@pytest.mark.parametrize('check_first', [True, False], ids=['check-first', 'reconnection-first'])
async def test_the_ten_minute_check_and_a_reconnection_at_once_leave_no_open_wait(
    person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch, *, check_first: bool
) -> None:
    """Deliver and then take back, or find the PC already busy reconnecting and deliver nothing."""
    await queued_world(person, project)
    person.clock[0] += timedelta(seconds=600)
    check = _sweeping(person)
    reconnection = _Commit(person.report, (user_daemon, 'save_view'))

    order = (check, reconnection) if check_first else (reconnection, check)
    await _overlapping(isolated_db, monkeypatch, *order)

    withdrawn = [withdrawn for *_, withdrawn in await stored_items(isolated_db)]
    assert withdrawn == ([True] if check_first else [])


@pytest.mark.parametrize('check_first', [True, False], ids=['check-first', 'cancellation-first'])
async def test_the_ten_minute_check_and_the_last_cancellation_at_once_leave_no_open_wait(
    person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch, *, check_first: bool
) -> None:
    """Deliver and then take back, or find the queue being emptied and deliver nothing."""
    world = await queued_world(person, project)
    [(run_id, _, _)] = await world.runs()
    person.clock[0] += timedelta(seconds=600)
    check = _sweeping(person)
    # Stopped once the run has ended and before the stalled wait is counted again.
    cancellation = _Commit(partial(cancel_run, person.client, person.headers, run_id), (task_claims, 'signal'))

    order = (check, cancellation) if check_first else (cancellation, check)
    answers = await _overlapping(isolated_db, monkeypatch, *order)
    cancelled = answers[1 if check_first else 0]
    assert cancelled.status_code == 200, cancelled.text
    # A check that found the owner locked comes round again.
    await check.send()

    withdrawn = [withdrawn for *_, withdrawn in await stored_items(isolated_db)]
    assert withdrawn == ([True] if check_first else [])


@contextmanager
def _traffic(isolated_db: Factory) -> Generator[list[int]]:
    """The rows each read statement returns."""
    engine = isolated_db.kw['bind'].engine
    rows: list[int] = []

    def record(_connection: object, cursor: Any, statement: str, *_rest: object) -> None:
        if statement.lstrip().startswith(('SELECT', 'WITH')):
            rows.append(cursor.rowcount)

    event.listen(engine, 'after_cursor_execute', record)
    try:
        yield rows
    finally:
        event.remove(engine, 'after_cursor_execute', record)


async def _fill(isolated_db: Factory, person: Person, project: UUID, round_id: str, count: int) -> None:
    """Many notices, half of them done, each a second older than the one before."""
    rows = [
        {
            'id': uuid4(),
            'project_id': project,
            'recipient_id': person.owner_id,
            'kind': 'notice',
            'subject_id': uuid4(),
            'notice_code': 'round_ready',
            'round_id': UUID(round_id),
            'grade': 'info',
            'updated_at': person.clock[0] - timedelta(seconds=number),
            'resolved_at': person.clock[0] if number % 2 else None,
        }
        for number in range(count)
    ]
    async with isolated_db.begin() as db:
        await db.execute(insert(InboxItem), rows)


async def test_telling_of_many_ended_runs_takes_no_more_statements(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Deliver all the failures of one commit and recount the stalled wait once."""
    await queued_world(person, project)
    await store_item(isolated_db, person, project, 'wait_stalled', project)
    engine = isolated_db.kw['bind'].engine

    async def statements(runs: int) -> int:
        ended = Ending(person.owner_id, 'timeout')
        changes = [RunChange(project, uuid4(), 2, ended=ended, left_waiting=True) for _ in range(runs)]
        sent: list[str] = []

        def record(_connection: object, _cursor: object, statement: str, *_rest: object) -> None:
            sent.append(statement)

        async with isolated_db.begin() as db:
            event.listen(engine, 'before_cursor_execute', record)
            try:
                await console_inbox.note_runs(db, person.owner_id, changes, person.clock[0])
            finally:
                event.remove(engine, 'before_cursor_execute', record)
        return len(sent)

    assert await statements(1) == await statements(50)
    assert len(await stored_items(isolated_db)) == 52


async def test_the_pages_of_a_tab_hold_every_item_once(
    person: Person, project: UUID, isolated_db: Factory, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read fifty at a time with a key that answers only its own tab."""
    _sign_pages(app, monkeypatch)
    world = await build_world(person, project)
    await _fill(isolated_db, person, project, world.round_id, 230)

    seen: list[str] = []
    after: dict[str, str] = {}
    sizes = []
    while True:
        view = await read_inbox(person, project, None, **after)
        sizes.append(len(view['items']))
        seen += [item['itemId'] for item in view['items']]
        if view['nextPage'] is None:
            break
        after = {'pageAfter': view['nextPage']}

    assert (sizes, len(set(seen))) == ([50, 50, 15], 115)
    first = (await read_inbox(person, project))['nextPage']
    for params in ({'tab': 'done', 'pageAfter': first}, {'tab': 'summary', 'pageAfter': first}, {'pageAfter': 'x'}):
        response = await person.client.get(
            f'/api/v1/console/projects/{project}/inbox', params=params, headers=person.headers
        )
        assert_contract_error(response, 422, 'INVALID_PAYLOAD')


async def test_thousands_of_items_and_a_hundred_rounds_take_no_more_queries_or_rows(
    person: Person, project: UUID, isolated_db: Factory, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Count in the database and read only what is shown."""
    _sign_pages(app, monkeypatch)
    world = await build_world(person, project)
    await place_attempt(world, isolated_db, 0, 'executing')
    # Half of them are done, so the first page is already full and says that another follows.
    await _fill(isolated_db, person, project, world.round_id, 200)

    async def traffic() -> list[tuple[int, int]]:
        measured = []
        for read in (lambda: read_inbox(person, project), lambda: read_home(person, project)):
            with _traffic(isolated_db) as rows:
                await read()
            measured.append((len(rows), sum(rows)))
        return measured

    for number in range(5):
        await next_round(person, world, f'Early {number}', world.cases)
    [few_inbox, few_home] = await traffic()
    await _fill(isolated_db, person, project, world.round_id, 4800)
    async with isolated_db.begin() as db:
        first = await db.get_one(Round, UUID(world.round_id))
        db.add_all(
            Round(
                id=uuid4(),
                project_id=project,
                no=number,
                created_by=first.created_by,
                created_at=first.created_at,
                last_activity_at=first.created_at,
                sut_urls=first.sut_urls,
                sut_version=first.sut_version,
                account_snapshot_ref={},
                assignee_version=1,
                version=1,
                status='in_progress',
            )
            for number in range(7, 101)
        )
        await db.flush()
        await db.execute(
            insert(RoundAssignee),
            [
                {
                    'round_id': key,
                    'user_id': person.owner_id,
                    'assigned_at': first.created_at,
                    'assigned_by': person.owner_id,
                }
                for key in await db.scalars(select(Round.id).where(Round.no >= 7))
            ],
        )
    [many_inbox, many_home] = await traffic()

    assert many_inbox == few_inbox
    assert many_home[0] == few_home[0]
    # Five rounds at most, however many there are.
    assert many_home[1] <= few_home[1] + 5
    assert len((await read_home(person, project))['rounds']) <= 5
    assert many_inbox[1] < 100
