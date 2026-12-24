"""Read a round's attempts and one run of it, as they stand in real PostgreSQL."""

import hashlib
import json
import operator

from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from sqlalchemy import delete, event, select, update

from backend.app.catalog.service import test_cases
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import results as result_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import Round
from backend.app.system.model import Instance
from backend.app.user.model import AccountProject
from backend.app.user.service import add_human
from tests.support.console_accounts import API, assert_contract_error, issue_session_headers
from tests.support.console_actions import stop_run
from tests.support.console_execution import (
    World,
    build_world,
    claim_work,
    disconnect_pc,
    queued_world,
    set_builtin,
)
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.contract_tables import DISPATCH
from tests.support.daemon_owner import Owner, Pc
from tests.support.daemon_person import with_pc
from tests.support.evidence_uploads import result_with
from tests.support.execution_reports import (
    ended_report,
    given_offer,
    granted_run,
    late_confirmation,
    output_body,
    progress_report,
    project_signals,
    ran_report,
    send_control,
    start_task,
    step_body,
    task_key,
    unconfirmed_report,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_PC_NAME = '모의 · Desk 2'


async def _read(
    person: Person, project: UUID, round_id: str, run_id: str | None = None, *, headers: dict[str, str] | None = None
) -> httpx.Response:
    params = {'screen': 'S7' if run_id else 'S6', 'roundId': round_id} | ({'runId': run_id} if run_id else {})
    return await person.client.get(
        f'{API}/projects/{project}/execution-view', params=params, headers=headers or person.headers
    )


async def _detail(person: Person, project: UUID, world: World, run_id: str) -> dict[str, Any]:
    """The run screen's detail, whose attempt is the one the round's list shows."""
    response = await _read(person, project, world.round_id, run_id)
    assert response.status_code == 200, response.text
    body = response.json()
    listed = (await _read(person, project, world.round_id)).json()
    assert body['rounds'] == listed['rounds']
    assert 'detail' not in listed
    assert [item for case in body['rounds'][0]['cases'] for item in case['attempts'] if item['runId'] == run_id] == [
        body['detail']['attempt']
    ]
    return body['detail']


async def _runs(isolated_db: Factory) -> list[str]:
    async with isolated_db() as db:
        return [str(row) for row in await db.scalars(select(run_model.Run.id).order_by(run_model.Run.attempt))]


async def _run_of(person: Person, project: UUID, isolated_db: Factory, steps: int) -> tuple[World, str]:
    """One queued run of a TC with this many steps."""
    world = await build_world(person, project)
    content = test_cases.CaseContent(
        'Shown', 'Sign in', False, tuple(test_cases.Step(f'Step {number}', '') for number in range(steps)), ()
    )
    async with isolated_db.begin() as db:
        case = (await test_cases.create_case(db, project, content, actor_id=person.owner_id)).id
    added = await person.client.post(
        f'{API}/rounds/{world.round_id}/cases',
        headers=person.headers | {'Idempotency-Key': 'shown-case'},
        json={'tcIds': [str(case)]},
    )
    assert added.status_code == 200, added.text
    world.cases = [case]
    response = await world.send([world.item()], key='shown-run')
    assert [item['state'] for item in response.json()['items']] == ['accepted'], response.text
    [run_id] = [item['runId'] for item in response.json()['items']]
    return world, run_id


async def _member(isolated_db: Factory, email: str, project: UUID | None) -> UUID:
    async with isolated_db.begin() as db:
        member = await add_human(db, email=email, hashed_password='fixture', role='user')
        if project is not None:
            db.add(AccountProject(account_id=member, project_id=project))
    return member


async def test_a_run_is_shown_as_it_goes_from_the_queue_to_its_start(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Name the PC once it is offered and the launch once it may start, and send no result before one is taken."""
    world = await queued_world(person, project)
    [run_id] = await _runs(isolated_db)

    waiting = await _detail(person, project, world, run_id)

    step = {'evidence': []}
    profiles = {
        role: {
            'profileId': str(world.profiles[letter]),
            'kind': 'custom',
            'revision': 1,
            'name': letter,
            'provider': provider,
            'requestedModel': model,
            'reasoningEffort': effort,
        }
        for role, letter, provider, model, effort in (
            ('tc', 'C', 'claude', 'mock-exec', 'low'),
            ('review', 'D', 'codex', 'mock-review', 'medium'),
        )
    }
    attempt = {
        'runId': run_id,
        'attemptNo': 1,
        'status': 'waiting',
        'verdict': None,
        'abortCause': None,
        'requesterId': str(person.owner_id),
        'requesterName': 'member@example.org',
        'stepDone': 0,
        'stepTotal': 2,
        'startedAt': None,
        'version': 1,
    }
    before = {
        'attempt': attempt,
        'tcRevision': 1,
        'profiles': profiles,
        'reviewProfiles': [],
        'steps': [
            {'stepId': '1', 'position': 1, 'title': 'Open'} | step,
            {'stepId': '2', 'position': 2, 'title': 'Leave'} | step,
        ],
        'observations': [],
        'exitUnconfirmed': False,
        'deviceName': None,
        'launchId': None,
        'daemonConnection': 'none',
        'lastSeenAt': None,
        'activeStepId': None,
        'cleanupAllowed': False,
        'cleanupDeniedReason': '아직 시작하지 않은 실행입니다.',
        'pendingEvidence': 0,
        'evidenceRecovery': 'idle',
    }
    assert waiting == before

    [given] = await claim_work(person)
    offered = await _detail(person, project, world, run_id)

    seen = datetime.fromisoformat(offered['lastSeenAt'])
    assert seen == person.clock[0]
    assignment = {
        'deviceId': 'D2',
        'generation': 8,
        'assignmentNo': 1,
        'os': 'macos',
        'arch': 'arm64',
        'profileId': str(world.profiles['C']),
        'revision': 1,
        'provider': 'claude',
        'requestedModel': 'mock-exec',
        'reasoningEffort': 'low',
    }
    held = before | {
        'attempt': attempt | {'version': 2},
        'deviceName': _PC_NAME,
        'daemonConnection': 'connected',
        'lastSeenAt': offered['lastSeenAt'],
        'assignment': assignment,
    }
    assert offered == held

    assert (await start_task(person, given))['body'] == {'granted': True}
    granted = await _detail(person, project, world, run_id)

    async with isolated_db() as db:
        launch = (await db.scalars(select(dispatch_model.Launch.id))).one()
    assert granted == held | {
        'attempt': attempt | {'status': 'running', 'version': 3},
        'launchId': str(launch),
        'cleanupDeniedReason': '멈추려면 「실행 중단」을 누르세요.',
    }


async def test_the_wait_reason_follows_the_requesters_pc(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Show others the connection of the requester's PC and nothing else of it."""
    world = await queued_world(person, project)
    [run_id] = await _runs(isolated_db)
    viewer = await issue_session_headers(isolated_db, await _member(isolated_db, 'viewer@example.org', project))

    async def shown() -> tuple[str | None, str, str | None]:
        response = await _read(person, project, world.round_id, run_id, headers=viewer)
        assert response.status_code == 200, response.text
        detail = response.json()['detail']
        assert response.json()['rounds'][0]['myProfiles'] == {'tc': None, 'review': None}
        attempt = detail['attempt']
        # Only a check of the provider names it: the one of the TC profile, not of the review's.
        assert attempt.get('waitProvider', 'absent') == (
            'claude' if attempt.get('waitReason') == 'not_ready' else 'absent'
        )
        return attempt.get('waitReason'), detail['daemonConnection'], detail.get('deviceName')

    assert await shown() == (None, 'none', None)
    async with isolated_db.begin() as db:
        await db.execute(update(run_model.Job).values(wait_reason='person_limit'))
    assert await shown() == ('person_limit', 'none', None)
    async with isolated_db.begin() as db:
        await db.execute(update(run_model.Job).values(wait_reason='not_ready'))
    assert await shown() == ('not_ready', 'none', None)
    [[listed]] = [
        case['attempts'] for case in (await _read(person, project, world.round_id)).json()['rounds'][0]['cases']
    ]
    assert (listed['waitReason'], listed['waitProvider']) == ('not_ready', 'claude')
    person.clock[0] += timedelta(seconds=90)
    assert await shown() == ('connection', 'none', None)

    person.clock[0] -= timedelta(seconds=90)
    await claim_work(person)
    assert await shown() == (None, 'connected', _PC_NAME)
    person.clock[0] += timedelta(seconds=45)
    assert await shown() == ('connection', 'unconfirmed', _PC_NAME)
    person.clock[0] += timedelta(seconds=45)
    assert await shown() == ('connection', 'offline', _PC_NAME)


async def test_an_offer_taken_back_names_no_pc(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """Queue the run again as if it had never been given out."""
    world = await queued_world(person, project)
    [run_id] = await _runs(isolated_db)
    await claim_work(person)

    await (await disconnect_pc(person, project, administrator))()
    detail = await _detail(person, project, world, run_id)

    assert detail['attempt']['waitReason'] == 'connection'
    assert (detail['deviceName'], detail['daemonConnection'], detail['lastSeenAt']) == (None, 'none', None)
    assert 'assignment' not in detail


async def test_a_new_sign_in_keeps_when_the_pc_was_last_heard(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """A PC that signed in again and has not spoken yet was still last heard before that."""
    world, given = await given_offer(person, project)
    [run_id] = await _runs(isolated_db)
    assert (await start_task(person, given))['body'] == {'granted': True}
    heard = (await _detail(person, project, world, run_id))['lastSeenAt']
    owner = Owner(person.client, isolated_db, person.owner_id, person.clock)
    owner.headers = person.headers
    async with isolated_db() as db:
        instance = str((await db.scalars(select(Instance.instance_id))).one())
    pc = Pc(person.device_id, person.token, person.generation, instance, str(person.owner_id), '')

    person.clock[0] += timedelta(seconds=5)
    resumed = await owner.exchange(await owner.approve(pc.device_id, 'resume', resumes=pc))
    detail = await _detail(person, project, world, run_id)

    assert resumed.epoch == pc.epoch
    assert detail['attempt']['status'] == 'running'
    assert (detail['daemonConnection'], detail['lastSeenAt']) == ('unconfirmed', heard)
    person.clock[0] += timedelta(seconds=60)
    detail = await _detail(person, project, world, run_id)
    assert (detail['daemonConnection'], detail['lastSeenAt']) == ('reconnect_required', heard)


async def test_each_cause_ends_a_run_the_same_way_on_both_screens(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Name the person and their words only when a person ended it, and follow no PC afterwards."""
    world, given = await given_offer(person, project)
    [run_id] = await _runs(isolated_db)
    assert (await start_task(person, given))['body'] == {'granted': True}
    assert (await send_control(person, 'tasks.result', ended_report(given)))['ok'] is True
    # Causes of work that may have started come first, while the launch is still there.
    for cause, not_started, by_person in sorted(DISPATCH['abort_causes'], key=operator.itemgetter(1)):
        words = 'Stopped by hand' if cause in ('human_stop', 'cleanup') else None
        async with isolated_db.begin() as db:
            await db.execute(
                update(run_model.Closure).values(
                    cause=cause,
                    actor_id=person.owner_id if by_person else None,
                    reason=words,
                    preserved_count=0 if cause == 'cleanup' else None,
                )
            )
            if not_started:
                await db.execute(delete(dispatch_model.Launch))

        detail = await _detail(person, project, world, run_id)

        assert detail['attempt']['abortCause'] == detail['abortCause'] == cause
        assert (detail['abortActor'], detail['abortReason']) == ('member@example.org' if by_person else None, words)
        assert (detail['launchId'] is None) is not_started, cause
        assert (detail['attempt']['status'], detail['attempt']['verdict']) == ('aborted', None)
        assert (detail['deviceName'], detail['daemonConnection'], detail['lastSeenAt']) == (_PC_NAME, 'none', None)
        assert datetime.fromisoformat(detail['endedAt']) == person.clock[0]


async def test_what_the_pc_said_and_was_sent_is_not_shown(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Keep the PC's own words and the specification out of both screens."""
    world, given = await given_offer(person, project)
    [run_id] = await _runs(isolated_db)
    secret = 'spawn failed with token=sk-live-4f9a'
    assert (await start_task(person, given))['body'] == {'granted': True}
    assert (await send_control(person, 'tasks.result', ended_report(given, reason=secret)))['ok'] is True
    async with isolated_db() as db:
        job = (await db.scalars(select(run_model.Job))).one()

    for response in (
        await _read(person, project, world.round_id),
        await _read(person, project, world.round_id, run_id),
    ):
        assert response.status_code == 200, response.text
        sent = response.text
        assert 'sk-live-4f9a' not in sent
        assert job.spec_fingerprint not in sent
        # The specification carries the step bodies, which neither screen shows.
        assert 'The form is shown.' in json.dumps(job.spec)
        assert 'The form is shown.' not in sent


async def test_only_a_run_of_this_round_in_a_project_the_reader_sees(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Answer any other run and any other reader as if there were nothing."""
    world = await queued_world(person, project)
    [run_id] = await _runs(isolated_db)
    other = await person.client.post(
        f'{API}/projects/{project}/rounds',
        headers=person.headers | {'Idempotency-Key': 'other-round'},
        json={'sutVersion': 'v1', 'sutUrls': {'web': 'https://sut.example'}, 'tcIds': [str(world.cases[0])]},
    )
    assert other.status_code == 201, other.text
    outsider = await issue_session_headers(isolated_db, await _member(isolated_db, 'outsider@example.org', None))

    for response in (
        await _read(person, project, other.json()['roundId'], run_id),
        await _read(person, project, world.round_id, str(uuid4())),
        await _read(person, project, world.round_id, run_id, headers=outsider),
    ):
        assert_contract_error(response, 404, 'NOT_FOUND')
    for params in (
        {'screen': 'S7', 'roundId': world.round_id},
        {'screen': 'S7', 'runId': run_id},
        {'screen': 'S6', 'roundId': world.round_id, 'runId': run_id},
        {'screen': 'S4', 'runId': run_id},
        {'screen': 'S7', 'roundId': world.round_id, 'runId': run_id, 'search': 'a'},
    ):
        response = await person.client.get(
            f'{API}/projects/{project}/execution-view', params=params, headers=person.headers
        )
        assert response.status_code == 422, (params, response.text)


@contextmanager
def _statements(isolated_db: Factory) -> Generator[list[str]]:
    engine = isolated_db.kw['bind'].engine
    sent: list[str] = []

    def record(_connection: object, _cursor: object, statement: str, *_rest: object) -> None:
        if statement.lstrip().startswith('SELECT'):
            sent.append(statement)

    event.listen(engine, 'before_cursor_execute', record)
    try:
        yield sent
    finally:
        event.remove(engine, 'before_cursor_execute', record)


async def _more_cases(isolated_db: Factory, project: UUID, owner: UUID) -> list[UUID]:
    content = test_cases.CaseContent('More', 'Sign in', False, (test_cases.Step('Open', ''),), ())
    async with isolated_db.begin() as db:
        return [(await test_cases.create_case(db, project, content, actor_id=owner)).id for _ in range(2)]


async def test_more_attempts_take_no_more_queries(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Read every attempt, its result and every requester's PC at once."""
    # One run with a result, and one still waiting for the requester's PC.
    world = await queued_world(person, project, 2)
    [given] = await claim_work(person)
    await start_task(person, given)
    assert (await send_control(person, 'tasks.result', ran_report(given)))['ok'] is True
    run_id = given['attempt_id']

    async def count() -> tuple[int, int]:
        with _statements(isolated_db) as listed:
            assert (await _read(person, project, world.round_id)).status_code == 200
        with _statements(isolated_db) as selected:
            assert (await _read(person, project, world.round_id, run_id)).status_code == 200
        return len(listed), len(selected)

    one = await count()
    assert all(one)

    # Two more cases, and a second person whose PC the screens also follow.
    member = await _member(isolated_db, 'second@example.org', project)
    other = await with_pc(person.client, isolated_db, member, person.clock, token='second-device-token')
    await other.connect()
    async with isolated_db.begin() as db:
        profiles = {
            letter: await set_builtin(db, member, kind, letter)
            for letter, kind in (('A', 'tc_default'), ('B', 'review_default'))
        }
    added = await person.client.post(
        f'{API}/rounds/{world.round_id}/cases',
        headers=person.headers | {'Idempotency-Key': 'more-cases'},
        json={'tcIds': [str(tc) for tc in await _more_cases(isolated_db, project, person.owner_id)]},
    )
    assert added.status_code == 200, added.text
    theirs = World(other, project, world.round_id, [], profiles, world.tool_id, {}, {'A': 1, 'B': 1})
    theirs.cases = [UUID(tc) for tc in added.json()['added']]
    response = await theirs.send([theirs.item(number) for number in range(len(theirs.cases))], key='theirs')
    assert [item['state'] for item in response.json()['items']] == ['accepted'] * 2, response.text

    assert await count() == one
    cases = (await _read(person, project, world.round_id)).json()['rounds'][0]['cases']
    assert sorted(item['requesterName'] for case in cases for item in case['attempts']) == [
        'member@example.org',
        'member@example.org',
        'second@example.org',
        'second@example.org',
    ]


@pytest.mark.parametrize(('status', 'observed', 'observation', 'reason'), DISPATCH['step_texts'])
async def test_the_one_text_of_a_step_is_shown_on_one_side(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    status: str,
    observed: str,
    observation: str | None,
    reason: str | None,
) -> None:
    """Say what was seen, or for a step that was not run why not, and never both."""
    world, given = await given_offer(person, project)
    [run_id] = await _runs(isolated_db)
    await start_task(person, given)
    output = output_body(step_body('1', status, observed=observed), step_body('2'))
    assert (await send_control(person, 'tasks.result', ran_report(given, output=output)))['ok'] is True

    step = (await _detail(person, project, world, run_id))['steps'][0]

    said = {name: step[name] for name in ('observation', 'reason') if name in step}
    expected = {'observation': observation, 'reason': reason}
    assert said == {name: text for name, text in expected.items() if text is not None}


@pytest.mark.parametrize(('status', 'received', 'outcomes', 'files', 'expected'), DISPATCH['result_views'])
async def test_a_run_shows_of_its_result_what_the_table_says(  # ruff:ignore[complex-structure]
    person: Person,
    project: UUID,
    isolated_db: Factory,
    status: str,
    received: str,
    outcomes: list[str],
    files: list[list[str]],
    expected: dict[str, Any],
) -> None:
    """Show the steps as soon as a result is taken, and the verdict only once it is recorded."""
    world, run_id = await _run_of(person, project, isolated_db, len(outcomes) or 2)
    listed: dict[str, str] = {}
    step_ids: dict[str, str] = {}
    if status != 'waiting':
        [given] = await claim_work(person)
        assert (await start_task(person, given))['body'] == {'granted': True}
    if received == 'not_started':
        assert (await send_control(person, 'tasks.result', ended_report(given)))['ok'] is True
    elif received == 'invalid':
        assert (await send_control(person, 'tasks.result', ran_report(given, output={})))['ok'] is True
    elif received == 'valid':
        spec_steps = given['job_spec']['input']['steps']
        steps = []
        for step, outcome, states in zip(spec_steps, outcomes, files, strict=True):
            selected = []
            for slot, state in zip(step['artifact_ids'], states, strict=False):
                if state == 'unused':
                    continue
                listed[slot] = state
                step_ids[slot] = step['step_id']
                selected.append(slot)
            steps.append(step_body(step['step_id'], outcome, artifact_ids=selected))
        assert (await send_control(person, 'tasks.result', ran_report(given, output=output_body(*steps))))['ok'] is True
        # Files are not received yet, so their states and the end that follows them are written as they will be.
        async with isolated_db.begin() as db:
            for artifact_id, state in listed.items():
                values = {'state': state}
                if state == 'registered':
                    values['size'] = 1
                elif state in ('quarantined', 'missing'):
                    values['reason'] = 'file_missing'
                await db.execute(
                    update(result_model.Artifact)
                    .where(result_model.Artifact.artifact_id == artifact_id)
                    .values(**values)
                )
                if state == 'registered':
                    evidence_id = uuid4()
                    db.add(
                        result_model.Evidence(
                            id=evidence_id,
                            run_id=UUID(run_id),
                            step_id=step_ids[artifact_id],
                            artifact_id=artifact_id,
                            object_key=f'evidence/{run_id}/{evidence_id}',
                            bytes=12,
                            sha256=hashlib.sha256(b'evidence').digest(),
                            registered_at=person.clock[0],
                        )
                    )
            if listed and status == 'recorded':
                await db.execute(
                    update(run_model.Run).values(
                        status='recorded', verdict='PASS', reason='done', ended_at=person.clock[0]
                    )
                )
            if listed and status == 'aborted':
                await db.execute(update(run_model.Run).values(status='aborted', ended_at=person.clock[0]))
                db.add(run_model.Closure(run_id=UUID(run_id), at=person.clock[0], cause='model_mismatch'))

    detail = await _detail(person, project, world, run_id)

    attempt = detail['attempt']
    assert attempt['status'] == status
    with_outcome = [step.get('outcome') for step in detail['steps']]
    assert {
        'stepDone': attempt['stepDone'],
        'pendingEvidence': detail['pendingEvidence'],
        'observations': len(detail['observations']),
        'steps': any(with_outcome),
        'verdict': attempt['verdict'] is not None,
    } == {name: expected[name] for name in ('stepDone', 'pendingEvidence', 'observations', 'steps', 'verdict')}
    assert ('verdictReason' in detail) is expected['verdict']
    if expected['steps']:
        assert with_outcome == outcomes
        assert [step['quarantinedCount'] for step in detail['steps']] == expected['quarantinedCount']
        assert [step['missingCount'] for step in detail['steps']] == expected['missingCount']
        paths = {entry['artifact_id']: entry['path'] for entry in given['job_spec']['artifacts']}
        assert [[item['name'] for item in step['evidence']] for step in detail['steps']] == [
            [
                paths[slot].rsplit('/', 1)[-1]
                for slot, state in zip(step['artifact_ids'], states, strict=False)
                if state == 'registered'
            ]
            for step, states in zip(given['job_spec']['input']['steps'], files, strict=True)
        ]
        for step in detail['steps']:
            for item in step['evidence']:
                assert set(item) == {'evidenceId', 'name', 'mediaType', 'registeredAt', 'bytes', 'sha256'}
                assert item['bytes'] == 12
                assert item['sha256'] == hashlib.sha256(b'evidence').hexdigest()
                assert datetime.fromisoformat(item['registeredAt']) == person.clock[0]
                assert item['mediaType'] == ('image/png' if item['name'].endswith('.png') else 'text/plain')
    else:
        assert all(
            set(step) == {'stepId', 'position', 'title', 'evidence'} and step['evidence'] == []
            for step in detail['steps']
        )


async def test_a_recorded_run_shows_its_verdict_steps_and_observed_model(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Follow the PC's wait and start, then show what the agent wrote and none of its evidence complaints."""
    world, given = await given_offer(person, project)
    [run_id] = await _runs(isolated_db)
    await send_control(
        person, 'tasks.progress', progress_report(given, 2, state='waiting', wait_reason='provider_full')
    )
    assert (await _detail(person, project, world, run_id))['attempt']['waitReason'] == 'slot'

    await start_task(person, given)
    await send_control(person, 'tasks.progress', progress_report(given, 3))
    running = await _detail(person, project, world, run_id)
    assert running['attempt']['startedAt'] == '2026-12-23T01:00:30Z'
    assert 'waitReason' not in running['attempt']
    output = output_body(
        step_body('1', evidence_kinds=['presence']),
        step_body('2', 'failed'),
        verdict='FAIL',
        summary='The second step differs.',
        evidence_issues=['the response was not kept'],
    )
    await send_control(person, 'tasks.result', ran_report(given, output=output))

    detail = await _detail(person, project, world, run_id)

    attempt = detail['attempt']
    assert (attempt['status'], attempt['verdict'], attempt['stepDone']) == ('recorded', 'FAIL', 2)
    assert detail['verdictReason'] == 'The second step differs.'
    kept = {'criteriaVersion': 1, 'quarantinedCount': 0, 'missingCount': 0, 'evidence': []}
    assert detail['steps'] == [
        {'stepId': '1', 'position': 1, 'title': 'Open', 'outcome': 'passed', 'observation': 'seen 1'}
        | {'evidenceKinds': ['presence']}
        | kept,
        {'stepId': '2', 'position': 2, 'title': 'Leave', 'outcome': 'failed', 'observation': 'seen 2'}
        | {'evidenceKinds': []}
        | kept,
    ]
    assert detail['observations'] == [
        {
            'launchId': detail['launchId'],
            'provider': 'claude',
            'cliVersion': 'mock',
            'appliedRevision': 1,
            'observedModel': 'mock-exec',
            'source': 'provider_event',
        }
    ]
    for response in (
        await _read(person, project, world.round_id),
        await _read(person, project, world.round_id, run_id),
    ):
        assert 'the response was not kept' not in response.text


async def test_exit_unconfirmed_follows_only_the_connection_without_raising_the_run(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Show the same exit state on both screens from a cut connection, without a run version or signal."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    stopped = await stop_run(person.client, person.headers, run_id, 1, reason='연결 확인', key='conn-stop')
    assert stopped.status_code == 202, stopped.text
    assert stopped.json() == {
        'runId': run_id,
        'phase': 'requested',
        'exitUnconfirmed': False,
        'pendingEvidence': None,
    }
    async with isolated_db() as db:
        version = await db.scalar(select(run_model.Run.version))
        round_version = await db.scalar(select(Round.version).limit(1))
    signals = await project_signals(isolated_db)

    person.clock[0] += timedelta(seconds=45)
    stale = await _detail(person, project, world, run_id)

    assert stale['daemonConnection'] == 'unconfirmed'
    assert stale['exitUnconfirmed'] is False
    assert stale['attempt']['stop']['exitUnconfirmed'] is False
    assert 'exitUnconfirmed' not in stale['attempt']

    person.clock[0] += timedelta(seconds=45)
    cut = await _detail(person, project, world, run_id)

    assert cut['daemonConnection'] == 'offline'
    assert cut['exitUnconfirmed'] is True
    assert cut['attempt']['exitUnconfirmed'] is True
    assert cut['attempt']['stop'] == {
        'runId': run_id,
        'phase': 'delivery_pending',
        'exitUnconfirmed': True,
        'pendingEvidence': None,
    }
    async with isolated_db() as db:
        assert await db.scalar(select(run_model.Run.version)) == version
        assert await db.scalar(select(Round.version).limit(1)) == round_version
    assert await project_signals(isolated_db) == signals


async def test_exit_unconfirmed_from_the_report_is_shared_and_late_confirmation_clears_it(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Keep the report, the stop view and the detail equal until the confirmed end has no verdict."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    assert (
        await stop_run(person.client, person.headers, run_id, 1, reason='보고 뒤 확인', key='report-stop')
    ).status_code == 202

    assert (
        await send_control(person, 'tasks.result', unconfirmed_report(given, state='canceled', reason='cancel', seq=5))
    )['ok'] is True
    running = await _detail(person, project, world, run_id)

    assert running['attempt']['status'] == 'running'
    assert running['attempt']['exitUnconfirmed'] is True
    assert running['exitUnconfirmed'] is True
    assert running['attempt']['stop'] == {
        'runId': run_id,
        'phase': 'terminating',
        'exitUnconfirmed': True,
        'pendingEvidence': 0,
    }
    assert running['pendingEvidence'] == 0
    assert running['evidenceRecovery'] == 'idle'
    assert running['observations'] == [
        {
            'launchId': running['launchId'],
            'provider': 'claude',
            'cliVersion': 'mock',
            'appliedRevision': 1,
            'observedModel': None,
            'source': 'unknown',
        }
    ]
    assert all('outcome' not in step for step in running['steps'])

    answer = await send_control(
        person,
        'tasks.reconcile',
        {
            'held_task_ids': [],
            'held': [],
            'termination_updates': [late_confirmation(given, 5, observed_at='2026-12-23T01:00:59.000Z')],
        },
    )
    assert answer['ok'] is True, answer

    ended = await _detail(person, project, world, run_id)

    assert ended['attempt']['status'] == 'aborted'
    assert ended['attempt']['abortCause'] == 'human_stop'
    assert ended['attempt']['verdict'] is None
    assert 'exitUnconfirmed' not in ended['attempt']
    assert ended['attempt']['stop'] == {
        'runId': run_id,
        'phase': 'aborted',
        'exitUnconfirmed': False,
        'pendingEvidence': 0,
    }
    assert ended['exitUnconfirmed'] is False
    assert ended['pendingEvidence'] == 0
    assert ended['evidenceRecovery'] == 'idle'
    assert 'verdictReason' not in ended


async def test_evidence_recovery_follows_the_pc_and_unsettled_files(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Show recovery only while a new session is connected or unknown while it is cut."""
    world, given = await granted_run(person, project)
    run_id = given['attempt_id']
    artifact_id = given['job_spec']['input']['steps'][0]['artifact_ids'][0]
    assert (await send_control(person, 'tasks.result', result_with(given, [artifact_id])))['ok'] is True
    before = await _detail(person, project, world, run_id)
    assert before['evidenceRecovery'] == 'idle'
    assert before['pendingEvidence'] == 1

    person.clock[0] += timedelta(seconds=5)
    await person.hello()
    rejoined = await _detail(person, project, world, run_id)

    assert rejoined['daemonConnection'] == 'connected'
    assert rejoined['pendingEvidence'] == 1
    assert rejoined['evidenceRecovery'] == 'in_progress'

    person.clock[0] += timedelta(seconds=200)
    offline = await _detail(person, project, world, run_id)

    assert offline['daemonConnection'] == 'offline'
    assert offline['evidenceRecovery'] == 'unknown'

    person.clock[0] += timedelta(seconds=1)
    await person.report(observed_at=person.clock[0])
    restored = await _detail(person, project, world, run_id)

    assert restored['daemonConnection'] == 'connected'
    assert restored['evidenceRecovery'] == 'in_progress'

    failed = await send_control(
        person,
        'artifacts.fail',
        task_key(given) | {'artifact_id': artifact_id, 'reason': 'not_created'},
    )
    assert failed['ok'] is True, failed
    settled = await _detail(person, project, world, run_id)

    assert settled['evidenceRecovery'] == 'idle'
    assert settled['pendingEvidence'] == 0
