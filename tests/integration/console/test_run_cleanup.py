"""End a running attempt whose PC cannot, and what its PC, the next attempt and the screens see afterwards."""

from typing import TYPE_CHECKING

import pytest

from tests.support.console_accounts import API, assert_contract_error
from tests.support.console_actions import assignment_closers, clean_up_run, detail
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import (
    assignment_rows,
    disconnect_pc,
    job_rows,
)
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.execution_reports import closure_rows, granted_run, project_signals, run_state

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]


async def test_cleaning_up_a_run_of_a_cut_off_pc_ends_it_and_frees_the_server_slot(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """Refuse while the PC is heard from; once it is cut off, end the run, close the offer and show who did."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    shown = await detail(person, project, world, run_id)
    assert (shown['cleanupAllowed'], shown['cleanupDeniedReason']) == (False, '멈추려면 「실행 중단」을 누르세요.')
    refused = await clean_up_run(person.client, person.headers, run_id, key='too-early')
    assert_contract_error(refused, 409, 'USE_STOP')
    assert await run_state(isolated_db) == ('running', None, None, False)

    await (await disconnect_pc(person, project, administrator))()
    shown = await detail(person, project, world, run_id)
    assert (shown['cleanupAllowed'], shown['cleanupDeniedReason']) == (True, None)
    before = await project_signals(isolated_db)

    response = await clean_up_run(person.client, person.headers, run_id, reason=None, key='cleanup')
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {
        'runId': run_id,
        'status': 'aborted',
        'recordedBy': str(person.owner_id),
        'recordedAt': body['recordedAt'],
        'reason': None,
        'preservedCount': 0,
        'exitConfirmedAt': None,
    }
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('cleanup', person.owner_id, None)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert await assignment_closers(isolated_db) == [('server', True)]
    assert [row[:2] for row in await job_rows(isolated_db)] == [('terminal', None)]
    assert sorted((await project_signals(isolated_db))[len(before) :]) == ['round.changed', 'run.changed']

    ended = await detail(person, project, world, run_id)
    assert ended['cleanup'] == body
    assert (ended['abortCause'], ended['abortActor'], ended['abortReason']) == ('cleanup', 'member@example.org', None)
    assert (ended['cleanupAllowed'], ended['cleanupDeniedReason']) == (False, '이미 끝난 실행입니다.')

    replay = await clean_up_run(person.client, person.headers, run_id, reason=None, key='cleanup')
    assert replay.json() == body
    lookup = await person.client.get(f'{API}/me/requests/cleanup', headers=person.headers)
    assert lookup.json() == body
    changed = await clean_up_run(person.client, person.headers, run_id, reason='다른 사유', key='cleanup')
    assert_contract_error(changed, 409, 'REQUEST_CHANGED')
    again = await clean_up_run(person.client, person.headers, run_id, key='again')
    assert_contract_error(again, 409, 'ALREADY_ENDED')
