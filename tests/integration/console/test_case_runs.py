"""The latest run of each TC and one TC's runs over every round, as they stand in real PostgreSQL."""

import itertools

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import event, select

from backend.app.catalog.service import test_cases, tools
from backend.app.console.service import case_runs as console_case_runs
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import RoundCase
from backend.app.execution.service import runs as runs_service
from backend.app.user.model import AccountPermission
from backend.app.user.service import accounts
from tests.support.console_accounts import API, assert_contract_error
from tests.support.console_actions import cancel_run, clean_up_run
from tests.support.console_execution import (
    SUT,
    World,
    accept_runs,
    build_world,
    claim_work,
    deny_permission,
    disconnect_pc,
    in_another_project,
    leave_project,
    queued_world,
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
from tests.support.contract_tables import CASE_RUNS
from tests.support.evidence_uploads import declared_files, result_with
from tests.support.execution_reports import finalize_rounds, ran_report, start_task
from tests.support.stored_runs import place_run, stored_offer

if TYPE_CHECKING:
    from collections.abc import Generator

    import httpx

    from fastapi import FastAPI
    from jsonschema.protocols import Validator
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]


def _validator(name: str) -> Validator:
    return Draft202012Validator(CASE_RUNS | {'$ref': f'#/$defs/{name}'}, format_checker=FormatChecker())


_LIST, _HISTORY = _validator('CaseRuns'), _validator('RunHistory')


@pytest.fixture(autouse=True)
def _page_signing(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """The borrowed app was assembled without the key that signs page keys."""
    signing = replace(app.state.audit_cursor_settings, cursor_key=b'synthetic-page-key')
    monkeypatch.setattr(app.state, 'audit_cursor_settings', signing)


async def _get(person: Person, path: str, **params: str) -> httpx.Response:
    return await person.client.get(f'{API}/projects/{path}', params=params, headers=person.headers)


async def _read(person: Person, shape: Validator, path: str, **params: str) -> dict[str, Any]:
    response = await _get(person, path, **params)
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'no-store'
    shape.validate(response.json())
    return response.json()


async def _latest(person: Person, project: UUID) -> dict[str, Any]:
    return await _read(person, _LIST, f'{project}/case-runs')


async def _history(person: Person, project: UUID, tc: UUID, **params: str) -> dict[str, Any]:
    return await _read(person, _HISTORY, f'{project}/test-cases/{tc}/runs', **params)


async def _round_view(person: Person, world: World) -> dict[str, Any]:
    response = await _get(person, f'{world.project_id}/execution-view', screen='S6', roundId=world.round_id)
    assert response.status_code == 200, response.text
    return response.json()


async def _request(person: Person, world: World, *, expected: int = 0) -> str:
    """Accept one more run of the world's first TC, later than the one before."""
    # A step this small keeps the PC heard from however many runs are made.
    person.clock[0] += timedelta(milliseconds=1)
    response = await world.send([world.item(0, expected=expected)], key=str(uuid4()))
    [item] = response.json()['items']
    assert item['state'] == 'accepted', response.text
    return item['runId']


async def _another_round(person: Person, world: World) -> World:
    """One more round of the same project that holds the same TCs."""
    body = {'sutVersion': 'v1', 'sutUrls': SUT, 'tcIds': [str(case) for case in world.cases]}
    body['profiles'] = {role: str(world.profiles[letter]) for role, letter in world.chosen.items()}
    created = await person.client.post(
        f'{API}/projects/{world.project_id}/rounds',
        headers=person.headers | {'Idempotency-Key': str(uuid4())},
        json=body,
    )
    assert created.status_code == 201, created.text
    return replace(world, round_id=created.json()['roundId'])


async def _store_end(isolated_db: Factory, run_id: str, now: datetime) -> None:
    async with isolated_db.begin() as db:
        run = await db.get_one(run_model.Run, UUID(run_id))
        run.status, run.verdict, run.reason, run.ended_at = 'recorded', 'PASS', 'as expected', now


@pytest.mark.parametrize(
    ('runs', 'latest', 'shown_at', 'order'),
    CASE_RUNS['case_runs'],
    ids=['none', 'one', 'waiting', 'accepted-order', 'tie'],
)
async def test_the_runs_of_a_tc_are_ordered_by_when_they_were_accepted(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    runs: list[list[Any]],
    latest: str | None,
    shown_at: int | None,
    order: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Order by acceptance and then run ID, and date a run by its start or else by its acceptance."""
    # Run IDs rise in the order the runs are made, so the table's letters name them in the order of their IDs.
    numbered = itertools.count(1)
    monkeypatch.setattr(runs_service, 'uuid4', lambda: UUID(int=next(numbered)))
    world = await build_world(person, project)
    base = person.clock[0]
    # A round keeps the number it was made with, so every number up to the largest one is made.
    rounds = {1: world}
    for number in range(2, max((entry[1] for entry in runs), default=1) + 1):
        rounds[number] = await _another_round(person, world)
    ids: dict[str, str] = {}
    for letter, number, _, _ in sorted(runs):
        earlier = [ids[other] for other, held, _, _ in runs if held == number and other in ids]
        if earlier:
            await _store_end(isolated_db, earlier[-1], base)
        ids[letter] = await _request(person, rounds[number], expected=len(earlier))
    assert sorted(ids, key=lambda letter: UUID(ids[letter])) == sorted(ids)

    # The open run of a case is stored after its ended ones, so that no case holds two open runs.
    for letter, _, accepted, started in sorted(runs, key=lambda entry: entry[3] is None):
        async with isolated_db.begin() as db:
            run = await db.get_one(run_model.Run, UUID(ids[letter]))
            job = (await db.scalars(select(run_model.Job).where(run_model.Job.run_id == run.id))).one()
            job.queued_at = base + timedelta(seconds=accepted)
            if started is None:
                run.status, run.verdict, run.reason, run.ended_at = 'waiting', None, None, None
                continue
            at = base + timedelta(seconds=started)
            run.status, run.verdict, run.reason, run.ended_at = 'recorded', 'PASS', 'as expected', at
            job.state = 'terminal'
            db.add(stored_offer(job.id, person, 1, closed_at=at, closed_by='server'))
            await db.flush()
            db.add(dispatch_model.Launch(id=uuid4(), job_id=job.id, assignment_no=1, approved_at=at, started_at=at))

    def date(item: dict[str, Any], started_at: str | None) -> int:
        return int((datetime.fromisoformat(started_at or item['requestedAt']) - base).total_seconds())

    listed = (await _latest(person, project))['items']
    history = (await _history(person, project, world.cases[0]))['items']

    assert [item['attempt']['runId'] for item in history] == [ids[letter] for letter in order]
    if latest is None:
        assert listed == []
        return
    [shown] = listed
    assert (shown['tcId'], shown['runId']) == (str(world.cases[0]), ids[latest])
    assert date(shown, shown['startedAt']) == date(history[0], history[0]['attempt']['startedAt']) == shown_at
    numbers = {letter: number for letter, number, _, _ in runs}
    assert [item['roundNo'] for item in history] == [numbers[letter] for letter in order]


_PHASES = ('queued', 'offered', 'executing', 'stopping', 'finishing', 'exit_unconfirmed', 'recorded')


async def test_each_state_reads_as_the_round_screen_says_it(
    person: Person, project: UUID, isolated_db: Factory, administrator: UUID
) -> None:
    """Give the history the round's own attempt, and the list the same status, cause and marks."""
    world = await queued_world(person, project, len(_PHASES) + 2)
    async with isolated_db() as db:
        query = select(RoundCase.tc_id, run_model.Run.id).join(run_model.Run, run_model.Run.case_id == RoundCase.id)
        run_of = {row.tc_id: row.id for row in await db.execute(query)}
    runs = [run_of[tc] for tc in world.cases]
    for phase, run_id in zip(_PHASES, runs, strict=False):
        # A recorded run has started, so it is stored as one that was running.
        await place_run(isolated_db, person, run_id, 'executing' if phase == 'recorded' else phase)
    cancelled, cleaned = len(_PHASES), len(_PHASES) + 1
    async with isolated_db.begin() as db:
        run = await db.get_one(run_model.Run, runs[_PHASES.index('recorded')])
        run.status, run.verdict, run.reason, run.ended_at = 'recorded', 'FAIL', 'not as expected', person.clock[0]
        job = (await db.scalars(select(run_model.Job).where(run_model.Job.run_id == run.id))).one()
        job.state = 'terminal'
    assert (await cancel_run(person.client, person.headers, runs[cancelled])).status_code == 200
    # One TC whose earlier run a person cleaned up, and whose next one waits for that PC to be cleared.
    await place_run(isolated_db, person, runs[cleaned], 'exit_unconfirmed')
    response = await clean_up_run(person.client, person.headers, runs[cleaned])
    assert response.status_code == 200, response.text
    person.clock[0] += timedelta(seconds=1)
    response = await world.send([world.item(cleaned, expected=1)], key='again')
    [again] = response.json()['items']
    assert again['state'] == 'accepted', response.text
    async with isolated_db.begin() as db:
        job = (await db.scalars(select(run_model.Job).where(run_model.Job.run_id == UUID(again['runId'])))).one()
        job.wait_reason = 'cleanup'

    async def compare() -> dict[str, dict[str, Any]]:
        view = await _round_view(person, world)
        listed = await _latest(person, project)
        by_tc = {item['tcId']: item for item in listed['items']}
        shown = {}
        for case in view['rounds'][0]['cases']:
            history = await _history(person, project, UUID(case['tcId']))
            assert [item['attempt'] for item in history['items']] == case['attempts'][::-1]
            assert history['cursor'] == listed['cursor'] == view['cursor']
            attempt, item = case['attempts'][-1], by_tc.pop(case['tcId'])
            stopping = 'stop' in attempt and attempt['status'] == 'running'
            assert item == {
                'tcId': case['tcId'],
                'requestedAt': history['items'][0]['requestedAt'],
                **{name: attempt[name] for name in ('runId', 'status', 'abortCause', 'startedAt')},
                **({'stopping': True} if stopping else {}),
                **({'exitUnconfirmed': True} if 'exitUnconfirmed' in attempt else {}),
            }
            assert (history['items'][0]['endedAt'] is None) == (attempt['status'] in ('waiting', 'running'))
            shown[case['tcId']] = item | {'attempt': attempt}
        assert by_tc == {}
        return shown

    shown = await compare()
    by_phase = {phase: shown[str(tc)] for phase, tc in zip(_PHASES, world.cases, strict=False)}
    assert [phase for phase, item in by_phase.items() if 'stopping' in item] == ['stopping']
    assert [phase for phase, item in by_phase.items() if 'exitUnconfirmed' in item] == ['exit_unconfirmed']
    assert shown[str(world.cases[cancelled])]['abortCause'] == 'waiting_cancelled'
    waiting = shown[str(world.cases[cleaned])]['attempt']
    assert (waiting['waitReason'], waiting['waitDeviceName']) == ('cleanup', 'Desk')

    change = await disconnect_pc(person, project, administrator)
    await change()
    lost = await compare()
    assert 'exitUnconfirmed' in lost[str(world.cases[_PHASES.index('executing')])]


async def test_a_finalized_round_keeps_what_each_run_froze(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Show a finalized round's run as it was accepted after its TC, Tool and profile were edited."""
    world = await queued_world(person, project)
    [tc] = world.cases
    before = (await _history(person, project, tc))['items']
    assert [(item['tcRevision'], item['tools']) for item in before] == [
        (1, [{'toolId': str(world.tool_id), 'name': 'mail', 'revision': 1}])
    ]
    # The run is still waiting, and asks for the model the run screen names.
    [run] = before
    path = f'{project}/execution-view'
    shown = await _get(person, path, screen='S7', roundId=world.round_id, runId=run['attempt']['runId'])
    assert run['attempt']['status'] == 'waiting'
    assert run['requestedModel'] == shown.json()['detail']['profiles']['tc']['requestedModel'] == 'mock-exec'

    async with isolated_db.begin() as db:
        edited = tools.ToolContent('inbox', 'Read mail', True, 'Open it.')
        await tools.update_tool(db, project, world.tool_id, edited, expected_revision=1, actor_id=person.owner_id)
        content = test_cases.CaseContent('Renamed', '', False, (test_cases.Step('Only', ''),), (world.tool_id,))
        await test_cases.update_case(db, project, tc, content, expected_revision=1, actor_id=person.owner_id)
        await accounts.update_profile(
            db, person.owner_id, world.profiles['C'], provider='claude', model='mock-other', effort='low'
        )
    await finalize_rounds(person)

    assert (await _history(person, project, tc))['items'] == before
    assert [item['tcId'] for item in (await _latest(person, project))['items']] == [str(tc)]


async def test_what_the_model_was_is_shown_once_the_run_has_ended(person: Person, project: UUID) -> None:
    """Leave the observation out while the run waits for its files, as the history's form has it."""
    world = await queued_world(person, project, 2)
    # One run ends with its report, and the next one stays open for the files its report lists.
    for report in (ran_report, lambda given: result_with(given, declared_files(given))):
        [given] = await claim_work(person)
        assert (await start_task(person, given))['body'] == {'granted': True}
        assert (await send_control(person, 'tasks.result', report(given)))['ok'] is True

    shown = {}
    for tc in world.cases:
        [item] = (await _history(person, project, tc))['items']
        shown[item['attempt']['status']] = [seen['observedModel'] for seen in item['observations']]

    assert shown == {'running': [], 'recorded': ['mock-exec']}


async def test_pages_neither_miss_nor_repeat_a_run_when_one_is_added(person: Person, project: UUID) -> None:
    """Give fifty at a time, older ones after the key, however many were added since, with as many queries."""
    world = await queued_world(person, project)
    [tc] = world.cases

    async def statements() -> tuple[int, int]:
        with _statements(person.sessions) as listed:
            await _latest(person, project)
        with _statements(person.sessions) as history:
            await _history(person, project, tc)
        return len(listed), len(history)

    one = await statements()
    [first] = (await _history(person, project, tc))['items']
    run_id = first['attempt']['runId']

    async def retry(run_id: str, attempt: int) -> str:
        assert (await cancel_run(person.client, person.headers, run_id, attempt)).status_code == 200
        return await _request(person, world, expected=attempt)

    for attempt in range(1, 60):
        run_id = await retry(run_id, attempt)

    assert await statements() == one
    page = await _history(person, project, tc)
    assert [item['attempt']['attemptNo'] for item in page['items']] == list(range(60, 10, -1))

    await retry(run_id, 60)
    rest = await _history(person, project, tc, pageAfter=page['nextPage'])
    assert [item['attempt']['attemptNo'] for item in rest['items']] == list(range(10, 0, -1))
    assert rest['nextPage'] is None


async def test_a_page_key_answers_only_the_tc_it_was_issued_for(
    person: Person, project: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refuse a key of another TC or project, an altered one and one nobody issued."""
    monkeypatch.setattr(console_case_runs, 'PAGE_SIZE', 1)
    world = await queued_world(person, project, 2)
    other = await in_another_project(person, world, case_count=1)
    await accept_runs(other)
    keys = {}
    for held, tc in ((world, world.cases[0]), (world, world.cases[1]), (other, other.cases[0])):
        run_id = (await _history(person, held.project_id, tc))['items'][0]['attempt']['runId']
        assert (await cancel_run(person.client, person.headers, run_id)).status_code == 200
        person.clock[0] += timedelta(seconds=1)
        response = await held.send([held.item(held.cases.index(tc), expected=1)], key=str(uuid4()))
        assert response.json()['items'][0]['state'] == 'accepted', response.text
        keys[tc] = (await _history(person, held.project_id, tc))['nextPage']
    mine, sibling, foreign = keys.values()

    path = f'{project}/test-cases/{world.cases[0]}/runs'
    assert (await _get(person, path, pageAfter=mine)).status_code == 200
    altered = mine[:-2] + ('AA' if mine[-2:] != 'AA' else 'BB')
    for key in (sibling, foreign, altered, 'abc', 'not a key'):
        assert_contract_error(await _get(person, path, pageAfter=key), 422, 'INVALID_PAYLOAD')


async def test_only_a_reader_of_the_project_sees_its_runs(person: Person, project: UUID) -> None:
    """Show nothing of another project, and refuse as the round screen does."""
    world = await queued_world(person, project)
    [tc] = world.cases
    other = await in_another_project(person, world)
    await accept_runs(other)

    assert [item['tcId'] for item in (await _latest(person, project))['items']] == [str(tc)]
    for unknown in (other.cases[0], uuid4()):
        assert_contract_error(await _get(person, f'{project}/test-cases/{unknown}/runs'), 404, 'NOT_FOUND')

    await leave_project(person)
    refused = await _get(person, f'{project}/execution-view', screen='S4')
    for path in (f'{project}/case-runs', f'{project}/test-cases/{tc}/runs'):
        response = await _get(person, path)
        assert (response.status_code, response.json()['code']) == (refused.status_code, refused.json()['code'])


async def test_reading_runs_needs_the_permission_to_read_qa_work(person: Person, project: UUID) -> None:
    """Read with the permission to read QA work, and refuse without it."""
    world = await queued_world(person, project)
    paths = (f'{project}/case-runs', f'{project}/test-cases/{world.cases[0]}/runs')
    # Without the permission to write, the runs are still read.
    await deny_permission(person)
    for path in paths:
        assert (await _get(person, path)).status_code == 200

    async with person.sessions.begin() as db:
        db.add(AccountPermission(account_id=person.owner_id, code='console.qa.read', effect='deny'))
    for path in paths:
        assert_contract_error(await _get(person, path), 403, 'SCOPE_DENIED')


@contextmanager
def _statements(isolated_db: Factory) -> Generator[list[str]]:
    engine = isolated_db.kw['bind'].engine
    sent: list[str] = []

    def record(_connection: object, _cursor: object, statement: str, *_rest: object) -> None:
        if statement.lstrip().startswith(('SELECT', 'WITH')):
            sent.append(statement)

    event.listen(engine, 'before_cursor_execute', record)
    try:
        yield sent
    finally:
        event.remove(engine, 'before_cursor_execute', record)
