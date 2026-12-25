"""Replay steps of a daemon-control task example over the PC's WebSocket."""

import json

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import select, update

from backend.app.execution.domain import job_spec
from backend.app.execution.model import runs as run_model
from tests.support.console_execution import queued_world
from tests.support.contract_tables import DAEMON_CONTROL
from tests.support.daemon_control import WebSocketClient, request_payload
from tests.support.daemon_pairing import load_example
from tests.support.pc_socket import connect_pc_socket

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from uuid import UUID

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

# What the server chooses anew each time a PC says hello.
_NEW_EACH_HELLO = ('session_id', 'server_time')


def example_steps(name: str) -> dict[str, Any]:
    """The steps of one example file by their ID."""
    return {step['id']: step for step in load_example(name)['steps']}


async def queue_example_run(
    person: Person,
    project: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    claim_step: dict[str, Any],
) -> run_model.Job:
    """Queue one run whose job is the one the example's claim step offers."""
    await queued_world(person, project)
    return await adopt_example_spec(isolated_db, claim_step)


async def adopt_example_spec(
    isolated_db: async_sessionmaker[AsyncSession], claim_step: dict[str, Any]
) -> run_model.Job:
    """Give the one queued run the job the example's claim step offers."""
    written = json.dumps(claim_step['response']['body']['assignments'][0]['job_spec'])
    spec = json.loads(written.replace('${account_ref}', 'U1'))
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
        return job


class ExampleRunner:
    """The PC side of an example, which sends its requests and checks each written answer."""

    def __init__(self, socket: WebSocketClient, session_id: str, steps: dict[str, Any], names: dict[str, str]) -> None:
        self.socket = socket
        self.session_id = session_id
        self.steps = steps
        self.names = names

    def _filled(self, part: dict[str, Any]) -> dict[str, Any]:
        written = json.dumps(part)
        sessions = {'${session_id}': self.session_id, '${next_session_id}': self.session_id}
        for name, actual in (self.names | sessions).items():
            written = written.replace(name, actual)
        return json.loads(written)

    async def replay(self, step_ids: list[str]) -> None:
        """Send each step's request and compare the answer with the written one."""
        for step_id in step_ids:
            step = self._filled(self.steps[step_id])
            answer = await self.socket.request(step['request'])
            assert isinstance(answer, dict), answer
            expected = step['response']
            assert answer['ok'] is expected['ok'], (step_id, answer)
            if not expected['ok']:
                assert answer['error'] == expected['error'], step_id
            elif step['request']['op'] == 'session.hello':
                body = cast('dict[str, Any]', answer['body'])
                # An example of an earlier story lists what the server offered then.
                offered = DAEMON_CONTROL['x-server-capabilities']['by_story']['2.6']
                assert {k: v for k, v in body.items() if k not in _NEW_EACH_HELLO} == {
                    k: v for k, v in (expected['body'] | {'capabilities': offered}).items() if k not in _NEW_EACH_HELLO
                }
                assert all(isinstance(body[key], str) for key in _NEW_EACH_HELLO)
                self.session_id = body['session_id']
            else:
                assert answer['body'] == expected['body'], step_id

    async def answer_frame(self, step_id: str) -> None:
        """Receive the server's request written in the step and send the written response."""
        frame = await self.socket.receive()
        step = self.steps[step_id]
        wanted = self._filled(step['request'])
        actual = dict(frame)
        assert actual.pop('request_id')
        assert wanted.pop('request_id')
        assert actual == wanted, step_id
        self.socket.reply(self._filled(step['response']) | {'request_id': frame['request_id']})


@asynccontextmanager
async def example_runner(
    app: FastAPI, person: Person, steps: dict[str, Any], names: dict[str, str], *, hello: str | None = None
) -> AsyncGenerator[ExampleRunner]:
    """Connect the person's PC, reconcile once with nothing held, and close the socket afterwards.

    ``hello`` names the step of the example that opens the session, when the example has one of its own.
    """
    if hello is None:
        opened = await connect_pc_socket(app, person)
    else:
        opened = await WebSocketClient.connect(app, headers={'Authorization': f'Bearer {person.token}'})
        assert isinstance(opened, WebSocketClient), opened
    async with opened as socket:
        if hello is not None:
            runner = ExampleRunner(socket, '', steps, names)
            await runner.replay([hello])
            person.session_id = runner.session_id
        initial = await socket.request(
            request_payload(
                op='tasks.reconcile',
                body={'held_task_ids': [], 'held': []},
                request_id='initial-reconcile',
                device_id=person.device_id,
                device_epoch=person.generation,
                session_id=person.session_id,
            )
        )
        assert isinstance(initial, dict) and initial['ok'] is True, initial
        assert person.session_id is not None
        yield ExampleRunner(socket, person.session_id, steps, names)
