"""Replay the supported parts of the daemon-control cancel example over WSS and HTTP."""

import hashlib
import json

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from sqlalchemy import select, update

from backend.app.execution.domain import job_spec
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import runs as run_model
from tests.support.console_actions import cancel_run, stop_run
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.console_execution import queued_world
from tests.support.daemon_control import WebSocketClient, request_payload
from tests.support.daemon_pairing import example_step, load_example
from tests.support.execution_reports import closure_rows, run_state, seal_records

if TYPE_CHECKING:
    from uuid import UUID

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_STEPS = {step['id']: step for step in load_example('task-cancel.json')['steps']}
_STOP_BEFORE = ['claim', 'start', 'running']
_STOP_AFTER = ['reconcile-cancel', 'stopping']
_UNCONFIRMED_AFTER = ['canceled-unconfirmed', 'confirmed-later', 'fail-after-cancel']
_CANCEL_BEFORE = ['claim-waiting', 'waiting']
_CANCEL_AFTER = ['reconcile-waiting', 'canceled-not-started', 'canceled-not-started-replayed']


async def test_the_task_cancel_example_stops_a_running_run_as_written(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Replay the example's running-stop segment over WSS and HTTP."""
    job, _ = await _prepare_world(person, project, isolated_db, 'claim')
    names = {
        '"T1"': f'"{job.id}"',
        '"A1"': f'"{job.run_id}"',
        '${account_ref}': 'U1',
    }
    async with await _socket(app, person) as runner:
        await runner.replay(_STOP_BEFORE, names)
        response = await stop_run(
            person.client, person.headers, job.run_id, 1, reason='사용자가 중단한다', key='example-stop'
        )
        assert response.status_code == 202, response.text
        await runner.frame(_STEPS['cancel'], names)
        await runner.replay(_STOP_AFTER, names)
        assert await run_state(isolated_db) == ('running', None, None, False)
        await runner.replay(_UNCONFIRMED_AFTER, names)
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('human_stop', person.owner_id, '사용자가 중단한다')]
    assert await seal_records(isolated_db) == [([], hashlib.sha256(b'[]').digest())]
    async with isolated_db() as db:
        stops = list(await db.scalars(select(run_model.Stop)))
        assert len(stops) == 1
        assert (stops[0].run_id, stops[0].reason, stops[0].received_at is not None) == (
            job.run_id,
            '사용자가 중단한다',
            True,
        )
        launch = (await db.scalars(select(dispatch_model.Launch))).one()
        assert launch.exit_state == 'confirmed'
        assert launch.exit_confirmed_at == datetime(2026, 12, 23, 1, 0, 59, tzinfo=UTC)
        offer = (await db.scalars(select(dispatch_model.Assignment))).one()
        assert (offer.closed_by, offer.result_seq) == ('result', 5)


async def test_the_task_cancel_example_cancels_a_waiting_run_as_written(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Replay the example's waiting-cancel segment over WSS and HTTP."""
    job, _ = await _prepare_world(person, project, isolated_db, 'claim-waiting')
    names = {
        '"T3"': f'"{job.id}"',
        '"A3"': f'"{job.run_id}"',
        '${account_ref}': 'U1',
    }
    async with await _socket(app, person) as runner:
        await runner.replay(_CANCEL_BEFORE, names)
        response = await cancel_run(person.client, person.headers, job.run_id, 1, key='example-cancel-waiting')
        assert response.status_code == 200, response.text
        assert response.json()['abortCause'] == 'waiting_cancelled'
        await runner.frame(_STEPS['cancel-waiting'], names)
        await runner.replay(_CANCEL_AFTER, names)
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('waiting_cancelled', person.owner_id, None)]
    async with isolated_db() as db:
        offer = (await db.scalars(select(dispatch_model.Assignment))).one()
        assert offer.closed_at is not None
        assert offer.closed_by == 'result'
        assert offer.result_hash is not None


async def _prepare_world(
    person: Person, project: UUID, isolated_db: Factory, step_id: str
) -> tuple[run_model.Job, dict[str, Any]]:
    await queued_world(person, project)
    spec = _example_spec(step_id)
    async with isolated_db.begin() as db:
        job = (await db.scalars(select(run_model.Job))).one()
        job.spec = spec
        job.spec_fingerprint = job_spec.fingerprint(spec)
        for step in spec['input']['steps']:
            number = step['artifact_ids'][0].removeprefix('s').split('-')[0]
            await db.execute(
                update(run_model.RunStep)
                .where(run_model.RunStep.run_id == job.run_id, run_model.RunStep.step_id == number)
                .values(step_id=step['step_id'])
            )
        return job, spec


class _Runner:
    def __init__(self, socket: WebSocketClient, session_id: str) -> None:
        self.socket = socket
        self.session_id = session_id

    async def replay(self, steps: list[str], names: dict[str, str]) -> None:
        for step_id in steps:
            step = _replace(_STEPS[step_id], names | {'${session_id}': self.session_id})
            answer = await self.socket.request(step['request'])
            assert isinstance(answer, dict), answer
            expected = step['response']
            assert answer['ok'] is expected['ok'], (step_id, answer)
            if expected['ok']:
                assert answer['body'] == expected['body'], step_id
            else:
                assert answer['error'] == expected['error'], step_id

    async def frame(self, step: dict[str, Any], names: dict[str, str]) -> None:
        frame = await self.socket.receive()
        expected = _replace(step['request'], names | {'${session_id}': self.session_id})
        actual = dict(frame)
        assert actual.pop('request_id')
        wanted = dict(expected)
        assert wanted.pop('request_id')
        assert actual == wanted, step['id']
        reply = _replace(step['response'], names | {'${session_id}': self.session_id})
        reply['request_id'] = frame['request_id']
        self.socket.reply(reply)


class _Socket:
    def __init__(self, socket: WebSocketClient, session_id: str) -> None:
        self.socket = socket
        self.session_id = session_id

    async def __aenter__(self) -> _Runner:
        return _Runner(self.socket, self.session_id)

    async def __aexit__(self, *_: object) -> None:
        await self.socket.close()


async def _socket(app: FastAPI, person: Person) -> _Socket:
    socket = await WebSocketClient.connect(app, headers={'Authorization': f'Bearer {person.token}'})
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
    initial = await socket.request(
        request_payload(
            op='tasks.reconcile',
            body={'held_task_ids': [], 'held': []},
            request_id='initial-reconcile',
            device_id=person.device_id,
            device_epoch=person.generation,
            session_id=session_id,
        )
    )
    assert isinstance(initial, dict) and initial['ok'] is True, initial
    return _Socket(socket, session_id)


def _example_spec(step_id: str) -> dict[str, Any]:
    raw = json.dumps(_STEPS[step_id]['response']['body']['assignments'][0]['job_spec'])
    return json.loads(raw.replace('${account_ref}', 'U1'))


def _replace(step: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    written = json.dumps(step)
    for name, actual in names.items():
        written = written.replace(name, actual)
    return json.loads(written)
