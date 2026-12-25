"""Allow each offered run to start once, and end what never started, against real PostgreSQL."""

import asyncio
import json

from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

import pytest

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from backend.app.execution.domain import job_spec
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import runs as run_model
from tests.support.console_accounts import API, assert_contract_error
from tests.support.console_actions import cancel_run
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import (
    assignment_rows,
    claim_work,
    deny_permission,
    disable_account,
    disconnect_pc,
    job_rows,
    leave_project,
    link_account,
    queued_world,
    remove_from_project,
    replace_pc,
    send_control,
)
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.contract_tables import DISPATCH
from tests.support.daemon_control import WebSocketClient
from tests.support.daemon_owner import Owner
from tests.support.daemon_pairing import example_step
from tests.support.execution_reports import (
    closure_rows,
    ended_report,
    finalize_change,
    finalize_rounds,
    given_offer,
    held_report,
    project_signals,
    run_rows,
    start_task,
    task_key,
    while_round_held,
)
from tests.support.project_locks import ordered_behind_row_lock

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Coroutine

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]
type _Change = Callable[[], Coroutine[Any, Any, Any]]
type _Prepare = Callable[[Person, UUID, UUID], Coroutine[Any, Any, _Change]]


async def _launches(isolated_db: Factory) -> list[tuple[str, int]]:
    async with isolated_db() as db:
        return [(str(row.job_id), row.assignment_no) for row in await db.scalars(select(dispatch_model.Launch))]


async def _decision(isolated_db: Factory) -> tuple[str | None, str | None]:
    async with isolated_db() as db:
        offer = (await db.scalars(select(dispatch_model.Assignment))).one()
        return offer.start_decision, offer.start_reason


_EXAMPLES = {
    # The requests lost on the way are left out, as the server never saw them.
    'task-start-recovery.json': [
        'claim-lost',
        'claim-restore',
        'hello-again',
        'reconcile-not-seen',
        'start-first',
        'hello-last',
        'reconcile-granted',
        'grant-lost',
    ],
    # The files that follow the result are not received yet.
    'task-conflict.json': [
        'claim',
        'wrong-spec',
        'start',
        'second-grant',
        'running',
        'same-seq-other-body',
        'old-dispatch',
        'result',
        'other-result',
    ],
    'task-success.json': ['claim', 'start', 'running', 'result', 'result-replayed'],
}


@pytest.fixture
async def exchange(
    app: FastAPI, person: Person, transport: Literal['https', 'wss']
) -> AsyncGenerator[Callable[[dict[str, Any]], Coroutine[Any, Any, Any]]]:
    """Send one control message over the transport under test."""
    headers = {'Authorization': f'Bearer {person.token}'}
    if transport == 'https':

        async def post(payload: dict[str, Any]) -> Any:
            return (await person.client.post('/v1/control', json=payload, headers=headers)).json()

        yield post
        return
    socket = await WebSocketClient.connect(app, headers=headers)
    assert isinstance(socket, WebSocketClient), socket
    async with socket:
        yield socket.request


@pytest.mark.parametrize('transport', ['https', 'wss'])
@pytest.mark.parametrize('example', _EXAMPLES)
async def test_the_examples_are_answered_as_written(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    exchange: Callable[[dict[str, Any]], Coroutine[Any, Any, Any]],
    example: str,
) -> None:
    """Replay the example's requests and compare every answer, over both transports."""
    await queued_world(person, project)
    steps = [example_step(example, name) for name in _EXAMPLES[example]]
    spec = json.loads(
        json.dumps(steps[0]['response']['body']['assignments'][0]['job_spec']).replace('${account_ref}', 'U1')
    )
    offered = steps[0]['response']['body']['assignments'][0]['dispatch_gen']
    async with isolated_db.begin() as db:
        job = (await db.scalars(select(run_model.Job))).one()
        job.spec, job.spec_fingerprint = spec, job_spec.fingerprint(spec)
        names = {'"T1"': f'"{job.id}"', '"A1"': f'"{job.run_id}"', '${account_ref}': 'U1'}
        # The example names its steps itself.
        for step in spec['input']['steps']:
            number = step['artifact_ids'][0].removeprefix('s').split('-')[0]
            await db.execute(
                update(run_model.RunStep).where(run_model.RunStep.step_id == number).values(step_id=step['step_id'])
            )
    # The example's offer is the first one here, and whichever other number it names is not.
    generations = {offered: 1, 1: offered}

    session = person.session_id
    for step in steps:
        written = json.dumps(step)
        for name, actual in names.items():
            written = written.replace(name, actual)
        step = json.loads(written)
        request, expected = step['request'], step['response']
        for body in (request['body'], expected.get('body', {})):
            for named in (body, *body.get('assignments', ())):
                if 'dispatch_gen' in named:
                    named['dispatch_gen'] = generations.get(named['dispatch_gen'], named['dispatch_gen'])
        if request['op'] != 'session.hello':
            request['session_id'] = session

        answer = await exchange(request)

        assert answer['ok'] is expected['ok'], (step['id'], answer)
        if request['op'] == 'session.hello':
            session = answer['body']['session_id']
        elif expected['ok']:
            assert answer['body'] == expected['body'], step['id']
        else:
            assert answer['error'] == expected['error'], step['id']

    assert len(await _launches(isolated_db)) == 1
    lost = example == 'task-start-recovery.json'
    assert [status for status, _, _ in await run_rows(isolated_db)] == ['aborted' if lost else 'running']
    assert await closure_rows(isolated_db) == ([('grant_lost', None, None)] if lost else [])


async def test_one_start_is_granted_however_the_requests_race(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Give one launch ID, answer its request the same way again and tell every other one it was given."""
    world, given = await given_offer(person, project)
    assert (await person.view())['activeJobs'] == 0
    signals, own_signals = await project_signals(isolated_db), await person.recorded()
    request_ids = ['repeated'] * 4 + [f'request-{number}' for number in range(4)]

    async with asyncio.timeout(30):
        answers = await asyncio.gather(*(start_task(person, given, request_id=key) for key in request_ids))

    won = {key for key, answer in zip(request_ids, answers, strict=True) if answer['body']['granted']}
    assert len(won) == 1, answers
    [winner] = won
    for key, answer in zip(request_ids, answers, strict=True):
        refused = {'granted': False, 'reason': 'already_granted'}
        assert answer['body'] == ({'granted': True} if key == winner else refused)
    assert (await start_task(person, given, request_id=winner))['body'] == {'granted': True}
    assert await _launches(isolated_db) == [(given['task_id'], 1)]
    assert await run_rows(isolated_db) == [('running', 3, False)]
    assert await job_rows(isolated_db) == [('start_granted', None, 3)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]
    assert sorted((await project_signals(isolated_db))[len(signals) :]) == ['round.changed', 'run.changed']
    # The count of the PC's work moves without a PC state signal; only the one granted start moves the work list.
    types, audits = own_signals
    assert await person.recorded() == ([*types, 'workload.changed'], audits)
    assert (await person.view())['activeJobs'] == 1
    shown = await person.client.get(
        f'{API}/projects/{project}/execution-view',
        headers=person.headers,
        params={'screen': 'S6', 'roundId': world.round_id},
    )
    assert shown.status_code == 200, shown.text


@pytest.mark.parametrize(
    'changes',
    [
        {'attempt_id': str(uuid4())},
        {'dispatch_gen': 2},
        {'dispatch_gen': 2**31},
        {'task_id': str(uuid4())},
        {'task_id': 'T1'},
        {'spec_fingerprint': '0' * 64},
    ],
    ids=['attempt', 'assignment', 'out-of-range', 'task', 'foreign-name', 'specification'],
)
async def test_a_start_that_does_not_match_the_offer_records_nothing(
    person: Person, project: UUID, isolated_db: Factory, changes: dict[str, Any]
) -> None:
    """Name the current offer and its specification exactly."""
    _, given = await given_offer(person, project)

    answer = await start_task(person, given, **changes)

    assert answer['error']['code'] == ('spec_conflict' if 'spec_fingerprint' in changes else 'stale_dispatch')
    assert await _decision(isolated_db) == (None, None)
    assert await _launches(isolated_db) == []
    assert await run_rows(isolated_db) == [('waiting', 2, False)]


@pytest.mark.parametrize(
    ('loss', 'code'),
    [
        ('capability', 'capability_missing'),
        ('permission', 'not_permitted'),
        ('project', 'not_permitted'),
        ('account-target', 'not_permitted'),
        ('finalized', 'not_permitted'),
    ],
)
async def test_a_refused_start_ends_the_run_and_frees_the_slot(
    person: Person, project: UUID, isolated_db: Factory, loss: str, code: str
) -> None:
    """Judge the session, the requester and the round again, and keep the offer open for the PC's report."""
    world, given = await given_offer(person, project)
    if loss == 'capability':
        await person.hello(capabilities=['artifacts'])
    elif loss == 'permission':
        await deny_permission(person)
    elif loss == 'project':
        await leave_project(person)
    elif loss == 'account-target':
        await link_account(isolated_db, world)
    else:
        await finalize_rounds(person)
    refused = {'granted': False, 'reason': code}
    cause = dict(DISPATCH['denied_starts'])[code]

    for key in ('first', 'first', 'second'):
        assert (await start_task(person, given, request_id=key))['body'] == refused

    assert await _decision(isolated_db) == ('denied', code)
    assert await _launches(isolated_db) == []
    # The session that lost the capability is another connection, which the open run is told of.
    version = 4 if loss == 'capability' else 3
    assert await run_rows(isolated_db) == [('aborted', version, True)]
    assert await closure_rows(isolated_db) == [(cause, None, None)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, False)]
    assert (await person.reconcile(held_report(given)))['decisions'][0]['start_decision'] == 'denied'

    report = ended_report(given, state='rejected', reason=code)
    assert (await send_control(person, 'tasks.result', report))['ok'] is True

    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert await run_rows(isolated_db) == [('aborted', version, True)]
    assert await closure_rows(isolated_db) == [(cause, None, None)]


async def test_a_run_that_ended_while_offered_is_not_started(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Refuse as canceled without ending the run again."""
    _, given = await given_offer(person, project)
    cancelled = await cancel_run(person.client, person.headers, given['attempt_id'])
    assert cancelled.status_code == 200, cancelled.text

    assert (await start_task(person, given))['body'] == {'granted': False, 'reason': 'canceled'}

    assert await _decision(isolated_db) == (None, None)
    assert await _launches(isolated_db) == []
    assert await closure_rows(isolated_db) == [('waiting_cancelled', person.owner_id, None)]


@pytest.mark.parametrize(('granted', 'relation', 'outcome'), DISPATCH['result_replay'])
async def test_the_end_report_is_taken_once(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    relation: str,
    outcome: str,
    *,
    granted: bool,
) -> None:
    """End the run with the PC's cause, and let the TC be requested again as the next attempt."""
    world, given = await given_offer(person, project)
    if granted:
        assert (await start_task(person, given, request_id='start'))['body'] == {'granted': True}
    report = ended_report(given) if granted else ended_report(given, state='rejected', reason='isolation_not_ready')

    first = await send_control(person, 'tasks.result', report, request_id='report')
    assert first['body'] == task_key(given) | {'seq': 3}
    version = 4 if granted else 3
    if relation == 'same':
        second = await send_control(person, 'tasks.result', report, request_id='report')
        assert (outcome, second) == ('same_response', first)
    elif relation == 'other':
        second = await send_control(person, 'tasks.result', report | {'reason': 'spawn_failed'})
        assert second['error']['code'] == outcome

    assert await run_rows(isolated_db) == [('aborted', version, True)]
    assert await closure_rows(isolated_db) == [('grant_lost' if granted else 'start_rejected', None, None)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert (await job_rows(isolated_db))[0][0] == 'terminal'
    async with isolated_db() as db:
        offer = (await db.scalars(select(dispatch_model.Assignment))).one()
        assert offer.result == report

    # A closed offer gives no grant back.
    assert (await start_task(person, given, request_id='start'))['error']['code'] == 'stale_dispatch'
    [decision] = (await person.reconcile(held_report(given)))['decisions']
    assert (decision['start_decision'], decision['accepted_result_seq']) == ('granted' if granted else 'not_seen', 3)

    response = await world.send([world.item(0, expected=1)], key=str(uuid4()))
    assert [item['state'] for item in response.json()['items']] == ['accepted'], response.text
    [again] = await claim_work(person)
    assert (await start_task(person, again))['body'] == {'granted': True}
    assert [status for status, _, _ in await run_rows(isolated_db)] == ['aborted', 'running']


_CAUSES = {(state, reason): (before, after) for state, reason, before, after in DISPATCH['not_started_reports']}


@pytest.mark.parametrize('granted', [False, True], ids=['before-grant', 'after-grant'])
@pytest.mark.parametrize(
    ('state', 'reason'),
    [
        ('failed', 'grant_lost'),
        ('failed', 'spawn_failed'),
        ('failed', None),
        ('rejected', 'something_new'),
        ('rejected', None),
        ('expired', 'deadline'),
        ('expired', None),
        ('canceled', None),
    ],
)
async def test_every_well_formed_report_of_no_start_ends_the_run_and_frees_the_slot(
    person: Person, project: UUID, isolated_db: Factory, state: str, reason: str | None, *, granted: bool
) -> None:
    """Refuse no report for its cause; only a rejection or expiry without a reason is malformed."""
    _, given = await given_offer(person, project)
    if granted:
        await start_task(person, given)
    cause = _CAUSES[state, reason][granted]

    answer = await send_control(person, 'tasks.result', ended_report(given, state=state) | {'reason': reason})

    if cause == 'invalid_request':
        assert answer['error']['code'] == cause
        assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]
        assert await closure_rows(isolated_db) == []
    else:
        assert answer['ok'] is True, answer
        assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
        assert [status for status, _, _ in await run_rows(isolated_db)] == ['aborted']
        assert await closure_rows(isolated_db) == [(cause, None, None)]


# What the run, the offer and its slot are left as: (run status, offer open, slot held).
_AFTER: dict[tuple[_Prepare, bool], tuple[str, bool, bool]] = {
    (replace_pc, True): ('aborted', False, False),
    (replace_pc, False): ('waiting', False, False),
    (disconnect_pc, True): ('running', True, True),
    (disconnect_pc, False): ('waiting', False, False),
    (remove_from_project, True): ('running', True, True),
    (remove_from_project, False): ('aborted', True, False),
    (disable_account, True): ('running', True, True),
    (disable_account, False): ('waiting', False, False),
    (finalize_change, True): ('running', True, True),
    (finalize_change, False): ('aborted', True, False),
}


@pytest.mark.parametrize(
    ('prepare', 'start_first'), _AFTER, ids=lambda value: getattr(value, '__name__', str(value)).strip('_')
)
async def test_a_start_and_a_loss_of_access_take_turns(
    person: Person,
    project: UUID,
    administrator: UUID,
    isolated_db: Factory,
    prepare: _Prepare,
    *,
    start_first: bool,
) -> None:
    """Grant nothing after the loss, and take back nothing granted before it."""
    world, given = await given_offer(person, project)
    change = await prepare(person, project, administrator)

    async def start() -> Any:
        return await start_task(person, given)

    row = ('qa_round', UUID(world.round_id)) if prepare is finalize_change else ('account', person.owner_id)
    if start_first:
        answer, _ = await ordered_behind_row_lock(isolated_db, *row, start, change)
    else:
        _, answer = await ordered_behind_row_lock(isolated_db, *row, change, start)

    assert (answer['ok'] and answer['body']['granted']) is start_first, answer
    status, offer_open, slot_held = _AFTER[prepare, start_first]
    assert [found for found, _, _ in await run_rows(isolated_db)] == [status]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', offer_open, slot_held)]
    assert len(await _launches(isolated_db)) == start_first


async def test_granted_work_outlives_a_disconnection_and_ends_with_a_replacement(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """Keep the slot while the old PC may still be running, and count the run the replacement stops."""
    _, given = await given_offer(person, project)
    await start_task(person, given)
    await (await disconnect_pc(person, project, administrator))()
    assert (await person.view())['activeJobs'] == 1
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]
    owner = Owner(person.client, person.sessions, person.owner_id, person.clock)
    owner.headers = person.headers

    await owner.connect('D3', 'replace')

    # The disconnection is one of the versions: an open run is told of it.
    assert await run_rows(isolated_db) == [('aborted', 5, True)]
    assert await closure_rows(isolated_db) == [('device_replaced', None, None)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    view = await owner.view()
    assert view['activeJobs'] == 0
    assert {row['generation']: row['stoppedTc'] for row in view['history']}[8] == 1


async def test_the_provider_of_granted_work_stays_on(person: Person, project: UUID) -> None:
    """Count a run that is about to start as using its provider."""
    _, given = await given_offer(person, project)
    await start_task(person, given)

    response = await person.switch('claude', 0, enabled=False, acknowledgedDefaults=['tc'])

    assert_contract_error(response, 409, 'PROVIDER_IN_USE')


async def test_a_replacement_closes_a_refused_offer_the_pc_never_reported(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """Leave no offer open that no PC can report on any more, and keep the run's cause."""
    _, given = await given_offer(person, project)
    await deny_permission(person)
    await start_task(person, given)

    await (await replace_pc(person, project, administrator))()

    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert await run_rows(isolated_db) == [('aborted', 3, True)]
    assert await closure_rows(isolated_db) == [('not_permitted', None, None)]


async def test_a_report_that_waited_while_the_server_closed_the_offer_is_not_taken(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Judge the offer as it is once the round is locked."""
    world, given = await given_offer(person, project)
    closed_at = person.clock[0]

    async def report() -> Any:
        return await send_control(person, 'tasks.result', ended_report(given))

    async def close(db: AsyncSession) -> None:
        await db.execute(update(dispatch_model.Assignment).values(closed_at=closed_at))

    answer = await while_round_held(isolated_db, world.round_id, report, close)

    assert answer['error']['code'] == 'stale_dispatch'
    async with isolated_db() as db:
        offer = (await db.scalars(select(dispatch_model.Assignment))).one()
        assert (offer.result, offer.closed_at) == (None, closed_at)
    assert await run_rows(isolated_db) == [('waiting', 2, False)]


@pytest.mark.parametrize(('status', 'cause'), [('recorded', None), ('aborted', 'worker_error')])
async def test_a_replacement_leaves_a_run_that_ended_while_it_waited(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory, status: str, cause: str | None
) -> None:
    """End only what is still running once the rounds are locked."""
    world, given = await given_offer(person, project)
    await start_task(person, given)
    change = await replace_pc(person, project, administrator)

    async def end(db: AsyncSession) -> None:
        verdict = 'PASS' if status == 'recorded' else None
        await db.execute(update(run_model.Run).values(status=status, verdict=verdict, ended_at=person.clock[0]))
        if cause is not None:
            db.add(run_model.Closure(run_id=UUID(given['attempt_id']), at=person.clock[0], cause=cause))
            await db.flush()

    await while_round_held(isolated_db, world.round_id, change, end)

    assert await run_rows(isolated_db) == [(status, 3, True)]
    assert await closure_rows(isolated_db) == ([] if cause is None else [(cause, None, None)])
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]


async def test_new_work_waits_until_the_pc_has_compared_what_it_holds(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Give a new session nothing new, and tell it what was allowed to start and it does not hold."""
    await queued_world(person, project, 2)
    await person.hello()
    await person.report()
    assert await claim_work(person) == []
    await person.reconcile()
    [given] = await claim_work(person)
    await start_task(person, given)

    answer = await send_control(person, 'tasks.claim', {'limit': 0, 'held_task_ids': [], 'held': []})

    assert answer['body'] == {'assignments': [], 'missing': [task_key(given) | {'start_decision': 'granted'}]}


async def test_the_database_keeps_one_decision_launch_and_known_cause(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Reject a reason on a grant, a second launch and an unknown cause."""
    _, given = await given_offer(person, project)
    await start_task(person, given)

    async def reason_on_a_grant(db: AsyncSession) -> None:
        await db.execute(update(dispatch_model.Assignment).values(start_reason='not_permitted'))

    async def second_launch(db: AsyncSession) -> None:
        job_id = UUID(given['task_id'])
        db.add(dispatch_model.Launch(id=uuid4(), job_id=job_id, assignment_no=1, approved_at=person.clock[0]))
        await db.flush()

    async def unknown_cause(db: AsyncSession) -> None:
        run_id = UUID(given['attempt_id'])
        db.add(run_model.Closure(run_id=run_id, at=person.clock[0], cause='unknown'))
        await db.flush()

    for write in (reason_on_a_grant, second_launch, unknown_cause):
        with pytest.raises(IntegrityError):
            async with isolated_db.begin() as db:
                await write(db)
