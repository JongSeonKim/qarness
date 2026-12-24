"""Replay the daemon-control unknown-outcome example over WSS, with the web cleanup in its middle."""

import json

from typing import TYPE_CHECKING, Any, cast

import pytest

from sqlalchemy import select, update

from backend.app.execution.domain import job_spec
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import results as result_model
from backend.app.execution.model import runs as run_model
from tests.support.console_actions import clean_up_run
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import assignment_rows, job_rows, queued_world
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.daemon_control import WebSocketClient, request_payload
from tests.support.daemon_pairing import example_step, load_example
from tests.support.execution_reports import closure_rows, run_state

if TYPE_CHECKING:
    from uuid import UUID

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_STEPS = {step['id']: step for step in load_example('task-unknown.json')['steps']}
_Replay = ['claim', 'start', 'running', 'hello-restarted', 'outcome-unknown', 'still-held']
_AfterCleanup = ['late-start', 'resolved', 'confirmed-after-cleanup']


async def test_the_task_unknown_example_holds_an_unconfirmed_end_until_it_is_cleaned_up(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Hold the unconfirmed run, then answer as the example does after a person cleans it up."""
    job, _ = await _prepare_world(person, project, isolated_db)
    names = {
        '"T1"': f'"{job.id}"',
        '"A1"': f'"{job.run_id}"',
        '${account_ref}': 'U1',
    }
    async with await _socket(app, person) as runner:
        for step_id in _Replay:
            await runner.replay(step_id, names)
        await _assert_held(isolated_db)
        cleaned = await clean_up_run(person.client, person.headers, job.run_id)
        assert cleaned.status_code == 200, cleaned.text
        for step_id in _AfterCleanup:
            await runner.replay(step_id, names)

    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert [row[0] for row in await closure_rows(isolated_db)] == ['cleanup']
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    async with isolated_db() as db:
        launch = (await db.scalars(select(dispatch_model.Launch))).one()
        assert launch.exit_state == 'confirmed'


async def _assert_held(isolated_db: Factory) -> None:
    assert await run_state(isolated_db) == ('running', None, None, False)
    assert await closure_rows(isolated_db) == []
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]
    assert await job_rows(isolated_db) == [('terminal', None, 5)]
    async with isolated_db() as db:
        launch = (await db.scalars(select(dispatch_model.Launch))).one()
        assert (launch.exit_state, launch.exit_confirmed_at) == ('unconfirmed', None)
        offer = (await db.scalars(select(dispatch_model.Assignment))).one()
        assert (offer.result_seq, offer.closed_at, offer.closed_by) == (4, None, None)
        assert offer.result is not None and offer.result['termination'] == 'unconfirmed'
        observation = (await db.scalars(select(result_model.ModelObservation))).one()
        assert (observation.observed_model, observation.source) == (None, 'unknown')
        assert list(await db.scalars(select(result_model.Artifact))) == []
        assert list(await db.scalars(select(result_model.Seal))) == []


async def _prepare_world(person: Person, project: UUID, isolated_db: Factory) -> tuple[run_model.Job, dict[str, Any]]:
    await queued_world(person, project)
    spec = _example_spec()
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

    def _names(self, names: dict[str, str]) -> dict[str, str]:
        return names | {'${session_id}': self.session_id, '${next_session_id}': self.session_id}

    async def replay(self, step_id: str, names: dict[str, str]) -> None:
        step = _replace(_STEPS[step_id], self._names(names))
        answer = await self.socket.request(step['request'])
        assert isinstance(answer, dict), answer
        expected = step['response']
        assert answer['ok'] is expected['ok'], (step_id, answer)
        if step_id == 'hello-restarted':
            body = cast('dict[str, Any]', answer['body'])
            wanted = expected['body']
            assert {k: v for k, v in body.items() if k not in ('session_id', 'server_time')} == {
                k: v for k, v in wanted.items() if k not in ('session_id', 'server_time')
            }
            assert isinstance(body['session_id'], str) and isinstance(body['server_time'], str)
            self.session_id = body['session_id']
        elif expected['ok']:
            assert answer['body'] == expected['body'], step_id
        else:
            assert answer['error'] == expected['error'], step_id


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


def _example_spec() -> dict[str, Any]:
    raw = json.dumps(_STEPS['claim']['response']['body']['assignments'][0]['job_spec'])
    return json.loads(raw.replace('${account_ref}', 'U1'))


def _replace(step: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    written = json.dumps(step)
    for name, actual in names.items():
        written = written.replace(name, actual)
    return json.loads(written)
