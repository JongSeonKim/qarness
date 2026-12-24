"""Cancel a waiting attempt or stop a running one, with replay, notifications and races."""

import asyncio
import hashlib

from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest

from sqlalchemy import select, update

from backend.app.execution.domain import job_spec
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import results as result_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import Round
from backend.app.user.model import AccountProject
from backend.app.user.service import add_human
from tests.support.console_accounts import API, assert_contract_error, issue_session_headers
from tests.support.console_actions import assignment_closers, cancel_run, clean_up_run, detail, stop_rows, stop_run
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import (
    assignment_rows,
    claim_work,
    deny_permission,
    disconnect_pc,
    job_rows,
    queued_world,
    replace_pc,
    send_control,
)
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.contract_tables import ACTIONS
from tests.support.daemon_control import WebSocketClient, request_payload
from tests.support.daemon_owner import Owner
from tests.support.daemon_pairing import example_step
from tests.support.evidence_uploads import (
    begin_upload,
    file_data,
    finish_upload,
    put_chunks,
    result_with,
    upload_file,
)
from tests.support.execution_reports import (
    closure_rows,
    ended_report,
    finalize_rounds,
    given_offer,
    granted_run,
    late_confirmation,
    progress_report,
    project_signals,
    ran_report,
    review_attempts,
    run_state,
    seal_records,
    start_task,
    unconfirmed_report,
)
from tests.support.project_locks import ordered_behind_row_lock

if TYPE_CHECKING:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]


async def _member(isolated_db: Factory, email: str, project: UUID | None) -> UUID:
    async with isolated_db.begin() as db:
        member = await add_human(db, email=email, hashed_password='fixture', role='user')
        if project is not None:
            db.add(AccountProject(account_id=member, project_id=project))
    return member


async def _launch_count(isolated_db: Factory) -> int:
    async with isolated_db() as db:
        return len(list(await db.scalars(select(dispatch_model.Launch))))


async def _round_version(isolated_db: Factory) -> int:
    async with isolated_db() as db:
        version = await db.scalar(select(Round.version).limit(1))
        assert version is not None
        return version


async def _new_signals(isolated_db: Factory, before: list[str]) -> list[str]:
    return sorted((await project_signals(isolated_db))[len(before) :])


async def _runs(isolated_db: Factory) -> list[UUID]:
    async with isolated_db() as db:
        return list(await db.scalars(select(run_model.Run.id).order_by(run_model.Run.attempt)))


async def _stop_count(isolated_db: Factory) -> int:
    async with isolated_db() as db:
        return len(list(await db.scalars(select(run_model.Stop))))


async def _ws_person(app: FastAPI, person: Person) -> WebSocketClient:
    headers = {'Authorization': f'Bearer {person.token}'}
    socket = await WebSocketClient.connect(app, headers=headers)
    assert isinstance(socket, WebSocketClient), socket
    hello = example_step('registration-browser.json', 'hello')['request']['body']
    answer = await socket.request(
        request_payload(
            op='session.hello',
            body=hello,
            request_id='hello',
            device_id=person.device_id,
            device_epoch=person.generation,
        )
    )
    assert isinstance(answer, dict), answer
    assert answer['ok'] is True, answer
    body = answer['body']
    assert isinstance(body, dict), body
    session_id = body['session_id']
    assert isinstance(session_id, str), session_id
    person.session_id = session_id
    return socket


def _cancel_reply(frame: dict[str, Any]) -> dict[str, Any]:
    return {
        'protocol_version': frame['protocol_version'],
        'op': 'tasks.cancel',
        'request_id': frame['request_id'],
        'device_id': frame['device_id'],
        'device_epoch': frame['device_epoch'],
        'session_id': frame['session_id'],
        'ok': True,
        'body': {'received': True},
    }


def held_body(given: dict[str, Any], *, state: str, seq: int) -> dict[str, Any]:
    """Build one reconcile held-task entry for the example offer."""
    return {
        'task_id': given['task_id'],
        'attempt_id': given['attempt_id'],
        'dispatch_gen': 1,
        'state': state,
        'seq': seq,
        'spec_fingerprint': job_spec.fingerprint(given['job_spec']),
    }


async def test_cancelling_a_waiting_run_ends_it_and_keeps_the_offer_open(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """End a waiting run at once while keeping its open offer for the PC."""
    _world, given = await given_offer(person, project)
    run_id = given['attempt_id']
    before = await project_signals(isolated_db)
    version = await _round_version(isolated_db)

    wrong = await cancel_run(person.client, person.headers, run_id, 2, key='wrong-attempt')
    assert_contract_error(wrong, 409, 'ATTEMPT_CHANGED')
    invalid = await stop_run(person.client, person.headers, run_id, 1, key='stop-waiting')
    assert_contract_error(invalid, 409, 'INVALID_STATE')
    assert await stop_rows(isolated_db) == []
    assert await run_state(isolated_db) == ('waiting', None, None, False)

    response = await cancel_run(person.client, person.headers, run_id, 1, key='cancel')
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {
        'runId': run_id,
        'status': 'aborted',
        'abortCause': 'waiting_cancelled',
        'endedAt': body['endedAt'],
    }
    assert body['endedAt'].endswith('Z')
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('waiting_cancelled', person.owner_id, None)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, False)]
    assert await job_rows(isolated_db) == [('terminal', None, 3)]
    assert await _round_version(isolated_db) == version + 1
    assert await _new_signals(isolated_db, before) == ['round.changed', 'run.changed']
    waiting = held_body(given, state='waiting', seq=1)
    reconciled = await send_control(person, 'tasks.reconcile', {'held_task_ids': [given['task_id']], 'held': [waiting]})
    assert reconciled['ok'] is True
    assert reconciled['body']['decisions'][0]['cancel_requested'] is True
    assert reconciled['body']['decisions'][0]['start_decision'] == 'not_seen'
    assert reconciled['body']['missing'] == []
    forgotten = await send_control(person, 'tasks.reconcile', {'held_task_ids': [], 'held': []})
    assert forgotten['ok'] is True
    assert forgotten['body']['missing'] == []
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert await assignment_closers(isolated_db) == [('server', True)]
    resolved = await send_control(person, 'tasks.reconcile', {'held_task_ids': [given['task_id']], 'held': [waiting]})
    assert resolved['ok'] is True
    assert resolved['body']['decisions'][0]['resolved'] is True
    assert resolved['body']['decisions'][0]['cancel_requested'] is True
    assert resolved['body']['decisions'][0]['accepted_result_seq'] is None
    assert resolved['body']['missing'] == []
    late = await send_control(person, 'tasks.result', ended_report(given, state='canceled', reason='cancel'))
    assert late['ok'] is False
    assert late['error']['code'] == 'stale_dispatch'

    replay = await cancel_run(person.client, person.headers, run_id, 1, key='cancel')
    assert replay.status_code == 200
    assert replay.json() == body
    lookup = await person.client.get(f'{API}/me/requests/cancel', headers=person.headers)
    assert lookup.status_code == 200
    assert lookup.json() == body
    changed = await cancel_run(person.client, person.headers, run_id, 2, key='cancel')
    assert_contract_error(changed, 409, 'REQUEST_CHANGED')
    again = await cancel_run(person.client, person.headers, run_id, 1, key='another')
    assert_contract_error(again, 409, 'ALREADY_ENDED')
    assert await _new_signals(isolated_db, before) == ['round.changed', 'run.changed']
    assert await job_rows(isolated_db) == [('terminal', None, 3)]


async def test_cancelling_a_run_that_has_no_offer_releases_nothing(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Cancel a queued run that has no offer without touching any PC or slot."""
    await queued_world(person, project)
    [run_id] = await _runs(isolated_db)

    response = await cancel_run(person.client, person.headers, str(run_id), 1, key='cancel-queued')

    assert response.status_code == 200, response.text
    assert response.json()['abortCause'] == 'waiting_cancelled'
    assert await assignment_rows(isolated_db) == []
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('waiting_cancelled', person.owner_id, None)]


async def test_a_running_run_can_be_stopped_once_with_a_reason(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Store one stop request with its reason, replay it, and refuse another."""
    _world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    before_signals = await project_signals(isolated_db)
    round_version = await _round_version(isolated_db)

    cancel = await cancel_run(person.client, person.headers, run_id, 1, key='cancel-running')
    assert_contract_error(cancel, 409, 'USE_STOP')
    assert await stop_rows(isolated_db) == []
    bad = await stop_run(person.client, person.headers, run_id, 2, key='bad-attempt')
    assert_contract_error(bad, 409, 'ATTEMPT_CHANGED')

    response = await stop_run(person.client, person.headers, run_id, 1, reason='사람이 멈춤', key='stop')
    assert response.status_code == 202, response.text
    body = response.json()
    assert body == {
        'runId': run_id,
        'phase': 'requested',
        'exitUnconfirmed': False,
        'pendingEvidence': None,
    }
    async with isolated_db() as db:
        stop = await db.get_one(run_model.Stop, UUID(run_id))
        assert (stop.actor_id, stop.reason, stop.requested_at, stop.received_at) == (
            person.owner_id,
            '사람이 멈춤',
            person.clock[0],
            None,
        )
    assert await run_state(isolated_db) == ('running', None, None, False)
    assert await job_rows(isolated_db) == [('start_granted', None, 4)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]
    assert await _round_version(isolated_db) == round_version
    assert await _new_signals(isolated_db, before_signals) == ['run.changed']
    held = held_body(given, state='running', seq=3)
    reconciled = await send_control(person, 'tasks.reconcile', {'held_task_ids': [given['task_id']], 'held': [held]})
    assert reconciled['ok'] is True
    assert reconciled['body']['decisions'][0]['cancel_requested'] is True
    assert reconciled['body']['decisions'][0]['start_decision'] == 'granted'
    assert reconciled['body']['missing'] == []

    replay = await stop_run(person.client, person.headers, run_id, 1, reason='사람이 멈춤', key='stop')
    assert replay.status_code == 202
    assert replay.json() == body
    lookup = await person.client.get(f'{API}/me/requests/stop', headers=person.headers)
    assert lookup.status_code == 200
    assert lookup.json() == body
    changed = await stop_run(person.client, person.headers, run_id, 1, reason='다른 사유', key='stop')
    assert_contract_error(changed, 409, 'REQUEST_CHANGED')
    again = await stop_run(person.client, person.headers, run_id, 1, reason='다시', key='another-stop')
    assert_contract_error(again, 409, 'STOP_REQUESTED')
    assert await _stop_count(isolated_db) == 1


async def test_action_bodies_are_validated_before_they_change_anything(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Reject malformed bodies, attempt numbers and idempotency keys with 422."""
    _, given = await granted_run(person, project)
    run_id = given['attempt_id']
    for response in (
        await person.client.post(
            f'{API}/runs/{run_id}/stop',
            headers=person.headers | {'Idempotency-Key': 'nul-reason'},
            json={'expectedAttemptNo': 1, 'reason': 'bad\x00reason'},
        ),
        # A JSON escape can name half of a surrogate pair, which no store can keep.
        await person.client.post(
            f'{API}/runs/{run_id}/stop',
            headers=person.headers | {'Idempotency-Key': 'surrogate-reason', 'Content-Type': 'application/json'},
            content=b'{"expectedAttemptNo": 1, "reason": "\\ud800"}',
        ),
        await person.client.post(
            f'{API}/runs/{run_id}/stop',
            headers=person.headers | {'Idempotency-Key': 'zero-attempt'},
            json={'expectedAttemptNo': 0, 'reason': 'stop'},
        ),
        await person.client.post(f'{API}/runs/{run_id}/cancel', headers=person.headers, json={'expectedAttemptNo': 1}),
        await person.client.post(
            f'{API}/runs/{run_id}/cancel',
            headers=person.headers | {'Idempotency-Key': '   '},
            json={'expectedAttemptNo': 1},
        ),
    ):
        assert response.status_code == 422, response.text
        assert response.json()['code'] == 'INVALID_PAYLOAD', response.text
    assert await stop_rows(isolated_db) == []
    assert await run_state(isolated_db) == ('running', None, None, False)


@pytest.mark.parametrize(('body', 'stored'), ACTIONS['action_reasons'])
async def test_action_reasons_are_saved_optional_and_keep_written_text(
    person: Person, project: UUID, isolated_db: Factory, body: dict[str, Any], stored: str | None
) -> None:
    """Accept every reason form, keep a written sentence as sent, and show who stopped the run without one."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    response = await person.client.post(
        f'{API}/runs/{run_id}/stop',
        headers=person.headers | {'Idempotency-Key': 'stop-reason-row'},
        json=body,
    )
    assert response.status_code == 202, response.text
    assert (await stop_rows(isolated_db))[0][1] == stored
    assert (await send_control(person, 'tasks.result', ran_report(given)))['ok'] is True
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('human_stop', person.owner_id, stored)]
    ended = await detail(person, project, world, run_id)
    assert ended['abortActor'] == 'member@example.org'
    assert ended['abortReason'] == stored


async def test_action_reason_forms_replay_as_one_request(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Treat omitted, null and blank reasons as the same request and refuse another sentence under the key."""
    _, given = await granted_run(person, project)
    run_id = given['attempt_id']
    empty = [body for body, stored in ACTIONS['action_reasons'] if stored is None]
    written = next(body for body, stored in ACTIONS['action_reasons'] if stored is not None)
    headers = person.headers | {'Idempotency-Key': 'normalized-reason'}
    first = await person.client.post(f'{API}/runs/{run_id}/stop', headers=headers, json=empty[0])
    assert first.status_code == 202, first.text
    for body in empty[1:]:
        replayed = await person.client.post(f'{API}/runs/{run_id}/stop', headers=headers, json=body)
        assert replayed.status_code == 202, replayed.text
        assert replayed.json() == first.json()
    changed = await person.client.post(f'{API}/runs/{run_id}/stop', headers=headers, json=written)
    assert_contract_error(changed, 409, 'REQUEST_CHANGED')
    assert await _stop_count(isolated_db) == 1


async def test_a_stopping_progress_and_result_end_a_stopped_run_as_human_stop(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Receive stopping progress, then end a stopped run as human_stop without a verdict."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    before_signals = await project_signals(isolated_db)
    stopped = await stop_run(person.client, person.headers, run_id, 1, reason='사람 사유', key='stop')
    assert stopped.status_code == 202
    detail_before = await detail(person, project, world, run_id)
    assert detail_before['attempt']['stop'] == {
        'runId': run_id,
        'phase': 'requested',
        'exitUnconfirmed': False,
        'pendingEvidence': None,
    }
    assert detail_before['pendingEvidence'] is None
    assert detail_before['exitUnconfirmed'] is False
    assert 'exitUnconfirmed' not in detail_before['attempt']

    progress = progress_report(given, 3, state='stopping', stage='stop', reason='cancel')
    assert (await send_control(person, 'tasks.progress', progress))['ok'] is True
    async with isolated_db() as db:
        stop = await db.get_one(run_model.Stop, UUID(run_id))
        assert stop.received_at == person.clock[0]
    assert await job_rows(isolated_db) == [('start_granted', None, 5)]
    assert await _new_signals(isolated_db, before_signals) == ['run.changed', 'run.changed']
    stopping = await detail(person, project, world, run_id)
    assert stopping['attempt']['stop']['phase'] == 'terminating'
    assert stopping['attempt']['stop']['pendingEvidence'] is None

    result = ran_report(given, seq=4)
    assert (await send_control(person, 'tasks.result', result))['ok'] is True
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('human_stop', person.owner_id, '사람 사유')]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert await assignment_closers(isolated_db) == [('result', True)]
    assert await review_attempts(isolated_db) == []
    assert len(await seal_records(isolated_db)) == 1
    assert await job_rows(isolated_db) == [('terminal', None, 6)]
    async with isolated_db() as db:
        stop = await db.get_one(run_model.Stop, UUID(run_id))
        assert stop.received_at == person.clock[0]
    ended = await detail(person, project, world, run_id)
    assert ended['attempt']['status'] == 'aborted'
    assert ended['attempt']['abortCause'] == 'human_stop'
    assert ended['attempt']['verdict'] is None
    assert ended['attempt']['stop'] == {
        'runId': run_id,
        'phase': 'aborted',
        'exitUnconfirmed': False,
        'pendingEvidence': 0,
    }
    assert ended['abortCause'] == 'human_stop'
    assert ended['abortActor'] == 'member@example.org'
    assert ended['abortReason'] == '사람 사유'
    assert ended['pendingEvidence'] == 0
    after = await send_control(
        person,
        'tasks.reconcile',
        {'held_task_ids': [given['task_id']], 'held': [held_body(given, state='canceled', seq=4)]},
    )
    assert after['ok'] is True
    assert after['body']['decisions'][0]['cancel_requested'] is True
    assert after['body']['decisions'][0]['accepted_result_seq'] == 4
    assert 'resolved' not in after['body']['decisions'][0]


async def test_a_result_stored_after_a_stop_records_its_receipt_and_ends_as_human_stop(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Record receipt when a result arrives after a stop and end as human_stop."""
    _world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    assert (await stop_run(person.client, person.headers, run_id, 1, reason='멈춤', key='stop')).status_code == 202
    assert (await send_control(person, 'tasks.result', ran_report(given)))['ok'] is True
    async with isolated_db() as db:
        stop = await db.get_one(run_model.Stop, UUID(run_id))
        assert stop.received_at == person.clock[0]
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('human_stop', person.owner_id, '멈춤')]


async def test_a_stop_while_files_are_pending_shows_evidence_pending_and_finishes_as_human_stop(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Show pending files after a stop and finish them as human_stop."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    artifact_id = given['job_spec']['input']['steps'][0]['artifact_ids'][0]
    assert (await send_control(person, 'tasks.result', result_with(given, [artifact_id])))['ok'] is True
    assert await run_state(isolated_db) == ('running', None, None, False)

    stopped = await stop_run(person.client, person.headers, run_id, 1, reason='파일 기다리며 중단', key='stop')
    assert stopped.status_code == 202, stopped.text
    assert stopped.json() == {
        'runId': run_id,
        'phase': 'evidence_pending',
        'exitUnconfirmed': False,
        'pendingEvidence': 1,
    }
    async with isolated_db() as db:
        stop = await db.get_one(run_model.Stop, UUID(run_id))
        assert stop.received_at == person.clock[0]
    mid = await detail(person, project, world, run_id)
    assert mid['attempt']['stop'] == stopped.json()
    assert mid['pendingEvidence'] == 1

    data = file_data(given, artifact_id)
    assert (await begin_upload(person, given, artifact_id, data, upload_id='UP1'))['ok'] is True
    await put_chunks(person, given, artifact_id, data, upload_id='UP1')
    finished = await finish_upload(person, given, artifact_id, upload_id='UP1')
    assert finished['ok'] is True, finished
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('human_stop', person.owner_id, '파일 기다리며 중단')]
    assert await assignment_closers(isolated_db) == [('result', True)]
    assert await review_attempts(isolated_db) == []
    assert len(await seal_records(isolated_db)) == 1
    ended = await detail(person, project, world, run_id)
    assert ended['attempt']['stop']['phase'] == 'aborted'
    assert ended['abortActor'] == 'member@example.org'
    assert ended['abortReason'] == '파일 기다리며 중단'
    assert ended['pendingEvidence'] == 0


@pytest.mark.parametrize(
    'changes',
    [
        {'state': 'succeeded', 'observed_model': 'other-model'},
        {'state': 'failed', 'reason': 'cli_error', 'observed_model': 'other-model'},
    ],
    ids=['verdict-from-another-model', 'failure-from-another-model'],
)
async def test_stopping_shows_model_mismatch_when_the_stored_result_used_another_model(
    person: Person, project: UUID, isolated_db: Factory, changes: dict[str, Any]
) -> None:
    """Read the stored result's producer and model while the last files are still pending."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    artifact_id = given['job_spec']['input']['steps'][0]['artifact_ids'][0]
    report = result_with(given, [artifact_id], model_source='provider_event', **changes)
    assert (await send_control(person, 'tasks.result', report))['ok'] is True
    stopped = await stop_run(person.client, person.headers, run_id, 1, reason='모델 확인', key='model-stop')
    assert stopped.status_code == 202, stopped.text
    assert stopped.json()['phase'] == 'evidence_pending'
    shown = await detail(person, project, world, run_id)
    assert shown['abortCause'] == 'model_mismatch'


async def test_a_finish_that_commits_before_the_stop_keeps_the_verdict(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """A verdict committed before the stop stays recorded and refuses the stop."""
    _world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    artifact_id = given['job_spec']['input']['steps'][0]['artifact_ids'][0]
    assert (await send_control(person, 'tasks.result', result_with(given, [artifact_id])))['ok'] is True
    finished = await upload_file(person, given, artifact_id, file_data(given, artifact_id))
    assert finished['ok'] is True, finished
    assert (await run_state(isolated_db))[0] == 'recorded'
    stopped = await stop_run(person.client, person.headers, run_id, 1, reason='늦은 중단', key='late-stop')
    assert_contract_error(stopped, 409, 'ALREADY_ENDED')
    assert await stop_rows(isolated_db) == []


async def test_results_after_a_server_closed_offer_replay_or_go_stale(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """A report for a server-closed offer replays the same result or answers stale_dispatch."""
    _, given = await granted_run(person, project)
    artifact_id = given['job_spec']['input']['steps'][0]['artifact_ids'][0]
    stored = result_with(given, [artifact_id])
    assert (await send_control(person, 'tasks.result', stored))['ok'] is True
    async with isolated_db.begin() as db:
        await db.execute(update(dispatch_model.Assignment).values(closed_at=person.clock[0], closed_by='server'))
    replay = await send_control(person, 'tasks.result', stored)
    assert replay['ok'] is True
    assert replay['body']['seq'] == stored['seq']
    other = await send_control(person, 'tasks.result', ran_report(given, seq=5))
    assert other['ok'] is False
    assert other['error']['code'] == 'stale_dispatch'
    assert await assignment_closers(isolated_db) == [('server', True)]


async def test_a_cancel_acknowledgement_records_receipt_once(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Record the PC's tasks.cancel acknowledgement once and show terminating."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    socket = await _ws_person(app, person)
    async with socket:
        assert (await stop_run(person.client, person.headers, run_id, 1, reason='확인', key='stop')).status_code == 202
        frame = await socket.receive()
        assert frame['op'] == 'tasks.cancel'
        assert frame['protocol_version'] == 1
        assert frame['device_id'] == 'D2'
        assert frame['device_epoch'] == 8
        assert frame['body'] == {'task_id': given['task_id'], 'attempt_id': run_id, 'dispatch_gen': 1}
        socket.reply(_cancel_reply(frame))
        async with asyncio.timeout(5):
            while True:
                async with isolated_db() as db:
                    stop = await db.get_one(run_model.Stop, UUID(run_id))
                if stop.received_at is not None:
                    break
                await asyncio.sleep(0.01)
        assert await job_rows(isolated_db) == [('start_granted', None, 5)]
        shown = await detail(person, project, world, run_id)
        assert shown['attempt']['stop']['phase'] == 'terminating'
        socket.reply(_cancel_reply(frame))
        await asyncio.sleep(0.05)
        assert await job_rows(isolated_db) == [('start_granted', None, 5)]


@pytest.mark.parametrize(('event', 'expected'), ACTIONS['stop_received'])
async def test_stop_received_records_only_the_first_receipt_path(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory, event: str, *, expected: bool
) -> None:
    """Record receipt at the acknowledgement, stopping progress or stored result, and not elsewhere."""
    _world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    key = f'receipt-{event}'
    if event in ('cancel_sent', 'cancel_acknowledged'):
        socket = await _ws_person(app, person)
        async with socket:
            stopped = await stop_run(person.client, person.headers, run_id, 1, reason='수신', key=key)
            assert stopped.status_code == 202, stopped.text
            frame = await socket.receive()
            assert frame['op'] == 'tasks.cancel'
            if event == 'cancel_acknowledged':
                socket.reply(_cancel_reply(frame))
                async with asyncio.timeout(5):
                    while True:
                        if (await stop_rows(isolated_db))[0][3] is not None:
                            break
                        await asyncio.sleep(0.01)
    else:
        stopped = await stop_run(person.client, person.headers, run_id, 1, reason='수신', key=key)
        assert stopped.status_code == 202, stopped.text
        if event == 'progress_stopping':
            answer = await send_control(
                person, 'tasks.progress', progress_report(given, 3, state='stopping', stage='stop', reason='cancel')
            )
            assert answer['ok'] is True, answer
        elif event == 'progress_running':
            answer = await send_control(person, 'tasks.progress', progress_report(given, 3, state='running'))
            assert answer['ok'] is True, answer
        elif event == 'result_stored':
            answer = await send_control(person, 'tasks.result', ran_report(given))
            assert answer['ok'] is True, answer
        elif event == 'reconcile_answered':
            held = held_body(given, state='running', seq=3)
            answer = await send_control(
                person, 'tasks.reconcile', {'held_task_ids': [given['task_id']], 'held': [held]}
            )
            assert answer['ok'] is True, answer
    assert ((await stop_rows(isolated_db))[0][3] is not None) is expected


async def test_cancelling_a_waiting_offer_notifies_its_pc_and_keeps_the_offer_open(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Notify the PC when a waiting offer is cancelled and keep the offer open."""
    _world, given = await given_offer(person, project)
    run_id = given['attempt_id']
    socket = await _ws_person(app, person)
    async with socket:
        response = await cancel_run(person.client, person.headers, run_id, 1, key='cancel-waiting')
        assert response.status_code == 200, response.text
        frame = await socket.receive()
        assert frame['op'] == 'tasks.cancel'
        assert frame['body'] == {'task_id': given['task_id'], 'attempt_id': run_id, 'dispatch_gen': 1}
        socket.reply(_cancel_reply(frame))
        await asyncio.sleep(0.05)
    assert await stop_rows(isolated_db) == []
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, False)]
    assert await closure_rows(isolated_db) == [('waiting_cancelled', person.owner_id, None)]
    assert await job_rows(isolated_db) == [('terminal', None, 3)]


async def test_other_project_members_can_cancel_and_stop_runs(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Let another project member cancel and stop the requester's runs."""
    other_id = await _member(isolated_db, 'other@example.org', project)
    other = await issue_session_headers(isolated_db, other_id)
    world = await queued_world(person, project, 2)
    [given] = await claim_work(person)
    assert (await start_task(person, given, request_id='start'))['body'] == {'granted': True}
    runs = await world.runs()
    run_id = given['attempt_id']
    waiting_id = next(str(run) for run, _, status in runs if str(run) != run_id and status == 'waiting')
    stopped = await stop_run(person.client, other, run_id, 1, reason='다른 사람 중단', key='other-stop')
    assert stopped.status_code == 202, stopped.text
    async with isolated_db() as db:
        row = await db.get_one(run_model.Stop, UUID(run_id))
        assert row.actor_id == other_id
    assert (await send_control(person, 'tasks.result', ran_report(given)))['ok'] is True
    assert ('human_stop', other_id, '다른 사람 중단') in await closure_rows(isolated_db)
    shown = await detail(person, project, world, run_id)
    assert shown['abortActor'] == 'other@example.org'

    cancelled = await cancel_run(person.client, other, waiting_id, 1, key='other-cancel')
    assert cancelled.status_code == 200, cancelled.text
    assert ('waiting_cancelled', other_id, None) in await closure_rows(isolated_db)


async def test_stop_and_cancel_require_project_access_and_qa_write(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Require project access for both actions and console.qa.write before judging."""
    outsider = await issue_session_headers(isolated_db, await _member(isolated_db, 'outsider@example.org', None))
    _world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    for response in (
        await stop_run(person.client, outsider, run_id, 1, key='outsider-stop'),
        await cancel_run(person.client, outsider, run_id, 1, key='outsider-cancel'),
    ):
        assert_contract_error(response, 404, 'NOT_FOUND')
    assert await stop_rows(isolated_db) == []
    assert await run_state(isolated_db) == ('running', None, None, False)

    await deny_permission(person)
    for response in (
        await stop_run(person.client, person.headers, run_id, 1, key='denied-stop'),
        await cancel_run(person.client, person.headers, run_id, 1, key='denied-cancel'),
    ):
        assert_contract_error(response, 403, 'SCOPE_DENIED')
    assert await stop_rows(isolated_db) == []
    assert await run_state(isolated_db) == ('running', None, None, False)


async def test_cancel_and_stop_on_a_finalized_round_answer_already_ended(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Answer already_ended on a finalized round's recorded run."""
    _, given = await granted_run(person, project)
    run_id = given['attempt_id']
    assert (await send_control(person, 'tasks.result', ran_report(given)))['ok'] is True
    await finalize_rounds(person)
    for response in (
        await cancel_run(person.client, person.headers, run_id, 1, key='frozen-cancel'),
        await stop_run(person.client, person.headers, run_id, 1, key='frozen-stop'),
    ):
        assert_contract_error(response, 409, 'ALREADY_ENDED')
    assert await stop_rows(isolated_db) == []


async def test_a_resend_start_after_a_stop_is_refused_as_canceled_without_a_new_launch(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """A resent start after a stop answers canceled and adds no launch."""
    _, given = await granted_run(person, project)
    run_id = given['attempt_id']
    assert (await stop_run(person.client, person.headers, run_id, 1, reason='멈춤', key='stop')).status_code == 202
    answer = await start_task(person, given, request_id='start')
    assert answer['ok'] is True
    assert answer['body'] == {'granted': False, 'reason': 'canceled'}
    assert await _launch_count(isolated_db) == 1
    assert await run_state(isolated_db) == ('running', None, None, False)


@pytest.mark.parametrize('cancel_first', [True, False])
async def test_cancel_and_start_take_turns(
    person: Person, project: UUID, isolated_db: Factory, *, cancel_first: bool
) -> None:
    """Serialize cancel and start so exactly one outcome commits without a deadlock."""
    _world, given = await given_offer(person, project)
    run_id = given['attempt_id']

    async def start() -> Any:
        return await start_task(person, given, request_id='race-start')

    async def cancel() -> Any:
        return await cancel_run(person.client, person.headers, run_id, 1, key='race-cancel')

    if cancel_first:
        cancel_answer, start_answer = await ordered_behind_row_lock(
            isolated_db, 'account', person.owner_id, cancel, start
        )
        assert cancel_answer.status_code == 200
        assert start_answer['body'] == {'granted': False, 'reason': 'canceled'}
        assert await run_state(isolated_db) == ('aborted', None, None, True)
        assert await closure_rows(isolated_db) == [('waiting_cancelled', person.owner_id, None)]
        assert await _launch_count(isolated_db) == 0
    else:
        start_answer, cancel_answer = await ordered_behind_row_lock(
            isolated_db, 'account', person.owner_id, start, cancel
        )
        assert start_answer['body'] == {'granted': True}
        assert_contract_error(cancel_answer, 409, 'USE_STOP')
        assert await run_state(isolated_db) == ('running', None, None, False)
        assert await closure_rows(isolated_db) == []
        assert await _launch_count(isolated_db) == 1


@pytest.mark.parametrize('stop_first', [True, False])
async def test_stop_and_result_take_turns(
    person: Person, project: UUID, isolated_db: Factory, *, stop_first: bool
) -> None:
    """Serialize stop and result so either outcome commits once without a deadlock."""
    _world, given = await granted_run(person, project)
    run_id = given['attempt_id']

    async def stop() -> Any:
        return await stop_run(person.client, person.headers, run_id, 1, reason='경합 중단', key='race-stop')

    async def result() -> Any:
        return await send_control(person, 'tasks.result', ran_report(given))

    if stop_first:
        stop_answer, result_answer = await ordered_behind_row_lock(
            isolated_db, 'account', person.owner_id, stop, result
        )
        assert stop_answer.status_code == 202
        assert result_answer['ok'] is True
        assert await run_state(isolated_db) == ('aborted', None, None, True)
        assert await closure_rows(isolated_db) == [('human_stop', person.owner_id, '경합 중단')]
        assert await review_attempts(isolated_db) == []
    else:
        result_answer, stop_answer = await ordered_behind_row_lock(
            isolated_db, 'account', person.owner_id, result, stop
        )
        assert result_answer['ok'] is True
        assert_contract_error(stop_answer, 409, 'ALREADY_ENDED')
        assert (await run_state(isolated_db))[0] == 'recorded'
        assert await closure_rows(isolated_db) == []
        assert len(await review_attempts(isolated_db)) == 1
    assert await assignment_closers(isolated_db) == [('result', True)]
    assert await _launch_count(isolated_db) == 1


@pytest.mark.parametrize('stop_first', [True, False])
async def test_stop_and_last_file_finish_take_turns(
    person: Person, project: UUID, isolated_db: Factory, *, stop_first: bool
) -> None:
    """Serialize stop and last-file finish so either outcome commits once without a deadlock."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    artifact_id = given['job_spec']['input']['steps'][0]['artifact_ids'][0]
    assert (await send_control(person, 'tasks.result', result_with(given, [artifact_id])))['ok'] is True
    data = file_data(given, artifact_id)
    assert (await begin_upload(person, given, artifact_id, data, upload_id='UP1'))['ok'] is True
    await put_chunks(person, given, artifact_id, data, upload_id='UP1')

    async def stop() -> Any:
        return await stop_run(person.client, person.headers, run_id, 1, reason='파일 경합', key='race-stop')

    async def finish() -> Any:
        return await finish_upload(person, given, artifact_id, upload_id='UP1')

    if stop_first:
        stop_answer, finish_answer = await ordered_behind_row_lock(
            isolated_db, 'qa_round', UUID(world.round_id), stop, finish
        )
        assert stop_answer.status_code == 202
        assert finish_answer['ok'] is True, finish_answer
        assert await run_state(isolated_db) == ('aborted', None, None, True)
        assert await closure_rows(isolated_db) == [('human_stop', person.owner_id, '파일 경합')]
    else:
        finish_answer, stop_answer = await ordered_behind_row_lock(
            isolated_db, 'qa_round', UUID(world.round_id), finish, stop
        )
        assert finish_answer['ok'] is True, finish_answer
        assert_contract_error(stop_answer, 409, 'ALREADY_ENDED')
        assert await run_state(isolated_db) == ('recorded', 'PASS', 'all as expected', True)
        assert await closure_rows(isolated_db) == []
    assert await assignment_closers(isolated_db) == [('result', True)]


@pytest.mark.parametrize(('closer', 'expected'), ACTIONS['assignment_closers'])
async def test_assignment_closers_are_recorded_by_each_closing_path(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory, closer: str, expected: str
) -> None:
    """Close an offer as a judged result or as the server, as the closing path says."""
    if closer == 'result_judged':
        _world, given = await granted_run(person, project)
        assert (await send_control(person, 'tasks.result', ran_report(given)))['ok'] is True
        assert (await run_state(isolated_db))[0] == 'recorded'
    elif closer == 'last_file_settled':
        _world, given = await granted_run(person, project)
        artifact_id = given['job_spec']['input']['steps'][0]['artifact_ids'][0]
        assert (await send_control(person, 'tasks.result', result_with(given, [artifact_id])))['ok'] is True
        finished = await upload_file(person, given, artifact_id, file_data(given, artifact_id))
        assert finished['ok'] is True, finished
    elif closer == 'not_started_report':
        _world, given = await granted_run(person, project)
        stopped = await stop_run(
            person.client, person.headers, given['attempt_id'], 1, reason='중단 뒤 보고', key='stop-before-report'
        )
        assert stopped.status_code == 202, stopped.text
        report = await send_control(person, 'tasks.result', ended_report(given, state='canceled', reason='cancel'))
        assert report['ok'] is True, report
        assert await closure_rows(isolated_db) == [('human_stop', person.owner_id, '중단 뒤 보고')]
    elif closer == 'termination_update':
        _world, given = await granted_run(person, project)
        assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
        answer = await send_control(
            person,
            'tasks.reconcile',
            {
                'held_task_ids': [],
                'held': [],
                'termination_updates': [late_confirmation(given, 4, observed_at='2026-12-23T01:00:59.000Z')],
            },
        )
        assert answer['ok'] is True, answer
        assert answer['body']['decisions'][0]['termination_update_accepted'] is True
    elif closer == 'cleanup':
        _world, given = await granted_run(person, project)
        assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
        cleaned = await clean_up_run(person.client, person.headers, given['attempt_id'])
        assert cleaned.status_code == 200, cleaned.text
    elif closer == 'replacement':
        _world, given = await given_offer(person, project)
        cancelled = await cancel_run(person.client, person.headers, given['attempt_id'], 1, key='cancel-replacement')
        assert cancelled.status_code == 200, cancelled.text
        await (await replace_pc(person, project, administrator))()
    elif closer == 'return_to_queue':
        _world, given = await given_offer(person, project)
        cancelled = await cancel_run(person.client, person.headers, given['attempt_id'], 1, key='cancel-disconnect')
        assert cancelled.status_code == 200, cancelled.text
        await (await disconnect_pc(person, project, administrator))()
    else:
        _world, given = await given_offer(person, project)
        cancelled = await cancel_run(person.client, person.headers, given['attempt_id'], 1, key='cancel-reconcile')
        assert cancelled.status_code == 200, cancelled.text
        answer = await send_control(person, 'tasks.reconcile', {'held_task_ids': [], 'held': []})
        assert answer['ok'] is True, answer
    assert await assignment_closers(isolated_db) == [(expected, True)]


@pytest.mark.parametrize('confirm_first', [True, False], ids=['confirmation-first', 'stop-first'])
async def test_a_late_confirmation_and_a_stop_leave_one_outcome(
    person: Person, project: UUID, isolated_db: Factory, *, confirm_first: bool
) -> None:
    """Let either commit first: one closure, one seal, no deadlock and the matching answer."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
    update = late_confirmation(given, 4, observed_at='2026-12-23T01:00:59.000Z')

    async def confirm() -> Any:
        return await send_control(
            person,
            'tasks.reconcile',
            {'held_task_ids': [], 'held': [], 'termination_updates': [update]},
        )

    async def stop() -> Any:
        return await stop_run(person.client, person.headers, run_id, 1, reason='경합 중단', key='race-stop')

    if confirm_first:
        confirm_answer, stop_answer = await ordered_behind_row_lock(
            isolated_db, 'qa_round', UUID(world.round_id), confirm, stop
        )
    else:
        stop_answer, confirm_answer = await ordered_behind_row_lock(
            isolated_db, 'qa_round', UUID(world.round_id), stop, confirm
        )

    assert confirm_answer['ok'] is True, confirm_answer
    [decision] = confirm_answer['body']['decisions']
    assert decision['termination_update_accepted'] is True
    assert decision['accepted_result_seq'] == 4
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await assignment_closers(isolated_db) == [('result', True)]
    assert len(await closure_rows(isolated_db)) == 1
    assert len(await seal_records(isolated_db)) == 1
    if confirm_first:
        assert_contract_error(stop_answer, 409, 'ALREADY_ENDED')
        assert decision['cancel_requested'] is False
        assert await closure_rows(isolated_db) == [('outcome_unknown', None, None)]
        assert await stop_rows(isolated_db) == []
    else:
        assert stop_answer.status_code == 202, stop_answer.text
        assert decision['cancel_requested'] is True
        assert await closure_rows(isolated_db) == [('human_stop', person.owner_id, '경합 중단')]
        [(stored_run, reason, _, received)] = await stop_rows(isolated_db)
        assert (stored_run, reason, received is not None) == (UUID(run_id), '경합 중단', True)


async def test_a_late_confirmation_and_its_resend_end_the_run_once(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Answer both copies the same way and write one closure, seal and run version."""
    world, given = await granted_run(person, project)
    assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
    update = late_confirmation(given, 4, observed_at='2026-12-23T01:00:59.000Z')
    body = {'held_task_ids': [], 'held': [], 'termination_updates': [update]}
    signals = await project_signals(isolated_db)

    async def resend() -> dict[str, Any]:
        return await send_control(person, 'tasks.reconcile', body, request_id='resend')

    first, second = await ordered_behind_row_lock(isolated_db, 'qa_round', UUID(world.round_id), resend, resend)

    assert (first['ok'], second['ok']) == (True, True)
    assert first['body'] == second['body']
    assert [item['termination_update_accepted'] for item in first['body']['decisions']] == [True]
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('outcome_unknown', None, None)]
    assert await seal_records(isolated_db) == [([], hashlib.sha256(b'[]').digest())]
    assert await assignment_closers(isolated_db) == [('result', True)]
    assert await job_rows(isolated_db) == [('terminal', None, 5)]
    assert sorted((await project_signals(isolated_db))[len(signals) :]) == ['round.changed', 'run.changed']


@pytest.mark.parametrize('change', ['replacement', 'disconnect'])
async def test_a_late_confirmation_from_another_registration_changes_nothing(
    person: Person, project: UUID, isolated_db: Factory, change: str
) -> None:
    """A replacement or a disconnect leaves another registration's run untouched by its confirmation."""
    _, given = await granted_run(person, project)
    assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
    owner = Owner(person.client, person.sessions, person.owner_id, person.clock)
    owner.headers = person.headers
    update = late_confirmation(given, 4, observed_at='2026-12-23T01:00:59.000Z')
    body = {'held_task_ids': [], 'held': [], 'termination_updates': [update]}

    if change == 'replacement':
        request = await owner.approve('D3', 'replace')
        next_pc = await owner.exchange(request)
    else:
        assert (await owner.revoke(person.device_id, person.generation)).status_code == 204
        stale = await send_control(person, 'tasks.reconcile', body)
        assert stale['error']['code'] == 'stale_epoch'
        next_pc = await owner.connect('D3')
    await owner.hello(next_pc)

    async with isolated_db() as db:
        before = await _snapshot(db, person)
    signals = await project_signals(isolated_db)

    answer = await owner.send(next_pc, 'tasks.reconcile', body)

    assert answer['ok'] is True, answer
    assert answer['body']['decisions'] == []
    async with isolated_db() as db:
        after = await _snapshot(db, person)
    assert after == before
    assert await project_signals(isolated_db) == signals


async def _snapshot(db: Any, person: Person) -> tuple[Any, ...]:
    run = (await db.scalars(select(run_model.Run))).one()
    launch = (await db.scalars(select(dispatch_model.Launch))).one()
    offer = (await db.scalars(select(dispatch_model.Assignment))).one()
    closure = list(await db.scalars(select(run_model.Closure)))
    return (
        (run.status, run.version, run.ended_at is not None),
        (launch.exit_state, launch.exit_confirmed_at),
        (offer.closed_at is not None, offer.closed_by, offer.result_seq),
        [(item.cause, item.actor_id, item.reason) for item in closure],
        len(list(await db.scalars(select(result_model.Seal)))),
    )
