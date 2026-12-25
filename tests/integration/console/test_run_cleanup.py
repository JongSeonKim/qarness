"""End a running attempt whose PC cannot, and what its PC, the next attempt and the screens see afterwards."""

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from sqlalchemy import select

from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import results as result_model
from backend.app.execution.model import runs as run_model
from backend.app.user.model import AccountProject
from backend.app.user.service import accounts, add_human
from backend.common.daemon_contract import OFFLINE_AFTER_SECONDS
from tests.support.console_accounts import API, assert_contract_error, issue_session_headers
from tests.support.console_actions import assignment_closers, clean_up_run, detail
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
    queued_world,
    replace_pc,
    send_control,
    set_builtin,
)
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.contract_tables import ACTIONS
from tests.support.daemon_owner import Owner
from tests.support.daemon_person import Person, iso, with_pc
from tests.support.evidence_uploads import (
    begin_upload,
    fail_upload,
    file_data,
    finish_upload,
    put_chunks,
    result_with,
    status_upload,
    upload_file,
)
from tests.support.execution_reports import (
    closure_rows,
    granted_run,
    late_confirmation,
    progress_report,
    project_signals,
    ran_report,
    run_rows,
    run_state,
    start_task,
    unconfirmed_report,
)
from tests.support.project_locks import ordered_behind_row_lock

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.console_execution import World

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_PC_NAME = '모의 · Desk 2'


def _silent(person: Person) -> None:
    """Let the PC go unheard long enough to count as offline; it can still send requests."""
    person.clock[0] += timedelta(seconds=OFFLINE_AFTER_SECONDS + 1)


def _files(given: dict[str, Any], count: int) -> list[str]:
    ids = [artifact for step in given['job_spec']['input']['steps'] for artifact in step['artifact_ids']]
    return ids[:count]


async def _cleaned(person: Person, given: dict[str, Any], *, key: str | None = None) -> dict[str, Any]:
    response = await clean_up_run(person.client, person.headers, given['attempt_id'], key=key)
    assert response.status_code == 200, response.text
    return response.json()


async def _retry_open(isolated_db: Factory) -> bool:
    async with isolated_db() as db:
        closure = (await db.scalars(select(run_model.Closure).where(run_model.Closure.cause == 'cleanup'))).one()
        return closure.retry_open_at is not None


async def _evidence_count(isolated_db: Factory) -> int:
    async with isolated_db() as db:
        return len(list(await db.scalars(select(result_model.Evidence.id))))


def _claude_slots(used: int) -> Any:
    def edit(body: dict[str, Any]) -> None:
        for usage in body['capacity']['providers']:
            usage['used'] = used

    return edit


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


@pytest.mark.parametrize(('body', 'stored'), ACTIONS['action_reasons'])
async def test_a_cleanup_reason_is_kept_as_a_stop_reason_is(
    person: Person, project: UUID, isolated_db: Factory, body: dict[str, Any], stored: str | None
) -> None:
    """A blank sentence is none, and a written one is kept as sent."""
    _, given = await granted_run(person, project)
    _silent(person)
    response = await person.client.post(
        f'{API}/runs/{given["attempt_id"]}/cleanup',
        headers=person.headers | {'Idempotency-Key': 'reason-row'},
        json=body,
    )
    assert response.status_code == 200, response.text
    assert response.json()['reason'] == stored
    assert await closure_rows(isolated_db) == [('cleanup', person.owner_id, stored)]


async def test_cleaning_up_needs_project_access_and_qa_write(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Someone who cannot change the round sees why the button is off and is refused."""
    async with isolated_db.begin() as db:
        outsider_id = await add_human(db, email='outsider@example.org', hashed_password='fixture', role='user')
    outsider = await issue_session_headers(isolated_db, outsider_id)
    world, given = await granted_run(person, project)
    _silent(person)
    refused = await clean_up_run(person.client, outsider, given['attempt_id'])
    assert_contract_error(refused, 404, 'NOT_FOUND')

    await deny_permission(person)
    shown = await detail(person, project, world, given['attempt_id'])
    assert (shown['cleanupAllowed'], shown['cleanupDeniedReason']) == (False, '회차를 변경할 권한이 없습니다.')
    refused = await clean_up_run(person.client, person.headers, given['attempt_id'])
    assert_contract_error(refused, 403, 'SCOPE_DENIED')
    assert await run_state(isolated_db) == ('running', None, None, False)


async def test_a_cleanup_keeps_the_registered_evidence_and_the_confirmed_exit(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Count the files registered by then, expect no more, and say when the exit had been confirmed."""
    world, given = await granted_run(person, project)
    first, second = _files(given, 2)
    assert (await send_control(person, 'tasks.result', result_with(given, [first, second])))['ok'] is True
    assert (await upload_file(person, given, first, file_data(given, first)))['ok'] is True
    _silent(person)

    body = await _cleaned(person, given)

    assert body['preservedCount'] == 1
    assert body['exitConfirmedAt'] is not None
    shown = await detail(person, project, world, given['attempt_id'])
    assert shown['cleanup'] == body
    assert shown['pendingEvidence'] == 0
    assert sum(len(step['evidence']) for step in shown['steps']) == 1


@pytest.mark.parametrize(('request_kind', 'answer', 'changes'), ACTIONS['after_cleanup'])
async def test_a_cleaned_offer_answers_later_requests_without_changing_the_run(
    person: Person, project: UUID, isolated_db: Factory, request_kind: str, answer: str, *, changes: bool
) -> None:
    """Whatever the PC sends once it is back leaves the run, the evidence and the slot as they are."""
    _, given = await granted_run(person, project)
    first, second = _files(given, 2)
    accepted = result_with(given, [first, second])
    # A confirmation is only asked of a PC whose result did not confirm the exit; here it sent none at all.
    if request_kind != 'exit_confirmation':
        assert (await send_control(person, 'tasks.result', accepted))['ok'] is True
    _silent(person)
    await _cleaned(person, given)
    before = (await run_rows(isolated_db), await assignment_rows(isolated_db), await _evidence_count(isolated_db))

    if request_kind == 'start':
        answers = [await start_task(person, given, request_id='start')]
    elif request_kind == 'progress':
        answers = [await send_control(person, 'tasks.progress', progress_report(given, seq=9))]
    elif request_kind == 'artifacts':
        answers = [
            await begin_upload(person, given, second, file_data(given, second)),
            await status_upload(person, given, second),
            await fail_upload(person, given, second),
        ]
    elif request_kind == 'other_result':
        answers = [await send_control(person, 'tasks.result', ran_report(given, seq=5))]
    elif request_kind == 'accepted_result':
        answers = [await send_control(person, 'tasks.result', accepted)]
    else:
        reported = late_confirmation(given, 4, observed_at=iso(person.clock[0]))
        confirmed = await send_control(
            person, 'tasks.reconcile', {'held_task_ids': [], 'held': [], 'termination_updates': [reported]}
        )
        [decision] = confirmed['body']['decisions']
        assert (decision['termination_update_accepted'], decision['resolved']) == (True, True)
        async with isolated_db() as db:
            launch = (await db.scalars(select(dispatch_model.Launch))).one()
            confirmed_at = datetime.fromisoformat(reported['observed_at'])
            assert (launch.exit_state, launch.exit_confirmed_at) == ('confirmed', confirmed_at)
        answers = []

    for given_answer in answers:
        if answer == 'same_response':
            assert given_answer['ok'] is True, given_answer
            assert given_answer['body']['seq'] == accepted['seq']
        else:
            assert given_answer['error']['code'] == answer, given_answer
    after = (await run_rows(isolated_db), await assignment_rows(isolated_db), await _evidence_count(isolated_db))
    assert (after != before) is changes


async def test_the_exit_of_a_cleaned_run_is_recorded_once(person: Person, project: UUID, isolated_db: Factory) -> None:
    """A later confirmation of another time does not move the first one."""
    world, given = await granted_run(person, project)
    _silent(person)
    await _cleaned(person, given)
    times = [iso(person.clock[0]), iso(person.clock[0] + timedelta(seconds=30))]
    for observed_at in times:
        answer = await send_control(
            person,
            'tasks.reconcile',
            {
                'held_task_ids': [],
                'held': [],
                'termination_updates': [late_confirmation(given, 1, observed_at=observed_at)],
            },
        )
        assert answer['body']['decisions'][0]['termination_update_accepted'] is True
    shown = await detail(person, project, world, given['attempt_id'])
    assert datetime.fromisoformat(shown['cleanup']['exitConfirmedAt']) == datetime.fromisoformat(times[0])


@pytest.mark.parametrize(('commit', 'conditions', 'opens'), ACTIONS['retry_opened'])
async def test_a_retry_opens_with_the_first_commit_that_shows_the_run_over(
    person: Person,
    project: UUID,
    administrator: UUID,
    isolated_db: Factory,
    commit: str,
    conditions: list[str],
    *,
    opens: bool,
) -> None:
    """Write the time on the cleanup closure only when a condition holds in that commit."""
    _, given = await granted_run(person, project)
    if commit == 'cleanup':
        if conditions == ['exit_confirmed']:
            result = result_with(given, _files(given, 1))
            assert (await send_control(person, 'tasks.result', result))['ok'] is True
        if conditions == ['registration_ended']:
            await (await disconnect_pc(person, project, administrator))()
        else:
            _silent(person)
        await _cleaned(person, given)
    else:
        _silent(person)
        await _cleaned(person, given)
        assert not await _retry_open(isolated_db)
        person.clock[0] += timedelta(seconds=6)
        if commit == 'tasks.reconcile':
            reported = late_confirmation(given, 1, observed_at=iso(person.clock[0]))
            await send_control(
                person, 'tasks.reconcile', {'held_task_ids': [], 'held': [], 'termination_updates': [reported]}
            )
        elif commit == 'session.heartbeat':
            await person.report(_claude_slots(0 if conditions else 1))
        else:
            change = {'replacement': replace_pc, 'disconnect': disconnect_pc, 'account_disabled': disable_account}
            await (await change[commit](person, project, administrator))()

    assert await _retry_open(isolated_db) is opens


async def _other_person(person: Person, project: UUID, isolated_db: Factory) -> tuple[Person, dict[str, Any]]:
    """Another member with a connected PC, and the profiles their run request shows."""
    async with isolated_db.begin() as db:
        other_id = await add_human(db, email='other@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=other_id, project_id=project))
    other = await with_pc(person.client, isolated_db, other_id, person.clock, token='other-token')
    await other.connect()
    async with isolated_db.begin() as db:
        profile_id = await set_builtin(db, other_id, 'tc_default', 'C')
        profile = await accounts.find_profile(db, other_id, profile_id)
        assert profile is not None
    return other, {'tc': {'profileId': str(profile_id), 'revision': profile.revision}, 'review': None}


async def _new_attempt(world: World, headers: dict[str, str], seen: dict[str, Any]) -> str:
    response = await world.person.client.post(
        f'{API}/rounds/{world.round_id}/runs',
        json={'expectedProfiles': seen, 'items': [world.item(0, expected=1)]},
        headers=headers | {'Idempotency-Key': str(uuid4())},
    )
    [item] = response.json()['items']
    assert item['state'] == 'accepted', response.text
    return item['runId']


async def _replaced_pc(person: Person) -> Person:
    """Exchange a replacement PC for the person's and connect it."""
    owner = Owner(person.client, person.sessions, person.owner_id, person.clock)
    owner.headers = person.headers
    pc = await owner.connect('D3', 'replace')
    replacement = Person(person.client, person.sessions, person.owner_id, person.headers, person.clock, pc.token)
    replacement.device_id, replacement.generation = pc.device_id, pc.epoch
    await replacement.connect()
    return replacement


@pytest.mark.parametrize(('events', 'assignable'), ACTIONS['same_case_retry'])
async def test_a_new_attempt_waits_until_the_cleaned_run_is_over(
    person: Person, project: UUID, isolated_db: Factory, events: list[str], *, assignable: bool
) -> None:
    """Accept the new attempt, give it to no PC while the old process may run, and name the PC it may run on."""
    world, given = await granted_run(person, project)
    _silent(person)
    cleaned_at = person.clock[0]
    await _cleaned(person, given)
    await person.report(_claude_slots(1))
    requester, seen = person, world.seen()
    if events == ['requested_by_other_person']:
        requester, seen = await _other_person(person, project, isolated_db)
    run_id = await _new_attempt(world, requester.headers, seen)
    claimer = requester

    if events == ['capacity_observed_before_cleanup']:
        person.clock[0] += timedelta(seconds=6)
        await person.report(_claude_slots(0), observed_at=cleaned_at - timedelta(seconds=44))
    elif events == ['provider_slot_still_used']:
        person.clock[0] += timedelta(seconds=6)
        await person.report(_claude_slots(1))
    elif events == ['provider_slot_empty_after_cleanup']:
        person.clock[0] += timedelta(seconds=6)
        await person.report(_claude_slots(0))
    elif events == ['exit_confirmed']:
        reported = late_confirmation(given, 1, observed_at=iso(person.clock[0]))
        await send_control(
            person, 'tasks.reconcile', {'held_task_ids': [], 'held': [], 'termination_updates': [reported]}
        )
    elif events == ['registration_ended']:
        claimer = await _replaced_pc(person)

    offered = await claim_work(claimer)

    assert [offer['attempt_id'] for offer in offered] == ([run_id] if assignable else [])
    if not assignable:
        shown = await detail(person, project, world, run_id)
        assert (shown['attempt']['waitReason'], shown['attempt']['waitDeviceName']) == ('cleanup', _PC_NAME)


async def test_other_cases_do_not_wait_for_a_cleaned_run(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Only the TC that was cleaned up is held back."""
    world = await queued_world(person, project, 2)
    [given] = await claim_work(person)
    assert (await start_task(person, given))['body'] == {'granted': True}
    _silent(person)
    await _cleaned(person, given)
    await person.report(_claude_slots(1))
    await _new_attempt(world, person.headers, world.seen())

    [offered] = await claim_work(person)

    other = next(run for run, attempt, status in await world.runs() if status == 'waiting' and attempt == 1)
    assert offered['attempt_id'] == str(other)


@pytest.mark.parametrize('cleanup_first', [True, False], ids=['cleanup-first', 'file-first'])
async def test_a_cleanup_and_a_file_registration_take_turns(
    person: Person, project: UUID, isolated_db: Factory, *, cleanup_first: bool
) -> None:
    """The file is kept only when it was registered before the cleanup."""
    world, given = await granted_run(person, project)
    first, second = _files(given, 2)
    assert (await send_control(person, 'tasks.result', result_with(given, [first, second])))['ok'] is True
    data = file_data(given, first)
    assert (await begin_upload(person, given, first, data, upload_id='UP1'))['ok'] is True
    await put_chunks(person, given, first, data, upload_id='UP1')
    _silent(person)

    async def clean() -> Any:
        return await clean_up_run(person.client, person.headers, given['attempt_id'])

    async def finish() -> Any:
        return await finish_upload(person, given, first, upload_id='UP1')

    if cleanup_first:
        cleaned, finished = await ordered_behind_row_lock(isolated_db, 'qa_round', UUID(world.round_id), clean, finish)
        assert finished['error']['code'] == 'stale_dispatch', finished
    else:
        finished, cleaned = await ordered_behind_row_lock(isolated_db, 'qa_round', UUID(world.round_id), finish, clean)
        assert finished['ok'] is True, finished
    kept = 0 if cleanup_first else 1
    assert cleaned.status_code == 200, cleaned.text
    assert cleaned.json()['preservedCount'] == kept
    assert await _evidence_count(isolated_db) == kept
    assert await closure_rows(isolated_db) == [('cleanup', person.owner_id, 'the PC is gone')]


@pytest.mark.parametrize('cleanup_first', [True, False], ids=['cleanup-first', 'other-first'])
@pytest.mark.parametrize('other', ['confirmation', 'replacement', 'result'])
async def test_a_cleanup_and_another_end_leave_one_outcome(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory, other: str, *, cleanup_first: bool
) -> None:
    """Whichever commits first ends the run; the other neither ends it again nor deadlocks."""
    _, given = await granted_run(person, project)
    if other == 'confirmation':
        assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
    _silent(person)

    async def clean() -> Any:
        return await clean_up_run(person.client, person.headers, given['attempt_id'])

    if other == 'confirmation':

        async def end() -> Any:
            reported = late_confirmation(given, 4, observed_at=iso(person.clock[0]))
            return await send_control(
                person, 'tasks.reconcile', {'held_task_ids': [], 'held': [], 'termination_updates': [reported]}
            )

    elif other == 'replacement':
        end = await replace_pc(person, project, administrator)
    else:

        async def end() -> Any:
            return await send_control(person, 'tasks.result', ran_report(given))

    if cleanup_first:
        cleaned, ended = await ordered_behind_row_lock(isolated_db, 'account', person.owner_id, clean, end)
        assert cleaned.status_code == 200, cleaned.text
        assert [row[0] for row in await closure_rows(isolated_db)] == ['cleanup']
        if other == 'confirmation':
            assert ended['body']['decisions'][0]['termination_update_accepted'] is True
        elif other == 'result':
            assert ended['error']['code'] == 'stale_dispatch', ended
        assert (await run_state(isolated_db))[0] == 'aborted'
    else:
        ended, cleaned = await ordered_behind_row_lock(isolated_db, 'account', person.owner_id, end, clean)
        assert_contract_error(cleaned, 409, 'ALREADY_ENDED')
        cause = {'confirmation': ['outcome_unknown'], 'replacement': ['device_replaced'], 'result': []}[other]
        assert [row[0] for row in await closure_rows(isolated_db)] == cause
        assert (await run_state(isolated_db))[0] == ('recorded' if other == 'result' else 'aborted')
    assert (await assignment_rows(isolated_db))[0][3:] == (False, False)
