"""Take the progress and the end of work that ran, and record its verdict, against real PostgreSQL."""

import asyncio
import hashlib
import json

from functools import partial
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID, uuid4

import pytest

from loguru import logger
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from backend.app.console.model.changes import Change
from backend.app.console.service import task_launches
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import results as result_model
from backend.app.execution.model import runs as run_model
from backend.app.review.model.attempts import ReviewAttempt
from backend.app.system.model.instance import Audit
from tests.integration.console.test_task_claims import (
    _assignments,
    _claim,
    _disable,
    _disconnect,
    _jobs,
    _queued_world,
    _remove_from_project,
    _replace,
    _send,
)
from tests.integration.console.test_task_claims import app as app
from tests.integration.console.test_task_claims import person as person
from tests.integration.console.test_task_claims import project as project
from tests.integration.console.test_task_starts import (
    _TABLES,
    _closures,
    _finalize,
    _finalize_rounds,
    _given,
    _held,
    _key,
    _runs,
    _start,
    _while_the_round_is_held,
)
from tests.support.console_accounts import API
from tests.support.project_locks import ordered_behind_row_lock

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.integration.console.test_run_requests import World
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


async def _granted(person: Person, project: UUID) -> tuple[World, dict[str, Any]]:
    """One run of a TC with two steps, allowed to start."""
    world, given = await _given(person, project)
    assert (await _start(person, given, request_id='start'))['body'] == {'granted': True}
    return world, given


def _progress(given: dict[str, Any], seq: int = 3, *, state: str = 'running', **changes: Any) -> dict[str, Any]:
    body = _key(given) | {
        'seq': seq,
        'state': state,
        'stage': 'execute' if state == 'running' else 'prepare',
        'producer': 'daemon',
        'observed_at': _STARTED,
    }
    if state == 'running':
        body |= {'started_at': _STARTED, 'applied_config_version': given['job_spec']['config_version']}
    return body | changes


def _step(step_id: str, status: str = 'passed', **changes: Any) -> dict[str, Any]:
    step = {'step_id': step_id, 'status': status, 'observed': f'seen {step_id}', 'evidence_kinds': []}
    return step | {'artifact_ids': []} | changes


def _output(*steps: dict[str, Any], verdict: str = 'PASS', **changes: Any) -> dict[str, Any]:
    output = {'format': 'qarness.exec-result/1', 'verdict': verdict, 'summary': 'all as expected'}
    return output | {'steps': list(steps) or [_step('1'), _step('2')]} | changes


def _ran(given: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """The end report of work that ran and succeeded."""
    spec = given['job_spec']
    return (
        _key(given)
        | {
            'seq': 4,
            'state': 'succeeded',
            'stage': 'execute',
            'producer': 'claude_code',
            'observed_at': '2026-12-23T01:00:50.000Z',
            'role': 'exec',
            'started_at': _STARTED,
            'termination': 'confirmed',
            'reason': None,
            'requested_model': spec['requested_model'],
            'observed_model': spec['requested_model'],
            'model_source': 'provider_event',
            'applied_config_version': spec['config_version'],
            'output': _output(),
        }
        | changes
    )


async def _run(isolated_db: Factory) -> tuple[str, str | None, str | None, bool]:
    async with isolated_db() as db:
        row = (await db.scalars(select(run_model.Run))).one()
        return row.status, row.verdict, row.reason, row.ended_at is not None


async def _steps(isolated_db: Factory) -> list[dict[str, object] | None]:
    async with isolated_db() as db:
        rows = await db.scalars(select(run_model.RunStep).order_by(run_model.RunStep.step_id))
        return [row.result for row in rows]


async def _observations(isolated_db: Factory) -> list[tuple[str | None, int | None, str | None, str]]:
    async with isolated_db() as db:
        rows = await db.scalars(select(result_model.ModelObservation))
        return [(row.cli_version, row.applied_revision, row.observed_model, row.source) for row in rows]


async def _reviews(isolated_db: Factory) -> list[tuple[str, str | None, bool, bytes]]:
    async with isolated_db() as db:
        rows = await db.scalars(select(ReviewAttempt))
        return [(row.state, row.end_reason, row.initial, row.seal_hash) for row in rows]


async def _seals(isolated_db: Factory) -> list[tuple[list[dict[str, object]], bytes]]:
    async with isolated_db() as db:
        return [(row.items, row.manifest_hash) for row in await db.scalars(select(result_model.Seal))]


async def _launch(isolated_db: Factory) -> dispatch_model.Launch:
    async with isolated_db() as db:
        return (await db.scalars(select(dispatch_model.Launch))).one()


async def _offer(isolated_db: Factory) -> dispatch_model.Assignment:
    async with isolated_db() as db:
        return (await db.scalars(select(dispatch_model.Assignment))).one()


async def _signals(isolated_db: Factory) -> list[str]:
    async with isolated_db() as db:
        return list(await db.scalars(select(Change.type).where(Change.scope == 'project').order_by(Change.seq)))


async def test_a_verdict_is_recorded_once_with_its_steps_model_seal_and_first_review(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Record what the PC judged, free the slot, hold the automatic review and answer a resend the same way."""
    _, given = await _granted(person, project)
    signals = await _signals(isolated_db)
    output = _output(
        _step('2', 'failed', evidence_kinds=['presence', 'state']),
        _step('1'),
        verdict='FAIL',
        evidence_issues=['no response body'],
    )
    report = _ran(given, output=output)

    first = await _send(person, 'tasks.result', report, request_id='report')

    assert first['body'] == _key(given) | {'seq': 4}
    assert await _run(isolated_db) == ('recorded', 'FAIL', 'all as expected', True)
    assert await _steps(isolated_db) == [
        {'outcome': 'passed', 'observation': 'seen 1', 'evidenceKinds': []},
        {'outcome': 'failed', 'observation': 'seen 2', 'evidenceKinds': ['state', 'presence']},
    ]
    # The CLI version is what the PC had reported when the start was allowed.
    assert await _observations(isolated_db) == [('mock', 1, 'mock-exec', 'provider_event')]
    assert (await _launch(isolated_db)).started_at is not None
    [(items, seal_hash)] = await _seals(isolated_db)
    assert items == []
    assert await _reviews(isolated_db) == [('ended', 'review_held', True, seal_hash)]
    assert await _assignments(isolated_db) == [(1, 8, 'D2', False, False)]
    assert await _jobs(isolated_db) == [('terminal', None, 4)]
    assert await _closures(isolated_db) == []
    assert sorted((await _signals(isolated_db))[len(signals) :]) == ['round.changed', 'run.changed']
    assert (await person.view())['activeJobs'] == 0
    assert (await _offer(isolated_db)).result == report

    signals = await _signals(isolated_db)
    assert await _send(person, 'tasks.result', report, request_id='report') == first
    assert (await _send(person, 'tasks.result', report))['body'] == first['body']
    other = await _send(person, 'tasks.result', report | {'output': _output()})

    assert other['error']['code'] == 'result_conflict'
    assert await _run(isolated_db) == ('recorded', 'FAIL', 'all as expected', True)
    assert len(await _reviews(isolated_db)) == 1
    assert await _signals(isolated_db) == signals
    [decision] = (await person.reconcile(_held(given)))['decisions']
    assert decision['accepted_result_seq'] == 4
    # Work that was reported on is not granted again.
    assert (await _start(person, given, request_id='start'))['error']['code'] == 'stale_dispatch'


async def test_agent_text_is_masked_before_storing_and_a_resend_gets_the_same_answer(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Mask the agent's summary, observation and evidence issues everywhere while keeping the raw digest."""
    world, given = await _granted(person, project)
    secret = _secret()
    output = _output(
        _step('1', observed=f'password={secret}'),
        _step('2', observed='seen 2'),
        summary=f'비밀번호: {secret}',
        evidence_issues=[f'token={secret}'],
    )
    report = _ran(given, output=output)
    logged: list[str] = []
    sink = logger.add(logged.append, level='DEBUG')
    try:
        first = await _send(person, 'tasks.result', report, request_id='report')
        again = await _send(person, 'tasks.result', report, request_id='report')
        plain = await _send(person, 'tasks.result', report)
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
    world, given = await _granted(person, project)
    secret = _secret()
    observed = f'password={secret}'

    await _send(person, 'tasks.result', _ran(given, observed_model=observed))

    assert await _observations(isolated_db) == [('mock', 1, 'password=[가림]', 'provider_event')]
    assert await _run(isolated_db) == ('aborted', None, None, True)
    assert await _closures(isolated_db) == [('model_mismatch', None, None)]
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
    _, given = await _granted(person, project)
    secret = _secret()
    nested: object = f'password={secret}'
    for _ in range(600):
        nested = {'level': nested}

    answer = await _send(person, 'tasks.result', _ran(given, output=cast('dict[str, Any]', nested)))

    assert answer['ok'] is True, answer
    assert await _run(isolated_db) == ('aborted', None, None, True)
    assert await _closures(isolated_db) == [('output_invalid', None, None)]
    assert await _steps(isolated_db) == [None, None]
    stored = json.dumps((await _offer(isolated_db)).result, ensure_ascii=False)
    assert 'password=[가림]' in stored
    assert secret not in stored


_INVALID_OUTPUTS: dict[str, dict[str, Any]] = {
    'empty': {},
    'missing-step': _output(_step('1')),
    'repeated-step': _output(_step('1'), _step('1'), _step('2')),
    'repeated-instead': _output(_step('1'), _step('1')),
    'unknown-step': _output(_step('1'), _step('3')),
    'unknown-kind': _output(_step('1', evidence_kinds=['video']), _step('2')),
    'repeated-kind': _output(_step('1', evidence_kinds=['state', 'state']), _step('2')),
    'kind-on-blocked': _output(_step('1', 'blocked', evidence_kinds=['state']), _step('2')),
    'kind-on-not-run': _output(_step('1', 'not_run', evidence_kinds=['state']), _step('2')),
    'not-run-without-reason': _output(_step('1', 'not_run', observed=' '), _step('2')),
    'place-of-another-step': _output(_step('1', artifact_ids=['s2-1']), _step('2')),
    'repeated-file': _output(_step('1', artifact_ids=['s1-1', 's1-1']), _step('2')),
    'unknown-status': _output(_step('1', 'skipped'), _step('2')),
    'unknown-verdict': _output(verdict='OK'),
    'blank-summary': _output(summary=' '),
    'unknown-field': _output(note=_SECRET),
    'unknown-format': _output(format='qarness.exec-result/2'),
    'null-issues': _output(evidence_issues=None),
}


@pytest.mark.parametrize('output', _INVALID_OUTPUTS.values(), ids=list(_INVALID_OUTPUTS))
async def test_a_result_that_is_not_in_the_agreed_form_ends_the_run_without_a_verdict(
    person: Person, project: UUID, isolated_db: Factory, output: dict[str, Any]
) -> None:
    """Take the end all the same, and record neither steps nor a verdict."""
    _, given = await _granted(person, project)

    answer = await _send(person, 'tasks.result', _ran(given, output=output))

    assert answer['ok'] is True, answer
    assert await _run(isolated_db) == ('aborted', None, None, True)
    assert await _closures(isolated_db) == [('output_invalid', None, None)]
    assert await _steps(isolated_db) == [None, None]
    assert await _reviews(isolated_db) == []
    assert await _seals(isolated_db) == [([], _EMPTY_SEAL_HASH)]
    assert await _assignments(isolated_db) == [(1, 8, 'D2', False, False)]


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
    world, given = await _granted(person, project)
    logged: list[str] = []
    sink = logger.add(logged.append, level='DEBUG')
    try:
        report = _ran(given, state=state, reason=reason, output={'error': f'token={_SECRET}'})
        answer = await _send(person, 'tasks.result', report)
    finally:
        logger.remove(sink)

    assert answer['ok'] is True, answer
    assert await _run(isolated_db) == ('aborted', None, None, True)
    assert await _closures(isolated_db) == [(cause, None, None)]
    assert await _reviews(isolated_db) == []
    assert await _seals(isolated_db) == [([], _EMPTY_SEAL_HASH)]
    assert await _assignments(isolated_db) == [(1, 8, 'D2', False, False)]
    assert (await _offer(isolated_db)).result == report
    shown = await person.client.get(
        f'{API}/projects/{project}/execution-view',
        headers=person.headers,
        params={'screen': 'S6', 'roundId': world.round_id},
    )
    async with isolated_db() as db:
        audited = [json.dumps(row.details) + str(row.reason_code) for row in await db.scalars(select(Audit))]
    assert _SECRET not in shown.text + ''.join(audited) + ''.join(logged)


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
) -> None:
    """Tell an unconfirmed model from a different one, and fill neither in from the request."""
    _, given = await _granted(person, project)
    report = _ran(given, observed_model=observed, model_source=source, applied_config_version=f'{uuid4()}:1')

    await _send(person, 'tasks.result', report)

    assert await _observations(isolated_db) == [('mock', None, *recorded)]
    assert (await _run(isolated_db))[0] == ('aborted' if cause else 'recorded')
    assert await _closures(isolated_db) == ([(cause, None, None)] if cause else [])
    assert len(await _reviews(isolated_db)) == (0 if cause else 1)
    assert len(await _seals(isolated_db)) == 1


async def test_a_result_for_a_role_the_offer_does_not_have_is_refused(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Refuse the form, and with it the evidence access only a review may report."""
    _, given = await _granted(person, project)
    access = [{'artifact_id': 's1-1', 'access': 'read'}]

    for extra in ({}, {'evidence_access': access}):
        answer = await _send(person, 'tasks.result', _ran(given, role='review', **extra))
        assert answer['error']['code'] == 'invalid_request', answer

    assert await _run(isolated_db) == ('running', None, None, False)
    assert await _assignments(isolated_db) == [(1, 8, 'D2', True, True)]
    assert (await _offer(isolated_db)).result is None


@pytest.mark.parametrize('state', ['succeeded', 'failed'])
@pytest.mark.parametrize('producer', ['codex', 'agy'])
async def test_output_another_cli_made_is_not_judged(
    person: Person, project: UUID, isolated_db: Factory, producer: str, state: str
) -> None:
    """Take the end, and use neither its output nor the model it names."""
    _, given = await _granted(person, project)
    output = _output(_step('1', artifact_ids=['s1-1']), _step('2'))

    answer = await _send(person, 'tasks.result', _ran(given, producer=producer, state=state, output=output))

    assert answer['ok'] is True, answer
    assert await _run(isolated_db) == ('aborted', None, None, True)
    assert await _closures(isolated_db) == [('output_invalid', None, None)]
    assert await _observations(isolated_db) == [('mock', 1, None, 'unknown')]
    assert await _steps(isolated_db) == [None, None]
    assert await _reviews(isolated_db) == []
    assert await _seals(isolated_db) == [([], _EMPTY_SEAL_HASH)]
    assert await _assignments(isolated_db) == [(1, 8, 'D2', False, False)]


async def test_a_success_the_daemon_reports_for_its_cli_is_judged(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """The contract lets the daemon be the producer of any report."""
    _, given = await _granted(person, project)

    await _send(person, 'tasks.result', _ran(given, producer='daemon'))

    assert (await _run(isolated_db))[:2] == ('recorded', 'PASS')


async def test_a_request_whose_transaction_failed_is_not_remembered(
    person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remember a request ID only with what was committed for it."""
    _, given = await _granted(person, project)
    take = task_launches.take_end

    async def fail(*args: Any, **kwargs: Any) -> Any:
        await take(*args, **kwargs)
        raise RuntimeError('the commit never happened')

    monkeypatch.setattr(task_launches, 'take_end', fail)
    with pytest.raises(RuntimeError):
        await _send(person, 'tasks.result', _ran(given), request_id='report')
    monkeypatch.setattr(task_launches, 'take_end', take)

    other = _ran(given, output=_output(verdict='FAIL'))
    assert (await _send(person, 'tasks.result', other, request_id='report'))['ok'] is True
    assert (await _send(person, 'tasks.result', _ran(given), request_id='report'))['error']['code'] == 'conflict'


@pytest.mark.parametrize('state', ['starting', 'running', 'stopping'])
async def test_only_a_report_received_after_the_grant_ends_its_replay(
    person: Person, project: UUID, isolated_db: Factory, state: str
) -> None:
    """A report from before the grant is kept, and says nothing about whether the grant arrived."""
    _, given = await _given(person, project)
    early = _progress(given, 2, state=state)
    assert (await _send(person, 'tasks.progress', early))['ok'] is True
    assert (await _offer(isolated_db)).last_seq == 2

    for _ in range(2):
        assert (await _start(person, given, request_id='start'))['body'] == {'granted': True}
    # The same report sent again tells nothing new.
    assert (await _send(person, 'tasks.progress', early))['ok'] is True
    assert (await _start(person, given, request_id='start'))['body'] == {'granted': True}

    await _send(person, 'tasks.progress', _progress(given, 3, state=state))

    assert (await _start(person, given, request_id='start'))['body'] == {'granted': False, 'reason': 'already_granted'}


async def test_a_result_with_files_waits_for_them_with_its_steps_recorded(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """Free the slot, keep the offer open and give no verdict until the files are in."""
    _, given = await _granted(person, project)
    signals = await _signals(isolated_db)
    output = _output(_step('1', artifact_ids=['s1-1', 's1-t']), _step('2', 'not_run', observed='after a block'))
    report = _ran(given, output=output)

    assert (await _send(person, 'tasks.result', report))['ok'] is True

    assert await _run(isolated_db) == ('running', None, None, False)
    assert (await _steps(isolated_db))[1] == {'outcome': 'not_run', 'reason': 'after a block', 'evidenceKinds': []}
    async with isolated_db() as db:
        files = await db.scalars(select(result_model.Artifact).order_by(result_model.Artifact.artifact_id))
        assert [(file.artifact_id, file.step_id, file.state) for file in files] == [
            ('s1-1', '1', 'declared'),
            ('s1-t', '1', 'declared'),
        ]
    assert (await _seals(isolated_db), await _reviews(isolated_db)) == ([], [])
    assert await _assignments(isolated_db) == [(1, 8, 'D2', True, False)]
    assert (await _signals(isolated_db))[len(signals) :] == ['run.changed']
    assert (await _send(person, 'tasks.result', report))['ok'] is True
    assert (await _send(person, 'tasks.progress', _progress(given, 5)))['ok'] is True
    assert (await _start(person, given, request_id='start'))['body'] == {'granted': False, 'reason': 'already_granted'}

    # A replacement ends what the old PC can no longer send.
    await (await _replace(person, project, administrator))()

    assert await _run(isolated_db) == ('aborted', None, None, True)
    assert await _closures(isolated_db) == [('device_replaced', None, None)]
    assert await _assignments(isolated_db) == [(1, 8, 'D2', False, False)]


async def test_a_result_with_files_and_another_model_is_not_judged_early(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Wait for the files, and keep the model that will deny the run its verdict."""
    _, given = await _granted(person, project)
    output = _output(_step('1', artifact_ids=['s1-1']), _step('2'))

    await _send(person, 'tasks.result', _ran(given, output=output, observed_model='another-model'))

    assert await _run(isolated_db) == ('running', None, None, False)
    assert await _observations(isolated_db) == [('mock', 1, 'another-model', 'provider_event')]
    assert (await _reviews(isolated_db), await _seals(isolated_db)) == ([], [])


@pytest.mark.parametrize(
    'changes',
    [
        {'state': 'start_unknown', 'termination': 'unconfirmed', 'reason': 'lost'},
        {'state': 'outcome_unknown', 'termination': 'unconfirmed', 'reason': 'lost'},
        {'state': 'failed', 'termination': 'unconfirmed', 'reason': 'lost'},
    ],
    ids=['start-unknown', 'outcome-unknown', 'failed-unconfirmed'],
)
async def test_an_end_the_pc_cannot_confirm_keeps_the_slot(
    person: Person, project: UUID, isolated_db: Factory, changes: dict[str, Any]
) -> None:
    """Receive no unconfirmed end yet, so nothing is judged or released."""
    _, given = await _granted(person, project)

    answer = await _send(person, 'tasks.result', _ran(given, output={}, **changes))

    assert answer['error']['code'] == 'stale_dispatch'
    assert await _run(isolated_db) == ('running', None, None, False)
    assert await _assignments(isolated_db) == [(1, 8, 'D2', True, True)]
    assert (await _offer(isolated_db)).result is None


async def test_work_reported_as_run_without_a_grant_is_not_taken(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Judge nothing that was not allowed to start."""
    _, given = await _given(person, project)

    answer = await _send(person, 'tasks.result', _ran(given))

    assert answer['error']['code'] == 'stale_dispatch'
    assert await _run(isolated_db) == ('waiting', None, None, False)


@pytest.mark.parametrize(('granted', 'operation', 'relation', 'outcome'), _TABLES['report_replay'])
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
    _, given = await (_granted if granted else _given)(person, project)
    first_progress = _progress(given, state='running' if granted else 'waiting')
    result = _ran(given) if granted else _ran_nothing(given)
    if operation == 'progress':
        if relation != 'newer':
            await _send(person, 'tasks.progress', first_progress)
        if relation == 'after_result':
            await _send(person, 'tasks.result', result)
        second = {
            'newer': first_progress,
            'same_seq_same_body': first_progress,
            'same_seq_other_body': first_progress | {'observed_at': '2026-12-23T01:00:31.000Z'},
            'older': first_progress | {'seq': 2},
            'after_result': first_progress | {'seq': 9},
        }[relation]
    else:
        if relation != 'first':
            await _send(person, 'tasks.result', result)
        second = result | ({'seq': 9} if relation == 'other' else {})
    before = await _offer(isolated_db)

    answer = await _send(person, f'tasks.{operation}', second)

    after = await _offer(isolated_db)
    if outcome in ('conflict', 'result_conflict'):
        assert answer['error']['code'] == outcome
    else:
        assert answer['body'] == _key(given) | {'seq': second['seq']}
    if outcome != 'apply':
        assert (after.last_seq, after.last_progress_hash, after.result) == (
            before.last_seq,
            before.last_progress_hash,
            before.result,
        )


def _ran_nothing(given: dict[str, Any]) -> dict[str, Any]:
    return _ran(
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
    _, given = await _given(person, project)
    signals = await _signals(isolated_db)

    await _send(person, 'tasks.progress', _progress(given, 2, state='waiting', wait_reason='pc_full'))
    await _send(person, 'tasks.progress', _progress(given, 3, state='waiting', wait_reason='pc_full'))
    # A report before the grant leaves the lost grant answer recoverable, and starts nothing.
    await _send(person, 'tasks.progress', _progress(given, 4, state='start_pending'))
    assert (await _start(person, given, request_id='start'))['body'] == {'granted': True}
    assert (await _start(person, given, request_id='start'))['body'] == {'granted': True}

    assert (await _offer(isolated_db)).wait_reason is None
    assert await _jobs(isolated_db) == [('start_granted', None, 5)]
    assert (await _launch(isolated_db)).started_at is None

    await _send(person, 'tasks.progress', _progress(given, 6))
    await _send(person, 'tasks.progress', _progress(given, 7, started_at='2026-12-23T02:00:00.000Z'))

    started = (await _launch(isolated_db)).started_at
    assert started is not None
    assert started.isoformat() == '2026-12-23T01:00:30+00:00'
    assert await _jobs(isolated_db) == [('running', None, 6)]
    assert (await _runs(isolated_db)) == [('running', 6, False)]
    # The wait appears and clears, the grant changes the round too, and the start is seen once.
    # The signals of the grant's one commit come in the order of their IDs, so only their number is fixed.
    assert sorted((await _signals(isolated_db))[len(signals) :]) == ['round.changed', *['run.changed'] * 4]
    assert (await _start(person, given, request_id='start'))['body'] == {'granted': False, 'reason': 'already_granted'}


async def test_a_progress_report_for_a_finalized_round_changes_nothing(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Take it, so that the PC carries on to its end report."""
    _, given = await _granted(person, project)
    await _finalize_rounds(person)

    assert (await _send(person, 'tasks.progress', _progress(given)))['ok'] is True

    assert (await _offer(isolated_db)).last_seq is None
    assert (await _launch(isolated_db)).started_at is None


@pytest.mark.parametrize('operation', ['progress', 'result'])
async def test_a_report_that_waited_while_the_server_closed_the_offer_is_refused(
    person: Person, project: UUID, isolated_db: Factory, operation: str
) -> None:
    """Judge the offer as it is once the round is locked."""
    world, given = await _granted(person, project)
    body = _progress(given) if operation == 'progress' else _ran(given)

    async def report() -> Any:
        return await _send(person, f'tasks.{operation}', body)

    async def close(db: AsyncSession) -> None:
        await db.execute(update(dispatch_model.Assignment).values(closed_at=person.clock[0]))

    answer = await _while_the_round_is_held(isolated_db, world.round_id, report, close)

    assert answer['error']['code'] == 'stale_dispatch'
    assert await _run(isolated_db) == ('running', None, None, False)
    assert await _observations(isolated_db) == []


async def test_a_result_that_waited_while_the_run_ended_leaves_it_as_it_was(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Keep the first recorded cause, and only close the offer."""
    world, given = await _granted(person, project)

    async def report() -> Any:
        return await _send(person, 'tasks.result', _ran(given))

    async def end(db: AsyncSession) -> None:
        await db.execute(update(run_model.Run).values(status='aborted', ended_at=person.clock[0]))
        db.add(run_model.Closure(run_id=UUID(given['attempt_id']), at=person.clock[0], cause='worker_error'))
        await db.flush()

    answer = await _while_the_round_is_held(isolated_db, world.round_id, report, end)

    assert answer['ok'] is True, answer
    assert await _run(isolated_db) == ('aborted', None, None, True)
    assert await _closures(isolated_db) == [('worker_error', None, None)]
    assert await _reviews(isolated_db) == []
    assert await _assignments(isolated_db) == [(1, 8, 'D2', False, False)]


# What a result and another change leave, by which commits first: (run status, offer open, slot held).
_RECORDED = ('recorded', False, False)
_AFTER: dict[Any, tuple[tuple[str, bool, bool], tuple[str, bool, bool]]] = {
    _replace: (_RECORDED, ('aborted', False, False)),
    _disconnect: (_RECORDED, ('running', True, True)),
    _disable: (_RECORDED, ('running', True, True)),
    _remove_from_project: (_RECORDED, _RECORDED),
    # A finalized round takes the end of the process and no verdict.
    _finalize: (_RECORDED, ('running', False, False)),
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
    world, given = await _granted(person, project)
    change = await prepare(person, project, administrator)

    async def report() -> Any:
        return await _send(person, 'tasks.result', _ran(given))

    row = ('qa_round', UUID(world.round_id)) if prepare is _finalize else ('account', person.owner_id)
    if result_first:
        answer, _ = await ordered_behind_row_lock(isolated_db, *row, report, change)
    else:
        _, answer = await ordered_behind_row_lock(isolated_db, *row, change, report)

    status, offer_open, slot_held = _AFTER[prepare][0 if result_first else 1]
    assert answer['ok'] is (result_first or prepare in (_remove_from_project, _finalize)), answer
    assert (await _run(isolated_db))[0] == status
    assert await _assignments(isolated_db) == [(1, 8, 'D2', offer_open, slot_held)]
    assert len(await _reviews(isolated_db)) == (status == 'recorded')
    assert len(await _seals(isolated_db)) == (status == 'recorded')
    assert len(await _closures(isolated_db)) == (status == 'aborted')


async def test_results_sent_at_once_give_one_verdict(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Accept every copy of the report that won and refuse every copy of the other."""
    _, given = await _granted(person, project)
    reports: Sequence[dict[str, Any]] = [_ran(given), _ran(given, output=_output(verdict='FAIL'))] * 4

    async with asyncio.timeout(30):
        answers = await asyncio.gather(*(_send(person, 'tasks.result', report) for report in reports))

    verdict = (await _run(isolated_db))[1]
    for report, answer in zip(reports, answers, strict=True):
        won = report['output']['verdict'] == verdict
        assert answer['ok'] is won, answers
        assert won or answer['error']['code'] == 'result_conflict'
    assert len(await _reviews(isolated_db)) == 1
    assert await _assignments(isolated_db) == [(1, 8, 'D2', False, False)]
    assert await _jobs(isolated_db) == [('terminal', None, 4)]


async def test_a_verdict_is_not_kept_without_its_first_review(
    person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Roll everything back when the review cannot be recorded, and take the same report later."""
    _, given = await _granted(person, project)
    ensure = task_launches.initial_reviews.ensure_initial_review

    async def fail(*args: Any, **kwargs: Any) -> None:
        await ensure(*args, **kwargs)
        raise RuntimeError('the review could not be recorded')

    monkeypatch.setattr(task_launches.initial_reviews, 'ensure_initial_review', fail)
    with pytest.raises(RuntimeError):
        await _send(person, 'tasks.result', _ran(given))

    assert await _run(isolated_db) == ('running', None, None, False)
    assert (await _reviews(isolated_db), await _seals(isolated_db), await _observations(isolated_db)) == ([], [], [])
    assert await _steps(isolated_db) == [None, None]
    assert await _assignments(isolated_db) == [(1, 8, 'D2', True, True)]
    assert (await _offer(isolated_db)).result is None

    monkeypatch.setattr(task_launches.initial_reviews, 'ensure_initial_review', ensure)
    assert (await _send(person, 'tasks.result', _ran(given)))['ok'] is True
    assert (await _run(isolated_db))[0] == 'recorded'
    assert len(await _reviews(isolated_db)) == 1


async def test_the_next_run_is_given_once_a_result_frees_the_slot(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Carry on through the queue past the person's limit of four."""
    world = await _queued_world(person, project, 6)
    recorded = 0
    held: list[dict[str, Any]] = []
    while True:
        held += await _claim(person, held=tuple(item['task_id'] for item in held))
        if len(held) < 4 and recorded + len(held) < len(world.cases):
            continue
        assert len(held) <= 4
        if not held:
            break
        given = held.pop(0)
        await _start(person, given)
        assert (await _send(person, 'tasks.result', _ran(given)))['ok'] is True
        recorded += 1

    assert [status for status, _, _ in await _runs(isolated_db)] == ['recorded'] * 6


async def test_the_database_keeps_one_first_review_and_known_values(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Reject unknown values, a model without a source, a second first review and a review that half ended."""
    _, given = await _granted(person, project)
    await _send(person, 'tasks.result', _ran(given))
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

    for write in (unknown_verdict, model_without_a_source, unknown_file_state, *(partial(add, row) for row in refused)):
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
