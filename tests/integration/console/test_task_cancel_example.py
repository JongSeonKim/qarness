"""Replay the supported parts of the daemon-control cancel example over WSS and HTTP."""

import hashlib

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from sqlalchemy import select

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
from tests.support.execution_reports import closure_rows, run_state, seal_records
from tests.support.task_examples import example_runner, example_steps, queue_example_run

if TYPE_CHECKING:
    from uuid import UUID

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_STEPS = example_steps('task-cancel.json')
_STOP_BEFORE = ['claim', 'start', 'running']
_STOP_AFTER = ['reconcile-cancel', 'stopping']
_UNCONFIRMED_AFTER = ['canceled-unconfirmed', 'confirmed-later', 'fail-after-cancel']
_CANCEL_BEFORE = ['claim-waiting', 'waiting']
_CANCEL_AFTER = ['reconcile-waiting', 'canceled-not-started', 'canceled-not-started-replayed']


async def test_the_task_cancel_example_stops_a_running_run_as_written(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Replay the example's running-stop segment over WSS and HTTP."""
    job = await queue_example_run(person, project, isolated_db, _STEPS['claim'])
    names = {
        '"T1"': f'"{job.id}"',
        '"A1"': f'"{job.run_id}"',
        '${account_ref}': 'U1',
    }
    async with example_runner(app, person, _STEPS, names) as runner:
        await runner.replay(_STOP_BEFORE)
        response = await stop_run(
            person.client, person.headers, job.run_id, 1, reason='사용자가 중단한다', key='example-stop'
        )
        assert response.status_code == 202, response.text
        await runner.answer_frame('cancel')
        await runner.replay(_STOP_AFTER)
        assert await run_state(isolated_db) == ('running', None, None, False)
        await runner.replay(_UNCONFIRMED_AFTER)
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
    job = await queue_example_run(person, project, isolated_db, _STEPS['claim-waiting'])
    names = {
        '"T3"': f'"{job.id}"',
        '"A3"': f'"{job.run_id}"',
        '${account_ref}': 'U1',
    }
    async with example_runner(app, person, _STEPS, names) as runner:
        await runner.replay(_CANCEL_BEFORE)
        response = await cancel_run(person.client, person.headers, job.run_id, 1, key='example-cancel-waiting')
        assert response.status_code == 200, response.text
        assert response.json()['abortCause'] == 'waiting_cancelled'
        await runner.answer_frame('cancel-waiting')
        await runner.replay(_CANCEL_AFTER)
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('waiting_cancelled', person.owner_id, None)]
    async with isolated_db() as db:
        offer = (await db.scalars(select(dispatch_model.Assignment))).one()
        assert offer.closed_at is not None
        assert offer.closed_by == 'result'
        assert offer.result_hash is not None
