"""Replay the daemon-control unknown-outcome example over WSS, with the web cleanup in its middle."""

from typing import TYPE_CHECKING

import pytest

from sqlalchemy import select

from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import results as result_model
from tests.support.console_actions import clean_up_run
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import assignment_rows, job_rows
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.execution_reports import closure_rows, run_state
from tests.support.task_examples import example_runner, example_steps, queue_example_run

if TYPE_CHECKING:
    from uuid import UUID

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_STEPS = example_steps('task-unknown.json')
_BEFORE_CLEANUP = ['claim', 'start', 'running', 'hello-restarted', 'outcome-unknown', 'still-held']
_AFTER_CLEANUP = ['late-start', 'resolved', 'confirmed-after-cleanup']


async def test_the_task_unknown_example_holds_an_unconfirmed_end_until_it_is_cleaned_up(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Hold the unconfirmed run, then answer as the example does after a person cleans it up."""
    job = await queue_example_run(person, project, isolated_db, _STEPS['claim'])
    names = {
        '"T1"': f'"{job.id}"',
        '"A1"': f'"{job.run_id}"',
        '${account_ref}': 'U1',
    }
    async with example_runner(app, person, _STEPS, names) as runner:
        await runner.replay(_BEFORE_CLEANUP)
        await _assert_held(isolated_db)
        cleaned = await clean_up_run(person.client, person.headers, job.run_id)
        assert cleaned.status_code == 200, cleaned.text
        await runner.replay(_AFTER_CLEANUP)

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
