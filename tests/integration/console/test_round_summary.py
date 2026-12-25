"""Count the cases of rounds by their newest attempts, as they stand in real PostgreSQL."""

import operator

from collections import Counter
from contextlib import contextmanager
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from jsonschema import Draft202012Validator
from sqlalchemy import event, select, update

from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import Round
from tests.support.console_accounts import API, assert_contract_error
from tests.support.console_execution import (
    SUT,
    World,
    accept_runs,
    build_world,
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
from tests.support.contract_tables import ROUND_SUMMARY
from tests.support.stored_runs import place_run

if TYPE_CHECKING:
    from collections.abc import Generator

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_SUMMARY = Draft202012Validator({'$defs': ROUND_SUMMARY['$defs'], '$ref': '#/$defs/RoundSummary'})
# What needs AI review or human judgement, which are not counted yet.
_UNKNOWN = ('reviewing', 'attention', 'attentionPct', 'unjudgedAttention', 'canFinalize', 'causeCounts')


async def _view(person: Person, project: UUID, **params: str) -> dict[str, Any]:
    response = await person.client.get(
        f'{API}/projects/{project}/execution-view', params=params, headers=person.headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _counted(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """The known part of a summary, counted from the attempts a round screen lists."""
    latest = [case['attempts'][-1] for case in cases if case['attempts']]
    statuses = Counter(item['status'] for item in latest)
    verdicts = Counter(item['verdict'] for item in latest)
    running = [item for item in latest if item['status'] == 'running']
    return {
        'waiting': statuses['waiting'],
        'running': statuses['running'],
        'stopping': sum('stop' in item or 'exitUnconfirmed' in item for item in running),
        'unconfirmed': sum('exitUnconfirmed' in item for item in running),
        'ended': statuses['recorded'] + statuses['aborted'],
        'unexecuted': len(cases) - len(latest),
        'verdictCounts': {code: verdicts[code] for code in ('PASS', 'FAIL', 'BLOCKED', 'INCONCLUSIVE')},
    }


async def _round(person: Person, world: World) -> dict[str, Any]:
    """The round as S6 shows it, after checking that the list says the same and that both add up."""
    [shown] = (await _view(person, world.project_id, screen='S6', roundId=world.round_id))['rounds']
    listing = (await _view(person, world.project_id, screen='S4'))['rounds']
    [listed] = [row for row in listing if row['roundId'] == world.round_id]
    summary = shown['summary']
    _SUMMARY.validate(summary)
    assert (listed['summary'], listed['phase']) == (summary, shown['phase'])
    assert summary == _counted(shown['cases']) | dict.fromkeys(_UNKNOWN)
    assert sum(summary[key] for key in ('waiting', 'running', 'ended', 'unexecuted')) == shown['tcCount']
    return shown


async def _attempt(
    world: World, isolated_db: Factory, tc: int, phase: str, *, expected: int = 0, verdict: str | None = None
) -> UUID:
    """Accept the next attempt of a case and store what makes it read as this phase."""
    response = await world.send([world.item(tc, expected=expected)], key=str(uuid4()))
    [item] = response.json()['items']
    assert item['state'] == 'accepted', response.text
    run_id = UUID(item['runId'])
    await place_run(isolated_db, world.person, run_id, phase)
    if verdict is not None:
        async with isolated_db.begin() as db:
            await db.execute(update(run_model.Run).where(run_model.Run.id == run_id).values(verdict=verdict))
    return run_id


async def _next_round(person: Person, world: World, name: str, cases: list[UUID]) -> World:
    """One more round of the same project, holding these cases."""
    body = {'name': name, 'sutVersion': 'v1', 'sutUrls': SUT, 'tcIds': [str(case) for case in cases]}
    body['profiles'] = {role: str(world.profiles[letter]) for role, letter in world.chosen.items()}
    created = await person.client.post(
        f'{API}/projects/{world.project_id}/rounds',
        headers=person.headers | {'Idempotency-Key': str(uuid4())},
        json=body,
    )
    assert created.status_code == 201, created.text
    return World(
        person,
        world.project_id,
        created.json()['roundId'],
        cases,
        world.profiles,
        world.tool_id,
        world.chosen,
        world.revisions,
    )


@pytest.mark.parametrize('sample', ROUND_SUMMARY['home_aggregates'])
async def test_the_contract_table(person: Person, project: UUID, isolated_db: Factory, sample: dict[str, Any]) -> None:
    """Add up each row's attempts as the table says, leaving what reviews and judgements decide unknown."""
    world = await build_world(person, project, case_count=sample['tcCount'])
    names: list[str] = sorted({row[0] for row in sample['attempts']})
    for tc, number, status, verdict, _review, _history, _reviewing, stopping, unconfirmed in sorted(
        sample['attempts'], key=operator.itemgetter(slice(2))
    ):
        phase = {'waiting': 'queued', 'running': 'executing'}.get(status, status)
        if unconfirmed:
            phase = 'exit_unconfirmed'
        elif stopping:
            phase = 'stopping'
        run_id = await _attempt(world, isolated_db, names.index(tc), phase, expected=number - 1, verdict=verdict)
        if stopping and unconfirmed:
            async with isolated_db.begin() as db:
                db.add(run_model.Stop(run_id=run_id, actor_id=person.owner_id, requested_at=person.clock[0]))

    shown = await _round(person, world)

    assert shown['summary'] == sample['expected'] | dict.fromkeys(_UNKNOWN)


async def test_every_stored_state_is_counted_the_same_on_both_screens(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Count one case in each state a run can be stored in, and one never run."""
    phases = ['queued', 'offered', 'reserved', 'starting', 'executing', 'finishing', 'stopping']
    phases += ['exit_unconfirmed', 'recorded', 'aborted']
    world = await build_world(person, project, case_count=len(phases) + 1)
    for tc, phase in enumerate(phases):
        await _attempt(world, isolated_db, tc, phase, verdict='BLOCKED' if phase == 'recorded' else None)

    shown = await _round(person, world)

    assert shown['summary'] == {
        'waiting': 3,
        'running': 5,
        'stopping': 2,
        'unconfirmed': 1,
        'ended': 2,
        'unexecuted': 1,
        'verdictCounts': {'PASS': 0, 'FAIL': 0, 'BLOCKED': 1, 'INCONCLUSIVE': 0},
    } | dict.fromkeys(_UNKNOWN)


async def test_a_cut_connection_makes_a_running_case_one_to_check(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Count the exit as unconfirmed once the requester's PC is cut off."""
    world = await build_world(person, project)
    await _attempt(world, isolated_db, 0, 'executing')

    async def stopped() -> tuple[int, int, int]:
        summary = (await _round(person, world))['summary']
        return summary['running'], summary['stopping'], summary['unconfirmed']

    assert await stopped() == (1, 0, 0)
    # Unheard for a while is not yet cut off.
    person.clock[0] += timedelta(seconds=45)
    assert await stopped() == (1, 0, 0)
    person.clock[0] += timedelta(seconds=45)
    assert await stopped() == (1, 1, 1)


async def test_a_round_awaits_review_until_a_case_is_open_again(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Leave the phase when a case is run again or a case is added."""
    world = await build_world(person, project, case_count=2)
    await _attempt(world, isolated_db, 0, 'recorded', verdict='PASS')
    assert (await _round(person, world))['phase'] == 'in_progress'

    await _attempt(world, isolated_db, 1, 'aborted')
    assert (await _round(person, world))['phase'] == 'awaiting_review'

    await _attempt(world, isolated_db, 0, 'queued', expected=1)
    rerun = await _round(person, world)
    assert rerun['phase'] == 'in_progress'
    # The verdict of the earlier attempt no longer counts.
    assert rerun['summary']['verdictCounts']['PASS'] == 0

    # Another round whose one case ended, given one more case.
    other = await _next_round(person, world, 'Added', world.cases[:1])
    await _attempt(other, isolated_db, 0, 'recorded', verdict='FAIL')
    assert (await _round(person, other))['phase'] == 'awaiting_review'
    added = await person.client.post(
        f'{API}/rounds/{other.round_id}/cases',
        headers=person.headers | {'Idempotency-Key': str(uuid4())},
        json={'tcIds': [str(world.cases[1])]},
    )
    assert added.status_code == 200, added.text
    assert (await _round(person, other))['phase'] == 'in_progress'


async def test_the_list_is_narrowed_by_phase_and_search_together(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Keep only the rounds that match both."""
    world = await build_world(person, project)
    # Round 1 has no name and nothing run.
    ended = await _next_round(person, world, 'Release one', world.cases)
    await _attempt(ended, isolated_db, 0, 'recorded', verdict='PASS')
    await _next_round(person, world, 'Release two', world.cases)
    frozen = await _next_round(person, world, 'Release three', world.cases)
    empty = await _next_round(person, world, 'Empty', [])
    async with isolated_db.begin() as db:
        await db.execute(update(Round).where(Round.id == UUID(frozen.round_id)).values(status='finalized'))

    async def numbers(**params: str) -> list[int]:
        return [row['roundNo'] for row in (await _view(person, project, screen='S4', **params))['rounds']]

    assert await numbers() == [5, 4, 3, 2, 1]
    assert await numbers(filter='in_progress') == [5, 3, 1]
    assert await numbers(filter='awaiting_review') == [2]
    assert await numbers(filter='finalized') == [4]
    assert await numbers(filter='in_progress', search='release') == [3]
    assert await numbers(filter='awaiting_review', search='two') == []
    assert (await _round(person, empty))['phase'] == 'in_progress'


@pytest.mark.parametrize(('valid', 'query'), [row[1:] for row in ROUND_SUMMARY['view_queries']])
async def test_the_view_query_table(
    person: Person, project: UUID, isolated_db: Factory, *, valid: bool, query: dict[str, str]
) -> None:
    """Take a filter with the list only; the home screen is not served yet."""
    world = await build_world(person, project)
    await accept_runs(world)
    async with isolated_db() as db:
        run_id = str(await db.scalar(select(run_model.Run.id)))
    real = {'roundId': world.round_id, 'runId': run_id}
    params = {name: real.get(name, value) for name, value in query.items()}

    response = await person.client.get(
        f'{API}/projects/{project}/execution-view', params=params, headers=person.headers
    )

    if valid and query['screen'] != 'S3':
        assert response.status_code == 200, response.text
    else:
        assert_contract_error(response, 422, 'INVALID_PAYLOAD')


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


async def test_more_rounds_take_no_more_queries(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Count every listed round and follow its PCs at once."""
    world = await build_world(person, project, case_count=2)
    await _attempt(world, isolated_db, 0, 'executing')

    async def statements() -> list[int]:
        counts = []
        for params in ({}, {'filter': 'in_progress'}):
            with _statements(isolated_db) as sent:
                await _view(person, project, screen='S4', **params)
            counts.append(len(sent))
        return counts

    one = await statements()
    assert all(one)
    for number in range(29):
        more = await _next_round(person, world, f'Round {number}', world.cases)
        await _attempt(more, isolated_db, 0, 'executing')
        await _attempt(more, isolated_db, 1, 'recorded', verdict='PASS')

    assert await statements() == one
    assert len((await _view(person, project, screen='S4'))['rounds']) == 30
