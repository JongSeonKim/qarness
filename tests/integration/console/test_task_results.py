"""Take the progress and the end of work that ran, and record its verdict, against real PostgreSQL."""

import asyncio
import hashlib
import json

from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID, uuid4

import pytest

from loguru import logger
from sqlalchemy import event, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from backend.app.console.service import task_launches
from backend.app.execution.domain import artifacts as artifact_rules
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import results as result_model
from backend.app.execution.model import runs as run_model
from backend.app.review.model.attempts import ReviewAttempt
from backend.app.system.model.instance import Audit
from tests.support.console_accounts import API
from tests.support.console_actions import stop_run
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import (
    assignment_rows,
    claim_work,
    disable_account,
    disconnect_pc,
    job_rows,
    queued_world,
    remove_from_project,
    replace_pc,
    run_signals,
    send_control,
)
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.contract_tables import DISPATCH
from tests.support.evidence_uploads import file_data, result_with, upload_file
from tests.support.execution_reports import (
    closure_rows,
    confirmation_body,
    ended_report,
    finalize_change,
    finalize_rounds,
    given_offer,
    granted_run,
    held_report,
    late_confirmation,
    output_body,
    progress_report,
    project_signals,
    ran_report,
    review_attempts,
    run_rows,
    run_state,
    seal_records,
    start_task,
    step_body,
    task_key,
    unconfirmed_report,
    while_round_held,
)
from tests.support.project_locks import ordered_behind_row_lock

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_STARTED = '2026-12-23T01:00:30.000Z'
_SECRET = 'hunter2'
_SECRET_PIECES = ('qwer', '1234')
_EMPTY_SEAL_HASH = hashlib.sha256(b'[]').digest()


def _secret() -> str:
    """Build a synthetic secret from pieces, so no key-shaped literal sits in this file."""
    return ''.join(_SECRET_PIECES)


async def _steps(isolated_db: Factory) -> list[dict[str, object] | None]:
    async with isolated_db() as db:
        rows = await db.scalars(select(run_model.RunStep).order_by(run_model.RunStep.step_id))
        return [row.result for row in rows]


async def _observations(isolated_db: Factory) -> list[tuple[str | None, int | None, str | None, str]]:
    async with isolated_db() as db:
        rows = await db.scalars(select(result_model.ModelObservation))
        return [(row.cli_version, row.applied_revision, row.observed_model, row.source) for row in rows]


async def _launch(isolated_db: Factory) -> dispatch_model.Launch:
    async with isolated_db() as db:
        return (await db.scalars(select(dispatch_model.Launch))).one()


async def _offer(isolated_db: Factory) -> dispatch_model.Assignment:
    async with isolated_db() as db:
        return (await db.scalars(select(dispatch_model.Assignment))).one()


async def test_a_verdict_is_recorded_once_with_its_steps_model_seal_and_first_review(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Record what the PC judged, free the slot, hold the automatic review and answer a resend the same way."""
    _, given = await granted_run(person, project)
    signals = await project_signals(isolated_db)
    output = output_body(
        step_body('2', 'failed', evidence_kinds=['presence', 'state']),
        step_body('1'),
        verdict='FAIL',
        evidence_issues=['no response body'],
    )
    report = ran_report(given, output=output)

    first = await send_control(person, 'tasks.result', report, request_id='report')

    assert first['body'] == task_key(given) | {'seq': 4}
    assert await run_state(isolated_db) == ('recorded', 'FAIL', 'all as expected', True)
    assert await _steps(isolated_db) == [
        {'outcome': 'passed', 'observation': 'seen 1', 'evidenceKinds': []},
        {'outcome': 'failed', 'observation': 'seen 2', 'evidenceKinds': ['state', 'presence']},
    ]
    # The CLI version is what the PC had reported when the start was allowed.
    assert await _observations(isolated_db) == [('mock', 1, 'mock-exec', 'provider_event')]
    assert (await _launch(isolated_db)).started_at is not None
    [(items, seal_hash)] = await seal_records(isolated_db)
    assert items == []
    assert await review_attempts(isolated_db) == [('ended', 'review_held', True, seal_hash)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert await job_rows(isolated_db) == [('terminal', None, 4)]
    assert await closure_rows(isolated_db) == []
    assert sorted((await project_signals(isolated_db))[len(signals) :]) == ['round.changed', 'run.changed']
    assert (await person.view())['activeJobs'] == 0
    assert (await _offer(isolated_db)).result == report

    signals = await project_signals(isolated_db)
    assert await send_control(person, 'tasks.result', report, request_id='report') == first
    assert (await send_control(person, 'tasks.result', report))['body'] == first['body']
    other = await send_control(person, 'tasks.result', report | {'output': output_body()})

    assert other['error']['code'] == 'result_conflict'
    assert await run_state(isolated_db) == ('recorded', 'FAIL', 'all as expected', True)
    assert len(await review_attempts(isolated_db)) == 1
    assert await project_signals(isolated_db) == signals
    [decision] = (await person.reconcile(held_report(given)))['decisions']
    assert decision['accepted_result_seq'] == 4
    # Work that was reported on is not granted again.
    assert (await start_task(person, given, request_id='start'))['error']['code'] == 'stale_dispatch'


async def test_agent_text_is_masked_before_storing_and_a_resend_gets_the_same_answer(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Mask the agent's summary, observation and evidence issues everywhere while keeping the raw digest."""
    world, given = await granted_run(person, project)
    secret = _secret()
    output = output_body(
        step_body('1', observed=f'password={secret}'),
        step_body('2', observed='seen 2'),
        summary=f'비밀번호: {secret}',
        evidence_issues=[f'token={secret}'],
    )
    report = ran_report(given, output=output)
    logged: list[str] = []
    sink = logger.add(logged.append, level='DEBUG')
    try:
        first = await send_control(person, 'tasks.result', report, request_id='report')
        again = await send_control(person, 'tasks.result', report, request_id='report')
        plain = await send_control(person, 'tasks.result', report)
    finally:
        logger.remove(sink)

    assert first['ok'] is True, first
    assert again == first
    assert plain['body'] == first['body']
    async with isolated_db() as db:
        offer = (await db.scalars(select(dispatch_model.Assignment))).one()
        run = (await db.scalars(select(run_model.Run))).one()
        steps = list(await db.scalars(select(run_model.RunStep).order_by(run_model.RunStep.step_id)))
        audited = [
            json.dumps(row.details, ensure_ascii=False) + str(row.reason_code)
            for row in await db.scalars(select(Audit))
        ]
    stored = [
        json.dumps(offer.result, ensure_ascii=False),
        json.dumps([run.verdict, run.reason], ensure_ascii=False),
        json.dumps([row.result for row in steps], ensure_ascii=False),
    ]
    assert secret not in ''.join(stored) + ''.join(audited) + ''.join(logged)
    offer_result = cast('dict[str, Any]', offer.result)
    assert offer_result['output']['summary'] == '비밀번호: [가림]'
    assert offer_result['output']['evidence_issues'] == ['token=[가림]']
    assert run.reason == '비밀번호: [가림]'
    results = [cast('dict[str, Any]', row.result) for row in steps]
    assert [result['observation'] for result in results] == ['password=[가림]', 'seen 2']

    for params in (
        {'screen': 'S6', 'roundId': world.round_id},
        {'screen': 'S7', 'roundId': world.round_id, 'runId': given['attempt_id']},
    ):
        shown = await person.client.get(
            f'{API}/projects/{project}/execution-view', headers=person.headers, params=params
        )
        assert shown.status_code == 200, shown.text
        assert secret not in shown.text
        if params['screen'] == 'S7':
            detail = shown.json()['detail']
            assert detail['verdictReason'] == '비밀번호: [가림]'
            assert [step.get('observation') for step in detail['steps']] == ['password=[가림]', 'seen 2']


async def test_a_secret_observed_model_is_masked_in_storage_and_the_run_view(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Judge the model on its raw value, and store and show only the masked one."""
    world, given = await granted_run(person, project)
    secret = _secret()
    observed = f'password={secret}'

    await send_control(person, 'tasks.result', ran_report(given, observed_model=observed))

    assert await _observations(isolated_db) == [('mock', 1, 'password=[가림]', 'provider_event')]
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('model_mismatch', None, None)]
    shown = await person.client.get(
        f'{API}/projects/{project}/execution-view',
        headers=person.headers,
        params={'screen': 'S7', 'roundId': world.round_id, 'runId': given['attempt_id']},
    )
    assert shown.status_code == 200, shown.text
    assert secret not in shown.text
    assert shown.json()['detail']['observations'][0]['observedModel'] == 'password=[가림]'


async def test_a_deeply_nested_result_is_accepted_and_stored_without_recursion_failures(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Accept and store an output nested past the recursion limit, and end it as an invalid output."""
    _, given = await granted_run(person, project)
    secret = _secret()
    nested: object = f'password={secret}'
    for _ in range(600):
        nested = {'level': nested}

    answer = await send_control(person, 'tasks.result', ran_report(given, output=cast('dict[str, Any]', nested)))

    assert answer['ok'] is True, answer
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('output_invalid', None, None)]
    assert await _steps(isolated_db) == [None, None]
    stored = json.dumps((await _offer(isolated_db)).result, ensure_ascii=False)
    assert 'password=[가림]' in stored
    assert secret not in stored


_INVALID_OUTPUTS: dict[str, dict[str, Any]] = {
    'empty': {},
    'missing-step': output_body(step_body('1')),
    'repeated-step': output_body(step_body('1'), step_body('1'), step_body('2')),
    'repeated-instead': output_body(step_body('1'), step_body('1')),
    'unknown-step': output_body(step_body('1'), step_body('3')),
    'unknown-kind': output_body(step_body('1', evidence_kinds=['video']), step_body('2')),
    'repeated-kind': output_body(step_body('1', evidence_kinds=['state', 'state']), step_body('2')),
    'kind-on-blocked': output_body(step_body('1', 'blocked', evidence_kinds=['state']), step_body('2')),
    'kind-on-not-run': output_body(step_body('1', 'not_run', evidence_kinds=['state']), step_body('2')),
    'not-run-without-reason': output_body(step_body('1', 'not_run', observed=' '), step_body('2')),
    'place-of-another-step': output_body(step_body('1', artifact_ids=['s2-1']), step_body('2')),
    'repeated-file': output_body(step_body('1', artifact_ids=['s1-1', 's1-1']), step_body('2')),
    'unknown-status': output_body(step_body('1', 'skipped'), step_body('2')),
    'unknown-verdict': output_body(verdict='OK'),
    'blank-summary': output_body(summary=' '),
    'unknown-field': output_body(note=_SECRET),
    'unknown-format': output_body(format='qarness.exec-result/2'),
    'null-issues': output_body(evidence_issues=None),
}


@pytest.mark.parametrize('output', _INVALID_OUTPUTS.values(), ids=list(_INVALID_OUTPUTS))
async def test_a_result_that_is_not_in_the_agreed_form_ends_the_run_without_a_verdict(
    person: Person, project: UUID, isolated_db: Factory, output: dict[str, Any]
) -> None:
    """Take the end all the same, and record neither steps nor a verdict."""
    _, given = await granted_run(person, project)

    answer = await send_control(person, 'tasks.result', ran_report(given, output=output))

    assert answer['ok'] is True, answer
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('output_invalid', None, None)]
    assert await _steps(isolated_db) == [None, None]
    assert await review_attempts(isolated_db) == []
    assert await seal_records(isolated_db) == [([], _EMPTY_SEAL_HASH)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]


@pytest.mark.parametrize(
    ('state', 'reason', 'cause'),
    [
        ('failed', 'login_required', 'login_required'),
        ('failed', 'output_invalid', 'output_invalid'),
        ('failed', f'crashed with {_SECRET}', 'worker_error'),
        # A cause that says nothing started does not fit work that ran.
        ('failed', 'grant_lost', 'worker_error'),
        ('failed', None, 'worker_error'),
        ('canceled', None, 'worker_error'),
        ('timed_out', None, 'timeout'),
    ],
)
async def test_work_that_ended_in_an_error_has_a_cause_and_no_verdict(
    person: Person, project: UUID, isolated_db: Factory, state: str, reason: str | None, cause: str
) -> None:
    """Keep the PC's own words with the offer only."""
    world, given = await granted_run(person, project)
    logged: list[str] = []
    sink = logger.add(logged.append, level='DEBUG')
    try:
        report = ran_report(given, state=state, reason=reason, output={'error': f'token={_SECRET}'})
        answer = await send_control(person, 'tasks.result', report)
    finally:
        logger.remove(sink)

    assert answer['ok'] is True, answer
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [(cause, None, None)]
    assert await review_attempts(isolated_db) == []
    assert await seal_records(isolated_db) == [([], _EMPTY_SEAL_HASH)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert (await _offer(isolated_db)).result == report
    shown = await person.client.get(
        f'{API}/projects/{project}/execution-view',
        headers=person.headers,
        params={'screen': 'S6', 'roundId': world.round_id},
    )
    async with isolated_db() as db:
        audited = [json.dumps(row.details) + str(row.reason_code) for row in await db.scalars(select(Audit))]
    assert _SECRET not in shown.text + ''.join(audited) + ''.join(logged)


@pytest.mark.parametrize('with_file', [False, True], ids=['without-file', 'with-file'])
@pytest.mark.parametrize(
    ('observed', 'source', 'cause', 'recorded'),
    [
        ('another-model', 'provider_event', 'model_mismatch', ('another-model', 'provider_event')),
        ('   ', 'provider_event', None, (None, 'unknown')),
        (None, 'unconfirmed', None, (None, 'unknown')),
    ],
    ids=['mismatch', 'blank', 'unconfirmed'],
)
async def test_the_model_is_only_what_the_cli_reported(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    observed: str | None,
    source: str,
    cause: str | None,
    recorded: tuple[str | None, str],
    *,
    with_file: bool,
) -> None:
    """Judge the reported model the same way with and without evidence files."""
    _, given = await granted_run(person, project)
    artifact_id = 's1-1'
    report = result_with(
        given,
        [artifact_id] if with_file else [],
        observed_model=observed,
        model_source=source,
        applied_config_version=f'{uuid4()}:1',
    )

    answer = await send_control(person, 'tasks.result', report)
    assert answer['ok'] is True
    expected_items = []
    if with_file:
        assert await run_state(isolated_db) == ('running', None, None, False)
        assert await seal_records(isolated_db) == [] and await review_attempts(isolated_db) == []
        data = file_data(given, artifact_id)
        finished = await upload_file(person, given, artifact_id, data)
        assert finished['ok'] is True and finished['body']['state'] == 'complete'
        expected_items = [
            {
                'artifact_id': artifact_id,
                'step_id': '1',
                'state': 'registered',
                'bytes': len(data),
                'sha256': hashlib.sha256(data).hexdigest(),
            }
        ]

    assert await _observations(isolated_db) == [('mock', None, *recorded)]
    expected_state = ('aborted', None, None, True) if cause else ('recorded', 'PASS', 'all as expected', True)
    assert await run_state(isolated_db) == expected_state
    assert await closure_rows(isolated_db) == ([(cause, None, None)] if cause else [])
    assert len(await review_attempts(isolated_db)) == (0 if cause else 1)
    [(items, seal_hash)] = await seal_records(isolated_db)
    assert items == expected_items
    assert artifact_rules.seal_manifest(items)[1] == seal_hash
    assert (await _offer(isolated_db)).result == report
    if observed == '   ':
        replay = await send_control(person, 'tasks.result', report)
        assert replay['ok'] is True and replay['body'] == answer['body']
        other = await send_control(person, 'tasks.result', report | {'observed_model': ' '})
        assert other['error']['code'] == 'result_conflict'


async def test_a_result_for_a_role_the_offer_does_not_have_is_refused(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Refuse the form, and with it the evidence access only a review may report."""
    _, given = await granted_run(person, project)
    access = [{'artifact_id': 's1-1', 'access': 'read'}]

    for extra in ({}, {'evidence_access': access}):
        answer = await send_control(person, 'tasks.result', ran_report(given, role='review', **extra))
        assert answer['error']['code'] == 'invalid_request', answer

    assert await run_state(isolated_db) == ('running', None, None, False)
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]
    assert (await _offer(isolated_db)).result is None


@pytest.mark.parametrize('state', ['succeeded', 'failed'])
@pytest.mark.parametrize('producer', ['codex', 'agy'])
async def test_output_another_cli_made_is_not_judged(
    person: Person, project: UUID, isolated_db: Factory, producer: str, state: str
) -> None:
    """Take the end, and use neither its output nor the model it names."""
    _, given = await granted_run(person, project)
    output = output_body(step_body('1', artifact_ids=['s1-1']), step_body('2'))

    answer = await send_control(
        person, 'tasks.result', ran_report(given, producer=producer, state=state, output=output)
    )

    assert answer['ok'] is True, answer
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('output_invalid', None, None)]
    assert await _observations(isolated_db) == [('mock', 1, None, 'unknown')]
    assert await _steps(isolated_db) == [None, None]
    assert await review_attempts(isolated_db) == []
    assert await seal_records(isolated_db) == [([], _EMPTY_SEAL_HASH)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]


async def test_a_success_the_daemon_reports_for_its_cli_is_judged(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """The contract lets the daemon be the producer of any report."""
    _, given = await granted_run(person, project)

    await send_control(person, 'tasks.result', ran_report(given, producer='daemon'))

    assert (await run_state(isolated_db))[:2] == ('recorded', 'PASS')


async def test_a_request_whose_transaction_failed_is_not_remembered(
    person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remember a request ID only with what was committed for it."""
    _, given = await granted_run(person, project)
    take = task_launches.take_end

    async def fail(*args: Any, **kwargs: Any) -> Any:
        await take(*args, **kwargs)
        raise RuntimeError('the commit never happened')

    monkeypatch.setattr(task_launches, 'take_end', fail)
    with pytest.raises(RuntimeError):
        await send_control(person, 'tasks.result', ran_report(given), request_id='report')
    monkeypatch.setattr(task_launches, 'take_end', take)

    other = ran_report(given, output=output_body(verdict='FAIL'))
    assert (await send_control(person, 'tasks.result', other, request_id='report'))['ok'] is True
    assert (await send_control(person, 'tasks.result', ran_report(given), request_id='report'))['error'][
        'code'
    ] == 'conflict'


@pytest.mark.parametrize('state', ['starting', 'running', 'stopping'])
async def test_only_a_report_received_after_the_grant_ends_its_replay(
    person: Person, project: UUID, isolated_db: Factory, state: str
) -> None:
    """A report from before the grant is kept, and says nothing about whether the grant arrived."""
    _, given = await given_offer(person, project)
    early = progress_report(given, 2, state=state)
    assert (await send_control(person, 'tasks.progress', early))['ok'] is True
    assert (await _offer(isolated_db)).last_seq == 2

    for _ in range(2):
        assert (await start_task(person, given, request_id='start'))['body'] == {'granted': True}
    # The same report sent again tells nothing new.
    assert (await send_control(person, 'tasks.progress', early))['ok'] is True
    assert (await start_task(person, given, request_id='start'))['body'] == {'granted': True}

    await send_control(person, 'tasks.progress', progress_report(given, 3, state=state))

    assert (await start_task(person, given, request_id='start'))['body'] == {
        'granted': False,
        'reason': 'already_granted',
    }


async def test_a_result_with_files_waits_for_them_with_its_steps_recorded(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """Free the slot, keep the offer open and give no verdict until the files are in."""
    _, given = await granted_run(person, project)
    signals = await project_signals(isolated_db)
    output = output_body(
        step_body('1', artifact_ids=['s1-1', 's1-t']), step_body('2', 'not_run', observed='after a block')
    )
    report = ran_report(given, output=output)

    assert (await send_control(person, 'tasks.result', report))['ok'] is True

    assert await run_state(isolated_db) == ('running', None, None, False)
    assert (await _steps(isolated_db))[1] == {'outcome': 'not_run', 'reason': 'after a block', 'evidenceKinds': []}
    async with isolated_db() as db:
        files = await db.scalars(select(result_model.Artifact).order_by(result_model.Artifact.artifact_id))
        assert [(file.artifact_id, file.step_id, file.state) for file in files] == [
            ('s1-1', '1', 'declared'),
            ('s1-t', '1', 'declared'),
        ]
    assert (await seal_records(isolated_db), await review_attempts(isolated_db)) == ([], [])
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, False)]
    assert (await project_signals(isolated_db))[len(signals) :] == ['run.changed']
    assert (await send_control(person, 'tasks.result', report))['ok'] is True
    assert (await send_control(person, 'tasks.progress', progress_report(given, 5)))['ok'] is True
    assert (await start_task(person, given, request_id='start'))['body'] == {
        'granted': False,
        'reason': 'already_granted',
    }

    # A replacement ends what the old PC can no longer send.
    await (await replace_pc(person, project, administrator))()

    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('device_replaced', None, None)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]


async def test_a_result_with_files_and_another_model_is_not_judged_early(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Wait for the files, and keep the model that will deny the run its verdict."""
    _, given = await granted_run(person, project)
    output = output_body(step_body('1', artifact_ids=['s1-1']), step_body('2'))

    await send_control(person, 'tasks.result', ran_report(given, output=output, observed_model='another-model'))

    assert await run_state(isolated_db) == ('running', None, None, False)
    assert await _observations(isolated_db) == [('mock', 1, 'another-model', 'provider_event')]
    assert (await review_attempts(isolated_db), await seal_records(isolated_db)) == ([], [])


@pytest.mark.parametrize(
    'changes',
    [
        {'state': 'start_unknown', 'termination': 'unconfirmed', 'reason': 'lost'},
        {'state': 'outcome_unknown', 'termination': 'unconfirmed', 'reason': 'lost'},
        {'state': 'failed', 'termination': 'unconfirmed', 'reason': 'lost'},
    ],
    ids=['start-unknown', 'outcome-unknown', 'failed-unconfirmed'],
)
async def test_an_end_the_pc_cannot_confirm_is_stored_and_keeps_the_slot(
    person: Person, project: UUID, isolated_db: Factory, changes: dict[str, Any]
) -> None:
    """Store the end without its output or model, keeping the run, offer and slot until confirmed later."""
    _world, given = await granted_run(person, project)
    signals = await project_signals(isolated_db)
    report = ran_report(given, output={}, **changes)

    answer = await send_control(person, 'tasks.result', report)

    assert answer['ok'] is True, answer
    assert answer['body'] == task_key(given) | {'seq': 4}
    assert await run_state(isolated_db) == ('running', None, None, False)
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]
    offer = await _offer(isolated_db)
    assert (offer.result_seq, offer.result_at is not None, offer.closed_at) == (4, True, None)
    assert offer.result is not None and offer.result['termination'] == 'unconfirmed'
    launch = await _launch(isolated_db)
    assert (launch.exit_state, launch.exit_confirmed_at) == ('unconfirmed', None)
    assert await _steps(isolated_db) == [None, None]
    async with isolated_db() as db:
        assert list(await db.scalars(select(result_model.Artifact))) == []
    assert (await seal_records(isolated_db), await review_attempts(isolated_db)) == ([], [])
    assert await closure_rows(isolated_db) == []
    assert await _observations(isolated_db) == [('mock', 1, None, 'unknown')]
    assert await job_rows(isolated_db) == [('terminal', None, 4)]
    assert sorted((await project_signals(isolated_db))[len(signals) :]) == ['run.changed']
    assert (await run_signals(isolated_db))[-1][1] == 4

    replay = await send_control(person, 'tasks.result', report)
    assert (replay['ok'], replay['body']) == (answer['ok'], answer['body'])
    other = await send_control(person, 'tasks.result', report | {'observed_at': '2026-12-23T01:00:51.000Z'})
    assert other['error']['code'] == 'result_conflict'
    assert await run_state(isolated_db) == ('running', None, None, False)


_CONFIRMED_AT = '2026-12-23T01:00:59.000Z'


async def test_a_late_confirmation_ends_an_unconfirmed_run_without_a_verdict(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """End the run with an empty seal, the cause from its report, and one answer for a resend."""
    _world, given = await granted_run(person, project)
    report = unconfirmed_report(given)
    assert (await send_control(person, 'tasks.result', report))['ok'] is True
    signals = await project_signals(isolated_db)
    update = late_confirmation(given, 4, observed_at=_CONFIRMED_AT)
    body = confirmation_body(update)

    answer = await send_control(person, 'tasks.reconcile', body)

    assert answer['ok'] is True, answer
    assert answer['body']['decisions'] == [
        {
            **task_key(given),
            'start_request_id': 'start',
            'start_decision': 'granted',
            'cancel_requested': False,
            'accepted_result_seq': 4,
            'termination_update_accepted': True,
        }
    ]
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('outcome_unknown', None, None)]
    assert await seal_records(isolated_db) == [([], _EMPTY_SEAL_HASH)]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert (await _offer(isolated_db)).closed_by == 'result'
    assert await job_rows(isolated_db) == [('terminal', None, 5)]
    assert await review_attempts(isolated_db) == []
    launch = await _launch(isolated_db)
    assert launch.exit_state == 'confirmed'
    assert launch.exit_confirmed_at == datetime.fromisoformat(_CONFIRMED_AT).astimezone(UTC)
    assert sorted((await project_signals(isolated_db))[len(signals) :]) == ['round.changed', 'run.changed']

    signals = await project_signals(isolated_db)
    replay = await send_control(person, 'tasks.reconcile', body)

    assert (replay['ok'], replay['body']) == (answer['ok'], answer['body'])
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert (await seal_records(isolated_db), await closure_rows(isolated_db)) == (
        [([], _EMPTY_SEAL_HASH)],
        [('outcome_unknown', None, None)],
    )
    assert await job_rows(isolated_db) == [('terminal', None, 5)]
    assert await project_signals(isolated_db) == signals
    assert (await _launch(isolated_db)).exit_confirmed_at == launch.exit_confirmed_at


async def test_a_late_confirmation_must_match_the_stored_result_and_a_current_offer(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Ignore a missing result, another sequence or an unknown offer without accepting the update."""
    _world, given = await granted_run(person, project)
    update = late_confirmation(given, 4, observed_at=_CONFIRMED_AT)

    without = await send_control(person, 'tasks.reconcile', confirmation_body(update))

    assert without['ok'] is True, without
    [decision] = without['body']['decisions']
    assert decision['accepted_result_seq'] is None
    assert 'termination_update_accepted' not in decision
    assert await run_state(isolated_db) == ('running', None, None, False)
    assert (await _launch(isolated_db)).exit_state is None

    assert (await send_control(person, 'tasks.result', unconfirmed_report(given, seq=4)))['ok'] is True
    signals = await project_signals(isolated_db)
    wrong = await send_control(
        person,
        'tasks.reconcile',
        confirmation_body(late_confirmation(given, 5, observed_at=_CONFIRMED_AT)),
    )

    assert wrong['ok'] is True
    [decision] = wrong['body']['decisions']
    assert decision['accepted_result_seq'] == 4
    assert 'termination_update_accepted' not in decision
    assert await run_state(isolated_db) == ('running', None, None, False)
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]
    launch = await _launch(isolated_db)
    assert (launch.exit_state, launch.exit_confirmed_at) == ('unconfirmed', None)
    assert await project_signals(isolated_db) == signals

    unknown = await send_control(
        person,
        'tasks.reconcile',
        confirmation_body(update | {'task_id': str(uuid4())}),
    )
    assert unknown['ok'] is True
    assert unknown['body']['decisions'] == []
    assert await run_state(isolated_db) == ('running', None, None, False)


async def test_a_late_confirmation_for_an_offer_without_a_launch_is_ignored(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Answer an unstarted offer's confirmation without treating it as an exit."""
    _, given = await given_offer(person, project)
    answer = await send_control(
        person,
        'tasks.reconcile',
        confirmation_body(late_confirmation(given, 1, observed_at=_CONFIRMED_AT)),
    )

    assert answer['ok'] is True
    [decision] = answer['body']['decisions']
    assert decision['accepted_result_seq'] is None
    assert 'termination_update_accepted' not in decision
    assert await run_state(isolated_db) == ('waiting', None, None, False)
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]
    async with isolated_db() as db:
        assert list(await db.scalars(select(dispatch_model.Launch))) == []


async def test_a_late_confirmation_for_a_server_closed_offer_only_records_the_exit(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Record the exit time of a server-closed offer without changing its run, slot or offer."""
    _, given = await granted_run(person, project)
    assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
    async with isolated_db.begin() as db:
        await db.execute(update(dispatch_model.Assignment).values(closed_at=person.clock[0], closed_by='server'))
    signals = await project_signals(isolated_db)

    answer = await send_control(
        person,
        'tasks.reconcile',
        confirmation_body(late_confirmation(given, 4, observed_at=_CONFIRMED_AT)),
    )

    assert answer['ok'] is True, answer
    assert answer['body']['decisions'] == [
        {
            **task_key(given),
            'start_request_id': 'start',
            'start_decision': 'granted',
            'cancel_requested': False,
            'accepted_result_seq': 4,
            'resolved': True,
            'termination_update_accepted': True,
        }
    ]
    launch = await _launch(isolated_db)
    assert launch.exit_state == 'confirmed'
    assert launch.exit_confirmed_at == datetime.fromisoformat(_CONFIRMED_AT).astimezone(UTC)
    assert await run_state(isolated_db) == ('running', None, None, False)
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, True)]
    assert (await closure_rows(isolated_db), await seal_records(isolated_db)) == ([], [])
    # The run no longer reads as an exit nobody confirmed.
    assert await project_signals(isolated_db) == [*signals, 'run.changed']


async def test_a_late_confirmation_after_a_stop_ends_as_human_stop(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Use the stored stop's actor and reason when the confirmed run is stopped."""
    _, given = await granted_run(person, project)
    run_id = given['attempt_id']
    stopped = await stop_run(person.client, person.headers, run_id, 1, reason='뒤늦은 확인', key='late-stop')
    assert stopped.status_code == 202, stopped.text
    assert (
        await send_control(person, 'tasks.result', unconfirmed_report(given, state='canceled', reason='cancel', seq=5))
    )['ok'] is True
    async with isolated_db() as db:
        stop = await db.get_one(run_model.Stop, UUID(run_id))
        assert stop.received_at == person.clock[0]

    answer = await send_control(
        person,
        'tasks.reconcile',
        confirmation_body(late_confirmation(given, 5, observed_at=_CONFIRMED_AT)),
    )

    assert answer['ok'] is True, answer
    [decision] = answer['body']['decisions']
    assert decision['cancel_requested'] is True
    assert decision['termination_update_accepted'] is True
    assert 'resolved' not in decision
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('human_stop', person.owner_id, '뒤늦은 확인')]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert await seal_records(isolated_db) == [([], _EMPTY_SEAL_HASH)]


async def test_a_late_confirmation_for_an_ended_assignment_is_ignored(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Leave an ended not-started run and its launch alone, and answer without accepting the update."""
    _, given = await granted_run(person, project)
    assert (await send_control(person, 'tasks.result', ended_report(given)))['ok'] is True
    signals = await project_signals(isolated_db)
    before = (
        await run_state(isolated_db),
        await closure_rows(isolated_db),
        await seal_records(isolated_db),
        await assignment_rows(isolated_db),
        await job_rows(isolated_db),
        await review_attempts(isolated_db),
    )

    answer = await send_control(
        person,
        'tasks.reconcile',
        confirmation_body(late_confirmation(given, 3, observed_at=_CONFIRMED_AT)),
    )

    assert answer['ok'] is True, answer
    assert answer['body']['decisions'] == [
        {
            'task_id': given['task_id'],
            'attempt_id': given['attempt_id'],
            'dispatch_gen': given['dispatch_gen'],
            'start_request_id': 'start',
            'start_decision': 'granted',
            'cancel_requested': False,
            'accepted_result_seq': 3,
        }
    ]
    assert (
        await run_state(isolated_db),
        await closure_rows(isolated_db),
        await seal_records(isolated_db),
        await assignment_rows(isolated_db),
        await job_rows(isolated_db),
        await review_attempts(isolated_db),
    ) == before
    launch = await _launch(isolated_db)
    assert (launch.exit_state, launch.exit_confirmed_at) == (None, None)
    assert await project_signals(isolated_db) == signals


async def test_a_mixed_late_confirmation_ignores_the_ended_run_and_ends_the_unconfirmed_one(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Keep the whole reconcile successful and apply the confirmation that matches an unconfirmed result."""
    await queued_world(person, project, 2)
    [first] = await claim_work(person)
    assert (await start_task(person, first))['body'] == {'granted': True}
    assert (await send_control(person, 'tasks.result', ended_report(first)))['ok'] is True
    [second] = await claim_work(person)
    assert (await start_task(person, second))['body'] == {'granted': True}
    assert (await send_control(person, 'tasks.result', unconfirmed_report(second)))['ok'] is True

    answer = await send_control(
        person,
        'tasks.reconcile',
        confirmation_body(
            late_confirmation(first, 3, observed_at=_CONFIRMED_AT),
            late_confirmation(second, 4, observed_at=_CONFIRMED_AT),
        ),
    )

    assert answer['ok'] is True, answer
    decisions = {item['task_id']: item for item in answer['body']['decisions']}
    assert set(decisions) == {first['task_id'], second['task_id']}
    assert decisions[first['task_id']]['accepted_result_seq'] == 3
    assert 'termination_update_accepted' not in decisions[first['task_id']]
    assert decisions[second['task_id']]['accepted_result_seq'] == 4
    assert decisions[second['task_id']]['termination_update_accepted'] is True
    assert [(status, ended) for status, _, ended in await run_rows(isolated_db)] == [
        ('aborted', True),
        ('aborted', True),
    ]
    assert await closure_rows(isolated_db) == [('grant_lost', None, None), ('outcome_unknown', None, None)]
    assert await seal_records(isolated_db) == [([], _EMPTY_SEAL_HASH)]
    assert [(state, wait) for state, wait, _ in await job_rows(isolated_db)] == [
        ('terminal', None),
        ('terminal', None),
    ]
    rows = await assignment_rows(isolated_db)
    assert len(rows) == 2 and all(not is_open and not held for _, _, _, is_open, held in rows)
    async with isolated_db() as db:
        launches = list(await db.scalars(select(dispatch_model.Launch)))
    exits = {str(launch.job_id): (launch.exit_state, launch.exit_confirmed_at) for launch in launches}
    assert exits == {
        first['task_id']: (None, None),
        second['task_id']: ('confirmed', datetime.fromisoformat(_CONFIRMED_AT).astimezone(UTC)),
    }


async def _counted_reconcile(person: Person, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Return the SQL statement count and answer of one reconcile request."""
    count = [0]

    def tick(*_: object) -> None:
        count[0] += 1

    event.listen(Engine, 'before_cursor_execute', tick)
    try:
        answer = await send_control(person, 'tasks.reconcile', body)
    finally:
        event.remove(Engine, 'before_cursor_execute', tick)
    return count[0], answer


async def test_reconcile_reads_held_offers_in_the_same_queries_whatever_their_count(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Read one held offer and two hundred in one query rather than one query per offer."""
    _, given = await given_offer(person, project)
    held = held_report(given)
    extras = [
        held | {'task_id': str(uuid4()), 'attempt_id': str(uuid4()), 'dispatch_gen': index + 2} for index in range(199)
    ]
    many = [*extras, held]
    one_count, one = await _counted_reconcile(person, {'held_task_ids': [held['task_id']], 'held': [held]})
    many_count, many_answer = await _counted_reconcile(
        person, {'held_task_ids': [item['task_id'] for item in many], 'held': many}
    )

    assert (one['ok'], many_answer['ok']) == (True, True)
    assert one['body']['decisions'] == many_answer['body']['decisions']
    assert one_count == many_count


async def test_reconcile_reads_any_number_of_confirmations_in_the_same_queries(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Read a few or too many distinct confirmations in the same queries without an error."""
    await given_offer(person, project)
    updates = [
        {
            'task_id': str(uuid4()),
            'attempt_id': str(uuid4()),
            'dispatch_gen': 1,
            'result_seq': 1,
            'termination': 'confirmed',
            'observed_at': _CONFIRMED_AT,
        }
        for _ in range(900)
    ]
    results = [
        await _counted_reconcile(
            person,
            {'held_task_ids': [], 'held': [], 'termination_updates': updates[:count]},
        )
        for count in (1, 50, 900)
    ]

    assert all(answer['ok'] is True for _, answer in results)
    assert all(answer['body']['decisions'] == [] for _, answer in results)
    assert len({query_count for query_count, _ in results}) == 1


async def test_repeated_late_confirmations_keep_only_the_first(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Keep the first confirmation for an assignment before lookup, even when its sequence is wrong."""
    _, given = await granted_run(person, project)
    assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
    wrong = late_confirmation(given, 5, observed_at=_CONFIRMED_AT)
    right = late_confirmation(given, 4, observed_at=_CONFIRMED_AT)

    answer = await send_control(
        person,
        'tasks.reconcile',
        confirmation_body(wrong, right),
    )

    assert answer['ok'] is True, answer
    assert answer['body']['decisions'] == [
        {
            **task_key(given),
            'start_request_id': 'start',
            'start_decision': 'granted',
            'cancel_requested': False,
            'accepted_result_seq': 4,
        }
    ]
    assert await run_state(isolated_db) == ('running', None, None, False)

    accepted = await send_control(
        person,
        'tasks.reconcile',
        confirmation_body(right),
    )

    assert accepted['ok'] is True, accepted
    assert accepted['body']['decisions'][0]['termination_update_accepted'] is True
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('outcome_unknown', None, None)]
    assert await seal_records(isolated_db) == [([], _EMPTY_SEAL_HASH)]


async def test_work_reported_as_run_without_a_grant_is_not_taken(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Judge nothing that was not allowed to start."""
    _, given = await given_offer(person, project)

    answer = await send_control(person, 'tasks.result', ran_report(given))

    assert answer['error']['code'] == 'stale_dispatch'
    assert await run_state(isolated_db) == ('waiting', None, None, False)
    async with isolated_db() as db:
        assert list(await db.scalars(select(dispatch_model.Launch))) == []

    unconfirmed = await send_control(person, 'tasks.result', unconfirmed_report(given))

    assert unconfirmed['error']['code'] == 'stale_dispatch'
    assert await run_state(isolated_db) == ('waiting', None, None, False)
    assert (await _offer(isolated_db)).result is None


@pytest.mark.parametrize(('granted', 'operation', 'relation', 'outcome'), DISPATCH['report_replay'])
async def test_reports_are_replayed_as_the_table_says(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    operation: str,
    relation: str,
    outcome: str,
    *,
    granted: bool,
) -> None:
    """Judge a second report of an offer by its sequence or by the report already taken."""
    _, given = await (granted_run if granted else given_offer)(person, project)
    first_progress = progress_report(given, state='running' if granted else 'waiting')
    result = ran_report(given) if granted else _ran_nothing(given)
    if operation == 'progress':
        if relation != 'newer':
            await send_control(person, 'tasks.progress', first_progress)
        if relation == 'after_result':
            await send_control(person, 'tasks.result', result)
        second = {
            'newer': first_progress,
            'same_seq_same_body': first_progress,
            'same_seq_other_body': first_progress | {'observed_at': '2026-12-23T01:00:31.000Z'},
            'older': first_progress | {'seq': 2},
            'after_result': first_progress | {'seq': 9},
        }[relation]
    else:
        if relation != 'first':
            await send_control(person, 'tasks.result', result)
        second = result | ({'seq': 9} if relation == 'other' else {})
    before = await _offer(isolated_db)

    answer = await send_control(person, f'tasks.{operation}', second)

    after = await _offer(isolated_db)
    if outcome in ('conflict', 'result_conflict'):
        assert answer['error']['code'] == outcome
    else:
        assert answer['body'] == task_key(given) | {'seq': second['seq']}
    if outcome != 'apply':
        assert (after.last_seq, after.last_progress_hash, after.result) == (
            before.last_seq,
            before.last_progress_hash,
            before.result,
        )


def _ran_nothing(given: dict[str, Any]) -> dict[str, Any]:
    return ran_report(
        given,
        state='canceled',
        stage='prepare',
        started_at=None,
        termination='not_started',
        reason='cancel',
        observed_model=None,
        model_source='unconfirmed',
        applied_config_version=None,
        output={},
    )


async def test_progress_shows_the_wait_and_then_the_start(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Change the run only when what it shows changes, and note the start the PC gives."""
    _, given = await given_offer(person, project)
    signals = await project_signals(isolated_db)

    await send_control(person, 'tasks.progress', progress_report(given, 2, state='waiting', wait_reason='pc_full'))
    await send_control(person, 'tasks.progress', progress_report(given, 3, state='waiting', wait_reason='pc_full'))
    # A report before the grant leaves the lost grant answer recoverable, and starts nothing.
    await send_control(person, 'tasks.progress', progress_report(given, 4, state='start_pending'))
    assert (await start_task(person, given, request_id='start'))['body'] == {'granted': True}
    assert (await start_task(person, given, request_id='start'))['body'] == {'granted': True}

    assert (await _offer(isolated_db)).wait_reason is None
    assert await job_rows(isolated_db) == [('start_granted', None, 5)]
    assert (await _launch(isolated_db)).started_at is None

    await send_control(person, 'tasks.progress', progress_report(given, 6))
    await send_control(person, 'tasks.progress', progress_report(given, 7, started_at='2026-12-23T02:00:00.000Z'))

    started = (await _launch(isolated_db)).started_at
    assert started is not None
    assert started.isoformat() == '2026-12-23T01:00:30+00:00'
    assert await job_rows(isolated_db) == [('running', None, 6)]
    assert (await run_rows(isolated_db)) == [('running', 6, False)]
    # The wait appears and clears, the grant changes the round too, and the start is seen once.
    # The signals of the grant's one commit come in the order of their IDs, so only their number is fixed.
    assert sorted((await project_signals(isolated_db))[len(signals) :]) == ['round.changed', *['run.changed'] * 4]
    assert (await start_task(person, given, request_id='start'))['body'] == {
        'granted': False,
        'reason': 'already_granted',
    }


async def test_a_progress_report_for_a_finalized_round_changes_nothing(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Take it, so that the PC carries on to its end report."""
    _, given = await granted_run(person, project)
    await finalize_rounds(person)

    assert (await send_control(person, 'tasks.progress', progress_report(given)))['ok'] is True

    assert (await _offer(isolated_db)).last_seq is None
    assert (await _launch(isolated_db)).started_at is None


@pytest.mark.parametrize('operation', ['progress', 'result'])
async def test_a_report_that_waited_while_the_server_closed_the_offer_is_refused(
    person: Person, project: UUID, isolated_db: Factory, operation: str
) -> None:
    """Judge the offer as it is once the round is locked."""
    world, given = await granted_run(person, project)
    body = progress_report(given) if operation == 'progress' else ran_report(given)

    async def report() -> Any:
        return await send_control(person, f'tasks.{operation}', body)

    async def close(db: AsyncSession) -> None:
        await db.execute(update(dispatch_model.Assignment).values(closed_at=person.clock[0]))

    answer = await while_round_held(isolated_db, world.round_id, report, close)

    assert answer['error']['code'] == 'stale_dispatch'
    assert await run_state(isolated_db) == ('running', None, None, False)
    assert await _observations(isolated_db) == []


async def test_a_result_that_waited_while_the_run_ended_leaves_it_as_it_was(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Keep the first recorded cause, and only close the offer."""
    world, given = await granted_run(person, project)

    async def report() -> Any:
        return await send_control(person, 'tasks.result', ran_report(given))

    async def end(db: AsyncSession) -> None:
        await db.execute(update(run_model.Run).values(status='aborted', ended_at=person.clock[0]))
        db.add(run_model.Closure(run_id=UUID(given['attempt_id']), at=person.clock[0], cause='worker_error'))
        await db.flush()

    answer = await while_round_held(isolated_db, world.round_id, report, end)

    assert answer['ok'] is True, answer
    assert await run_state(isolated_db) == ('aborted', None, None, True)
    assert await closure_rows(isolated_db) == [('worker_error', None, None)]
    assert await review_attempts(isolated_db) == []
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]


# What a result and another change leave, by which commits first: (run status, offer open, slot held).
_RECORDED = ('recorded', False, False)
_AFTER: dict[Any, tuple[tuple[str, bool, bool], tuple[str, bool, bool]]] = {
    replace_pc: (_RECORDED, ('aborted', False, False)),
    disconnect_pc: (_RECORDED, ('running', True, True)),
    disable_account: (_RECORDED, ('running', True, True)),
    remove_from_project: (_RECORDED, _RECORDED),
    # A finalized round takes the end of the process and no verdict.
    finalize_change: (_RECORDED, ('running', False, False)),
}


@pytest.mark.parametrize('result_first', [True, False], ids=['result-first', 'change-first'])
@pytest.mark.parametrize('prepare', _AFTER, ids=lambda call: call.__name__.strip('_'))
async def test_a_result_and_a_change_to_the_run_take_turns(
    person: Person,
    project: UUID,
    administrator: UUID,
    isolated_db: Factory,
    prepare: Any,
    *,
    result_first: bool,
) -> None:
    """Judge at most once, never over an ended run, and hold no slot for work that is over."""
    world, given = await granted_run(person, project)
    change = await prepare(person, project, administrator)

    async def report() -> Any:
        return await send_control(person, 'tasks.result', ran_report(given))

    row = ('qa_round', UUID(world.round_id)) if prepare is finalize_change else ('account', person.owner_id)
    if result_first:
        answer, _ = await ordered_behind_row_lock(isolated_db, *row, report, change)
    else:
        _, answer = await ordered_behind_row_lock(isolated_db, *row, change, report)

    status, offer_open, slot_held = _AFTER[prepare][0 if result_first else 1]
    assert answer['ok'] is (result_first or prepare in (remove_from_project, finalize_change)), answer
    assert (await run_state(isolated_db))[0] == status
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', offer_open, slot_held)]
    assert len(await review_attempts(isolated_db)) == (status == 'recorded')
    assert len(await seal_records(isolated_db)) == (status == 'recorded')
    assert len(await closure_rows(isolated_db)) == (status == 'aborted')


async def test_results_sent_at_once_give_one_verdict(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Accept every copy of the report that won and refuse every copy of the other."""
    _, given = await granted_run(person, project)
    reports: Sequence[dict[str, Any]] = [ran_report(given), ran_report(given, output=output_body(verdict='FAIL'))] * 4

    async with asyncio.timeout(30):
        answers = await asyncio.gather(*(send_control(person, 'tasks.result', report) for report in reports))

    verdict = (await run_state(isolated_db))[1]
    for report, answer in zip(reports, answers, strict=True):
        won = report['output']['verdict'] == verdict
        assert answer['ok'] is won, answers
        assert won or answer['error']['code'] == 'result_conflict'
    assert len(await review_attempts(isolated_db)) == 1
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    assert await job_rows(isolated_db) == [('terminal', None, 4)]


async def test_a_verdict_is_not_kept_without_its_first_review(
    person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Roll everything back when the review cannot be recorded, and take the same report later."""
    _, given = await granted_run(person, project)
    ensure = task_launches.initial_reviews.ensure_initial_review

    async def fail(*args: Any, **kwargs: Any) -> None:
        await ensure(*args, **kwargs)
        raise RuntimeError('the review could not be recorded')

    monkeypatch.setattr(task_launches.initial_reviews, 'ensure_initial_review', fail)
    with pytest.raises(RuntimeError):
        await send_control(person, 'tasks.result', ran_report(given))

    assert await run_state(isolated_db) == ('running', None, None, False)
    assert (await review_attempts(isolated_db), await seal_records(isolated_db), await _observations(isolated_db)) == (
        [],
        [],
        [],
    )
    assert await _steps(isolated_db) == [None, None]
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]
    assert (await _offer(isolated_db)).result is None

    monkeypatch.setattr(task_launches.initial_reviews, 'ensure_initial_review', ensure)
    assert (await send_control(person, 'tasks.result', ran_report(given)))['ok'] is True
    assert (await run_state(isolated_db))[0] == 'recorded'
    assert len(await review_attempts(isolated_db)) == 1


async def test_the_next_run_is_given_once_a_result_frees_the_slot(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Carry on through the queue past the person's limit of four."""
    world = await queued_world(person, project, 6)
    recorded = 0
    held: list[dict[str, Any]] = []
    while True:
        held += await claim_work(person, held=tuple(item['task_id'] for item in held))
        if len(held) < 4 and recorded + len(held) < len(world.cases):
            continue
        assert len(held) <= 4
        if not held:
            break
        given = held.pop(0)
        await start_task(person, given)
        assert (await send_control(person, 'tasks.result', ran_report(given)))['ok'] is True
        recorded += 1

    assert [status for status, _, _ in await run_rows(isolated_db)] == ['recorded'] * 6


async def test_the_database_keeps_one_first_review_and_known_values(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Reject unknown values, a model without a source, a second first review and a review that half ended."""
    _, given = await granted_run(person, project)
    await send_control(person, 'tasks.result', ran_report(given))
    run_id, job_id = UUID(given['attempt_id']), UUID(given['task_id'])

    async def unknown_verdict(db: AsyncSession) -> None:
        await db.execute(update(run_model.Run).values(verdict='OK'))

    async def model_without_a_source(db: AsyncSession) -> None:
        await db.execute(update(result_model.ModelObservation).values(source='unknown'))

    async def unknown_file_state(db: AsyncSession) -> None:
        db.add(result_model.Artifact(job_id=job_id, assignment_no=1, artifact_id='s1-1', step_id='1', state='lost'))
        await db.flush()

    def review(**values: Any) -> ReviewAttempt:
        kept: dict[str, Any] = {
            'id': uuid4(),
            'run_id': run_id,
            'requester_id': person.owner_id,
            'seal_hash': b'0' * 32,
        }
        kept |= {'initial': False, 'state': 'waiting', 'created_at': person.clock[0]}
        return ReviewAttempt(**kept | values)

    ended = {'ended_at': person.clock[0]}
    refused: list[dict[str, Any]] = [
        {'initial': True, 'state': 'ended', 'end_reason': 'review_held', **ended},
        {'state': 'paused'},
        {'end_reason': 'review_held'},
        {'state': 'completed', 'end_reason': 'review_held', **ended},
        {'state': 'failed', **ended},
        {'state': 'ended', 'end_reason': 'review_held'},
        {'state': 'running', **ended},
    ]

    async def add(values: dict[str, Any], db: AsyncSession) -> None:
        db.add(review(**values))
        await db.flush()

    for write in (
        unknown_verdict,
        model_without_a_source,
        unknown_file_state,
        *(partial(add, row) for row in refused),
    ):
        with pytest.raises(IntegrityError):
            async with isolated_db.begin() as db:
                await write(db)
    async with isolated_db.begin() as db:
        db.add(
            result_model.Artifact(
                job_id=job_id,
                assignment_no=1,
                artifact_id='s1-1',
                step_id='1',
                state='missing',
                reason='file_missing',
            )
        )
        db.add_all([
            review(),
            review(state='running'),
            review(state='completed', **ended),
            review(state='failed', end_reason='timeout', **ended),
        ])


async def test_the_database_keeps_a_launch_exit_state_and_its_confirmed_time(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Accept a confirmed exit with its time and reject unknown or incomplete exit records."""
    _, given = await granted_run(person, project)
    report = ran_report(given)
    assert (await send_control(person, 'tasks.result', report))['ok'] is True
    async with isolated_db() as db:
        launch = (await db.scalars(select(dispatch_model.Launch))).one()
        assert launch.exit_state == 'confirmed'
        assert launch.exit_confirmed_at == datetime.fromisoformat(report['observed_at']).astimezone(UTC)

    for values in (
        {'exit_state': 'unknown'},
        {'exit_state': 'confirmed', 'exit_confirmed_at': None},
        {'exit_state': 'unconfirmed', 'exit_confirmed_at': person.clock[0]},
        {'exit_state': None, 'exit_confirmed_at': person.clock[0]},
    ):
        with pytest.raises(IntegrityError):
            async with isolated_db.begin() as db:
                await db.execute(update(dispatch_model.Launch).values(**values))
