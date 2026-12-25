"""The header chip's totals and job list, and the one signal of every change to what they show."""

import asyncio
import operator

from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import delete, event, select, text, update

from backend.app.catalog.service import projects, test_cases
from backend.app.console.crud import changes as changes_crud
from backend.app.console.model.changes import Change
from backend.app.console.model.workload import WorkloadHead
from backend.app.console.service import workload as console_workload
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import RoundCase
from backend.app.proposal.model.proposals import Proposal
from backend.app.proposal.service import decisions
from backend.app.user.model import Account, AccountPermission, AccountProject, AccountRole, DaemonOwner
from backend.app.user.service import accounts
from tests.support.console_accounts import API, assert_contract_error, issue_session_headers
from tests.support.console_actions import cancel_run, clean_up_run, stop_run
from tests.support.console_execution import (
    accept_runs,
    build_world,
    claim_work,
    deny_permission,
    disable_account,
    disconnect_pc,
    in_another_project,
    other_member,
    queued_world,
    remove_from_project,
    replace_pc,
    send_control,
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
from tests.support.contract_tables import WORKLOAD
from tests.support.daemon_person import login_expired
from tests.support.evidence_uploads import (
    begin_upload,
    declared_files,
    file_data,
    finish_upload,
    put_chunks,
    result_with,
)
from tests.support.execution_reports import (
    ended_report,
    given_offer,
    progress_report,
    ran_report,
    start_task,
    unconfirmed_report,
)
from tests.support.project_locks import until_blocked_by

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine
    from datetime import datetime

    import httpx

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from backend.app.console.domain.workload import Cause
    from tests.support.daemon_person import Edit, Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_SHOWN = Draft202012Validator({'$defs': WORKLOAD['$defs'], '$ref': '#/$defs/Workload'}, format_checker=FormatChecker())
# Reviews are not queued yet, so the rows of review work have nothing to store.
_TC_ROWS = [row for row in WORKLOAD['workload_jobs'] if row[1] == 'tc']
# A job the table names twice is stored once, with an earlier offer that joins would count again.
_JOBS = {row[0]: row for row in _TC_ROWS}
_PHASES = (
    'queued',
    'offered',
    'reserved',
    'starting',
    'executing',
    'stopping',
    'finishing',
    'exit_unconfirmed',
    'recorded',
    'aborted',
)
_REVIEWS = [row for row in WORKLOAD['workload_jobs'] if row[1] != 'tc']


@pytest.fixture(autouse=True)
def _page_signing(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """The borrowed app was assembled without the key that signs page keys."""
    signing = replace(app.state.audit_cursor_settings, cursor_key=b'synthetic-page-key')
    monkeypatch.setattr(app.state, 'audit_cursor_settings', signing)


async def _request(person: Person, headers: dict[str, str], /, **params: str) -> httpx.Response:
    return await person.client.get(f'{API}/me/workload', params=params, headers=headers)


async def _workload(person: Person, **params: str) -> dict[str, Any]:
    response = await _request(person, person.headers, **params)
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'no-store'
    _SHOWN.validate(response.json())
    return response.json()


async def _listed(person: Person) -> list[tuple[str, str]]:
    body = await _workload(person, view='jobs')
    return [(item['state'], item['phase']) for item in body['items']]


async def _signals(isolated_db: Factory, owner: UUID) -> list[tuple[int, int, str | None]]:
    query = (
        select(Change.seq, Change.version, Change.impact)
        .where(Change.scope == 'self', Change.id == owner, Change.type == 'workload.changed')
        .order_by(Change.seq)
    )
    async with isolated_db() as db:
        return [(seq, version, impact) for seq, version, impact in await db.execute(query)]


async def _head(isolated_db: Factory, owner: UUID) -> tuple[int, int]:
    async with isolated_db() as db:
        row = await db.get(WorkloadHead, owner)
        return (0, 0) if row is None else (row.version, row.order_revision)


async def _one_signal[T](person: Person, isolated_db: Factory, impact: str, sending: Awaitable[T]) -> T:
    """What is sent leaves exactly one signal, at the version the list then reports."""
    before = await _signals(isolated_db, person.owner_id)
    _, order = await _head(isolated_db, person.owner_id)
    answer = await sending
    [(seq, version, kind)] = (await _signals(isolated_db, person.owner_id))[len(before) :]
    assert (version, kind) == (seq, impact)
    head, reordered = await _head(isolated_db, person.owner_id)
    assert head == seq
    # A change of only the details leaves the issued page keys as they are.
    assert impact == 'summary' or reordered == order
    assert (await _workload(person))['version'] == seq
    return answer


async def _no_signal[T](person: Person, isolated_db: Factory, sending: Awaitable[T]) -> T:
    before = await _signals(isolated_db, person.owner_id), await _head(isolated_db, person.owner_id)
    answer = await sending
    assert (await _signals(isolated_db, person.owner_id), await _head(isolated_db, person.owner_id)) == before
    return answer


def _observed(used: int, total: int, **providers: tuple[int, int] | None) -> Edit:
    """Report this capacity; a provider left out reports none of its own."""
    names = {'claude': 'claude_code', 'codex': 'codex'}

    def edit(body: dict[str, Any]) -> None:
        body['capacity'] = {
            'pc': {'used': used, 'limit': total},
            'providers': [
                {'provider': names[name], 'used': use[0], 'limit': use[1]}
                for name, use in providers.items()
                if use is not None
            ],
        }

    return edit


def _offer(job_id: UUID, person: Person, no: int, **changes: Any) -> dispatch_model.Assignment:
    return dispatch_model.Assignment(
        job_id=job_id,
        no=no,
        device_id=person.device_id,
        generation=person.generation,
        device_name='Desk',
        os='macos',
        arch='arm64',
        profile_id=uuid4(),
        revision=1,
        provider='claude',
        requested_model='mock-exec',
        **changes,
    )


async def _place(
    isolated_db: Factory,
    person: Person,
    run_id: UUID,
    phase: str,
    *,
    returned: int = 0,
    since: datetime | None = None,
) -> None:
    """Store what makes an accepted run read as this phase.

    ``returned`` earlier offers of the job were taken back, and ``since`` is when it was queued or allowed to start.
    """
    now = since or person.clock[0]
    async with isolated_db.begin() as db:
        job = (await db.scalars(select(run_model.Job).where(run_model.Job.run_id == run_id))).one()
        run = await db.get_one(run_model.Run, run_id)
        db.add_all(_offer(job.id, person, no, closed_at=now, closed_by='server') for no in range(1, returned + 1))
        if since is not None:
            job.queued_at = since
        if phase == 'queued':
            return
        if phase in {'recorded', 'aborted'}:
            run.status, run.ended_at, job.state = phase, now, 'terminal'
            return
        no = returned + 1
        db.add(_offer(job.id, person, no, daemon_state='start_pending' if phase == 'reserved' else None))
        if phase in {'offered', 'reserved'}:
            job.state = 'assigned'
            return
        await db.flush()
        run.status = 'running'
        # An end report leaves the job terminal while the run stays open for its files or its exit.
        job.state = 'terminal' if phase in {'finishing', 'exit_unconfirmed'} else 'running'
        exit_state = {'finishing': 'confirmed', 'exit_unconfirmed': 'unconfirmed'}.get(phase)
        db.add(
            dispatch_model.Launch(
                id=uuid4(),
                job_id=job.id,
                assignment_no=no,
                approved_at=now,
                started_at=None if phase == 'starting' else now,
                exit_state=exit_state,
                exit_confirmed_at=now if exit_state == 'confirmed' else None,
            )
        )
        if phase == 'stopping':
            db.add(run_model.Stop(run_id=run_id, actor_id=person.owner_id, requested_at=now))


async def _table_jobs(person: Person, project: UUID, isolated_db: Factory) -> tuple[dict[str, UUID], dict[int, UUID]]:
    """Store the table's TC jobs: its projects by letter and its runs by job number.

    ``a`` is the person who reads the list and ``b`` another member of the first project.
    """
    other, seen = await other_member(person, project, isolated_db)
    rows = {
        name: sorted((row for row in _JOBS.values() if row[4] == name), key=operator.itemgetter(2)) for name in 'PQR'
    }
    first = await build_world(person, project, case_count=len(rows['P']))
    worlds = {'P': first}
    for name, key in (('Q', 'QB'), ('R', 'QC')):
        worlds[name] = await in_another_project(person, first, key=key, case_count=len(rows[name]))
    runs: dict[int, UUID] = {}
    for name, world in worlds.items():
        own = sum(row[2] == 'a' for row in rows[name])
        await accept_runs(world, own)
        for number in range(own, len(rows[name])):
            response = await other.client.post(
                f'{API}/rounds/{world.round_id}/runs',
                json={'expectedProfiles': seen, 'items': [world.item(number)]},
                headers=other.headers | {'Idempotency-Key': str(uuid4())},
            )
            assert [item['state'] for item in response.json()['items']] == ['accepted'], response.text
        async with isolated_db() as db:
            query = select(RoundCase.tc_id, run_model.Run.id).join(run_model.Run, run_model.Run.case_id == RoundCase.id)
            found = {row.tc_id: row.id for row in await db.execute(query)}
        runs |= {row[0]: found[world.cases[number]] for number, row in enumerate(rows[name])}
    for number, run_id in runs.items():
        again = sum(row[0] == number for row in _TC_ROWS) - 1
        await _place(isolated_db, person, run_id, _JOBS[number][5], returned=again)
    return {name: world.project_id for name, world in worlds.items()}, runs


@pytest.mark.parametrize(
    ('allowed', 'connection', 'used_total', 'running', 'waiting', 'slots'), WORKLOAD['workload_counts']
)
async def test_the_list_holds_the_persons_own_open_work_in_readable_projects(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    allowed: list[str],
    connection: str,
    used_total: list[int],
    running: int,
    waiting: int,
    slots: list[int] | None,
) -> None:
    """Count the table's jobs by requester, readable project and phase."""
    project_ids, runs = await _table_jobs(person, project, isolated_db)
    async with person.sessions.begin() as db:
        await db.execute(
            delete(AccountProject).where(
                AccountProject.account_id == person.owner_id,
                AccountProject.project_id.not_in([project_ids[name] for name in allowed]),
            )
        )
    await person.report(_observed(*used_total))
    if connection == 'offline':
        person.clock[0] += timedelta(seconds=90)

    body = await _workload(person, view='jobs')

    shown = {row[0]: row for row in _JOBS.values() if row[4] in allowed and row[6] != 'hidden'}
    # Each job is listed once, however many rows the table or its offers have for it.
    assert len(body['items']) == len(shown)
    assert {UUID(item['runId']): item['state'] for item in body['items']} == {
        runs[number]: row[6] for number, row in shown.items()
    }
    # A silent PC leaves the exit of everything it runs unconfirmed, so the phases are those of a connected one.
    if connection == 'connected':
        assert {UUID(item['runId']): item['phase'] for item in body['items']} == {
            runs[number]: row[5] for number, row in shown.items()
        }
    reviews = [row[6] for row in _REVIEWS if row[4] in allowed]
    assert body['running'] == running - reviews.count('running')
    assert body['waiting'] == waiting - reviews.count('waiting')
    assert body['waitingReview'] == 0
    assert body['connection'] == connection
    assert (body['slots'] and [body['slots']['used'], body['slots']['total']]) == slots


async def test_nothing_is_counted_for_someone_who_may_not_read_qa_work(person: Person, project: UUID) -> None:
    """Answer with empty totals instead of the work."""
    await queued_world(person, project)
    async with person.sessions.begin() as db:
        db.add(AccountPermission(account_id=person.owner_id, code='console.qa.read', effect='deny'))

    body = await _workload(person, view='jobs')

    assert (body['running'], body['waiting'], body['items']) == (0, 0, [])


@pytest.mark.parametrize(('query', 'valid'), WORKLOAD['query_cases'])
async def test_the_query_names_only_a_view_and_a_page_of_the_jobs(
    person: Person, query: dict[str, str], *, valid: bool
) -> None:
    """Refuse an owner, project or device that the client names."""
    response = await _request(person, person.headers, **query)

    # A well-formed page key that this server did not issue is refused like any other broken one.
    if valid and 'pageAfter' not in query:
        assert response.status_code == 200, response.text
    else:
        assert_contract_error(response, 422, 'INVALID_PAYLOAD')


@pytest.mark.parametrize('ending', ['stop', 'files', 'stop before files', 'unknown'])
async def test_each_step_of_a_run_is_signalled_once_at_the_listed_version(
    person: Person, project: UUID, isolated_db: Factory, ending: str
) -> None:
    """Follow one run from acceptance to its end; repeated reports signal nothing."""
    world = await build_world(person, project)

    def control(op: str, body: dict[str, Any]) -> Awaitable[dict[str, Any]]:
        return send_control(person, op, body)

    await _one_signal(person, isolated_db, 'summary', accept_runs(world))
    assert await _listed(person) == [('waiting', 'queued')]
    [given] = await _one_signal(person, isolated_db, 'detail', claim_work(person))
    assert await _listed(person) == [('waiting', 'offered')]
    held = progress_report(given, 2, state='start_pending')
    _, order = await _head(isolated_db, person.owner_id)
    assert (await _one_signal(person, isolated_db, 'summary', control('tasks.progress', held)))['ok'] is True
    assert await _listed(person) == [('waiting', 'reserved')]
    assert (await _workload(person))['reserved'] == 1
    assert (await _head(isolated_db, person.owner_id))[1] == order
    explained = control('tasks.progress', progress_report(given, 3, state='waiting', wait_reason='pc_full'))
    assert (await _one_signal(person, isolated_db, 'detail', explained))['ok'] is True
    assert (await _no_signal(person, isolated_db, control('tasks.progress', held)))['ok'] is True

    started = await _one_signal(person, isolated_db, 'summary', start_task(person, given, request_id='start'))
    assert started['body'] == {'granted': True}
    assert await _listed(person) == [('running', 'starting')]
    again = await _no_signal(person, isolated_db, start_task(person, given, request_id='start'))
    assert again['body'] == {'granted': True}
    running = control('tasks.progress', progress_report(given, 4))
    assert (await _one_signal(person, isolated_db, 'detail', running))['ok'] is True
    assert await _listed(person) == [('running', 'executing')]

    if ending == 'stop':
        stopping = stop_run(person.client, person.headers, given['attempt_id'])
        assert (await _one_signal(person, isolated_db, 'detail', stopping)).status_code == 202
        assert await _listed(person) == [('running', 'stopping')]
        ended = control('tasks.result', ran_report(given))
        assert (await _one_signal(person, isolated_db, 'summary', ended))['ok'] is True
    elif ending in {'files', 'stop before files'}:
        artifact_id = declared_files(given)[0]
        reported = control('tasks.result', result_with(given, [artifact_id]))
        if ending == 'files':
            assert (await _one_signal(person, isolated_db, 'detail', reported))['ok'] is True
            assert await _listed(person) == [('running', 'finishing')]
        else:
            stopping = stop_run(person.client, person.headers, given['attempt_id'])
            assert (await _one_signal(person, isolated_db, 'detail', stopping)).status_code == 202
            # A stop goes on being said while the files of the ended process are still coming.
            assert (await _no_signal(person, isolated_db, reported))['ok'] is True
            assert await _listed(person) == [('running', 'stopping')]

        async def upload() -> None:
            data = file_data(given, artifact_id)
            assert (await begin_upload(person, given, artifact_id, data, upload_id='UP1'))['ok'] is True
            await put_chunks(person, given, artifact_id, data, upload_id='UP1')
            assert (await finish_upload(person, given, artifact_id, upload_id='UP1'))['ok'] is True

        await _one_signal(person, isolated_db, 'summary', upload())
    else:
        lost = control('tasks.result', unconfirmed_report(given))
        assert (await _one_signal(person, isolated_db, 'detail', lost))['ok'] is True
        assert await _listed(person) == [('running', 'exit_unconfirmed')]
        cleared = clean_up_run(person.client, person.headers, given['attempt_id'])
        assert (await _one_signal(person, isolated_db, 'summary', cleared)).status_code == 200
    assert await _listed(person) == []


async def _reserve(person: Person, isolated_db: Factory, given: dict[str, Any]) -> None:
    held = progress_report(given, 2, state='start_pending')
    await _one_signal(person, isolated_db, 'summary', send_control(person, 'tasks.progress', held))
    assert (await _workload(person))['reserved'] == 1


# What is left listed, and whether the order of the list changes, for each way out of being reserved. A start that is
# allowed is followed by the walk through a run.
_LEAVING = {
    'taken back at a claim': ([('waiting', 'queued')], False),
    'PC disconnected': ([('waiting', 'queued')], False),
    'PC replaced': ([('waiting', 'queued')], False),
    'PC reports nothing started': ([], True),
    'start denied': ([], True),
    'cancelled': ([], True),
}


@pytest.mark.parametrize('leaving', _LEAVING)
async def test_a_run_the_pc_no_longer_holds_is_signalled_to_the_closed_chip(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory, leaving: str
) -> None:
    """Read the totals again on every way out of the reserved count."""
    world, given = await given_offer(person, project)
    await _reserve(person, isolated_db, given)
    listed, reordered = _LEAVING[leaving]
    _, order = await _head(isolated_db, person.owner_id)

    if leaving in {'PC disconnected', 'PC replaced'}:
        commit = disconnect_pc if leaving == 'PC disconnected' else replace_pc
        await _one_signal(person, isolated_db, 'summary', (await commit(person, project, administrator))())
    elif leaving == 'PC reports nothing started':
        ended = send_control(person, 'tasks.result', ended_report(given))
        assert (await _one_signal(person, isolated_db, 'summary', ended))['ok'] is True
    elif leaving == 'cancelled':
        [(run_id, _, _)] = await world.runs()
        cancelled = cancel_run(person.client, person.headers, run_id)
        assert (await _one_signal(person, isolated_db, 'summary', cancelled)).status_code == 200
    else:
        # The person may no longer run QA work, and still reads it.
        await deny_permission(person)
        if leaving == 'start denied':
            answer = await _one_signal(person, isolated_db, 'summary', start_task(person, given))
            assert answer['body']['granted'] is False
        else:
            assert await _one_signal(person, isolated_db, 'summary', claim_work(person)) == []

    assert await _listed(person) == listed
    assert (await _workload(person))['reserved'] == 0
    assert ((await _head(isolated_db, person.owner_id))[1] != order) == reordered


async def test_disabling_the_account_signals_the_totals_of_what_its_pc_held(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """The disabled person can read nothing, so only the stored signal is seen."""
    _, given = await given_offer(person, project)
    await _reserve(person, isolated_db, given)
    before = await _signals(isolated_db, person.owner_id)

    await (await disable_account(person, project, administrator))()

    [(seq, version, impact)] = (await _signals(isolated_db, person.owner_id))[len(before) :]
    assert (version, impact) == (seq, 'summary')
    assert (await _head(isolated_db, person.owner_id))[0] == seq


async def test_taking_back_an_offer_the_pc_never_reported_changes_only_the_details(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """An offered run that returns to the queue leaves every total as it is."""
    await given_offer(person, project)
    await deny_permission(person)

    assert await _one_signal(person, isolated_db, 'detail', claim_work(person)) == []

    assert await _listed(person) == [('waiting', 'queued')]


async def test_cancelling_a_waiting_run_is_signalled_once(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Signal the work that left the list."""
    world = await queued_world(person, project)
    [(run_id, _, _)] = await world.runs()

    cancelled = cancel_run(person.client, person.headers, run_id)
    assert (await _one_signal(person, isolated_db, 'summary', cancelled)).status_code == 200

    assert await _listed(person) == []


@pytest.mark.parametrize('commit', [disconnect_pc, replace_pc, remove_from_project])
async def test_a_change_of_the_pc_or_of_access_is_signalled_once(
    person: Person,
    project: UUID,
    administrator: UUID,
    isolated_db: Factory,
    commit: Callable[[Person, UUID, UUID], Coroutine[Any, Any, Callable[[], Coroutine[Any, Any, None]]]],
) -> None:
    """Signal the totals again when the PC or the readable projects change."""
    await queued_world(person, project)
    change = await commit(person, project, administrator)

    await _one_signal(person, isolated_db, 'summary', change())


async def test_reassigning_an_administrator_signals_nothing_as_every_project_stays_readable(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """Assignments do not narrow what an administrator reads."""
    await queued_world(person, project)
    async with isolated_db.begin() as db:
        await db.execute(update(AccountRole).where(AccountRole.account_id == person.owner_id).values(role='admin'))
    change = await remove_from_project(person, project, administrator)

    await _no_signal(person, isolated_db, change())

    assert await _listed(person) == [('waiting', 'queued')]


async def test_the_pc_is_signalled_only_for_slots_that_read_differently(person: Person, isolated_db: Factory) -> None:
    """Compare each heartbeat with the slots shown before it."""
    await person.report(_observed(1, 3, claude=(1, 2), codex=(0, 1)))
    statements: list[str] = []
    engine = isolated_db.kw['bind'].engine

    def record(_connection: object, _cursor: object, statement: str, *_rest: object) -> None:
        statements.append(statement)

    async def beat_again() -> None:
        event.listen(engine, 'before_cursor_execute', record)
        try:
            await person.report(_observed(1, 3, claude=(1, 2), codex=(0, 1)))
        finally:
            event.remove(engine, 'before_cursor_execute', record)

    person.clock[0] += timedelta(seconds=15)
    await _no_signal(person, isolated_db, beat_again())
    # The same slots observed later neither read nor write what only a signal needs.
    assert statements
    assert not [sent for sent in statements if 'workload_head' in sent or 'stream_head' in sent]

    busier = person.report(_observed(2, 3, claude=(1, 2), codex=(1, 1)))
    await _one_signal(person, isolated_db, 'summary', busier)
    # The total stays, and only which subscription holds the slots differs.
    moved = person.report(_observed(2, 3, claude=(2, 2), codex=(0, 1)))
    await _one_signal(person, isolated_db, 'summary', moved)
    signed_out = person.report(_observed(2, 3, claude=(2, 2), codex=(0, 1)), login_expired('codex'))
    await _no_signal(person, isolated_db, signed_out)

    async def wait() -> dict[str, Any]:
        person.clock[0] += timedelta(seconds=61)
        return await _workload(person)

    # Time passing signals nothing, even once the observation is too old to show.
    assert (await _no_signal(person, isolated_db, wait()))['slots'] is None


async def _queued_for(person: Person, project: UUID, provider: str) -> None:
    """Queue one run whose frozen TC profile is of this provider."""
    world = await build_world(person, project)
    async with person.sessions.begin() as db:
        await accounts.update_profile(
            db, person.owner_id, world.profiles['C'], provider=provider, model='mock-exec', effort=None
        )
    world.revisions['C'] += 1
    await accept_runs(world)


@pytest.mark.parametrize(('observation', 'provider', 'reason', 'scope'), WORKLOAD['workload_slot_wait'])
async def test_waiting_for_a_slot_says_which_limit_is_reached(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    observation: dict[str, Any] | None,
    provider: str,
    reason: str | None,
    scope: str | None,
) -> None:
    """Judge the PC's and the frozen provider's limits from one observation."""
    await _queued_for(person, project, provider)
    async with isolated_db.begin() as db:
        await db.execute(update(run_model.Job).values(wait_reason=reason))
    if observation is None:
        await person.report(observed_at=person.clock[0] - timedelta(seconds=120))
    else:
        providers = {
            name: None if use is None else (use['used'], use['total'])
            for name, use in observation['byProvider'].items()
        }
        await person.report(_observed(observation['used'], observation['total'], **providers))

    [item] = (await _workload(person, view='jobs'))['items']

    assert item['waitReason'] == reason
    assert item.get('slotWait') == (None if scope is None else {'provider': provider, 'scope': scope})


@pytest.mark.parametrize('provider', ['claude', 'codex'])
async def test_waiting_for_the_pc_to_be_ready_names_the_frozen_provider(
    person: Person, project: UUID, isolated_db: Factory, provider: str
) -> None:
    """Name the provider the attempt was accepted with."""
    await _queued_for(person, project, provider)
    async with isolated_db.begin() as db:
        await db.execute(update(run_model.Job).values(wait_reason='not_ready'))

    [item] = (await _workload(person, view='jobs'))['items']

    assert item['waitProvider'] == provider


@pytest.mark.parametrize(('changed', 'status'), WORKLOAD['workload_pages'])
async def test_a_page_key_fits_only_what_it_was_issued_under(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    monkeypatch: pytest.MonkeyPatch,
    changed: list[str],
    status: int,
) -> None:
    """Refuse a key once its session, access, PC or list order differs."""
    monkeypatch.setattr(console_workload, 'PAGE_SIZE', 1)
    world = await build_world(person, project, case_count=3)
    await accept_runs(world, 2)
    first = await _workload(person, view='jobs')
    key, headers = first['nextPage'], person.headers

    for binding in changed:
        if binding == 'phase':
            assert await claim_work(person)
        elif binding == 'session':
            headers = await issue_session_headers(isolated_db, person.owner_id)
        elif binding == 'account':
            headers = (await other_member(person, project, isolated_db))[0].headers
        elif binding == 'access_revision':
            async with isolated_db.begin() as db:
                added = await projects.create_project(db, key='QB', name='QB')
                db.add(AccountProject(account_id=person.owner_id, project_id=added.id))
        elif binding == 'generation':
            async with isolated_db.begin() as db:
                (await db.get_one(DaemonOwner, person.owner_id)).last_epoch += 1
        elif binding == 'order_revision':
            assert (await world.send([world.item(2)], key='third')).status_code == 202
        else:
            assert binding == 'last_key'
            key = key[:20] + ('A' if key[20] != 'A' else 'B') + key[21:]

    response = await _request(person, headers, view='jobs', pageAfter=key)

    if status == 200:
        assert response.status_code == 200, response.text
        [item] = response.json()['items']
        assert item['jobId'] != first['items'][0]['jobId']
        assert response.json()['nextPage'] is None
    else:
        assert_contract_error(response, status, 'INVALID_PAYLOAD')


async def test_sixty_jobs_are_read_in_two_pages_with_the_queries_of_one(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Read names for a whole page at once, and count every job beyond it."""
    world = await build_world(person, project, case_count=60)
    await accept_runs(world)
    engine = isolated_db.kw['bind'].engine

    async def queries() -> int:
        statements: list[str] = []

        def record(_connection: object, _cursor: object, statement: str, *_rest: object) -> None:
            statements.append(statement)

        event.listen(engine, 'before_cursor_execute', record)
        try:
            await _workload(person, view='jobs')
        finally:
            event.remove(engine, 'before_cursor_execute', record)
        return len(statements)

    one = await queries()
    response = await world.send([world.item(number) for number in range(1, 60)], key='rest')
    assert [item['state'] for item in response.json()['items']] == ['accepted'] * 59, response.text

    assert await queries() == one
    first = await _workload(person, view='jobs')
    second = await _workload(person, view='jobs', pageAfter=first['nextPage'])
    assert (len(first['items']), len(second['items']), second['nextPage']) == (50, 10, None)
    assert (first['waiting'], second['waiting']) == (60, 60)
    order = [(item['since'], item['jobId']) for item in first['items'] + second['items']]
    assert order == sorted(set(order))


async def test_the_totals_counted_in_the_database_agree_with_the_listed_phases(
    person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The totals and the order come from the query and each phase from the domain rule; both read the same work."""
    world = await build_world(person, project, case_count=len(_PHASES))
    await accept_runs(world, len(_PHASES))
    for age, ((run_id, _, _), phase) in enumerate(zip(await world.runs(), _PHASES, strict=True)):
        # The later in the list of phases, the older, so that neither the phase nor the ID gives the order away.
        await _place(isolated_db, person, run_id, phase, since=person.clock[0] - timedelta(minutes=age))

    summary = await _workload(person)
    body = await _workload(person, view='jobs')

    listed = body['items']
    assert sorted(item['phase'] for item in listed) == sorted(set(_PHASES) - {'recorded', 'aborted'})
    totals = (
        sum(item['state'] == 'running' for item in listed),
        sum(item['state'] == 'waiting' for item in listed),
        sum(item['phase'] == 'reserved' for item in listed),
    )
    assert (summary['running'], summary['waiting'], summary['reserved']) == totals
    assert (body['running'], body['waiting'], body['reserved']) == totals
    order = [(item['state'] == 'waiting', item['since'], item['jobId']) for item in listed]
    assert order == sorted(order)

    # Pages that break inside each group and between them join into the same list.
    monkeypatch.setattr(console_workload, 'PAGE_SIZE', 3)
    paged: list[str] = []
    page = await _workload(person, view='jobs')
    while True:
        paged += [item['jobId'] for item in page['items']]
        if page['nextPage'] is None:
            break
        page = await _workload(person, view='jobs', pageAfter=page['nextPage'])
    assert paged == [item['jobId'] for item in listed]


async def test_the_rows_received_do_not_grow_with_the_waiting_work(
    person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Receive one row of totals, and no more jobs than a page and the one that shows another follows."""
    monkeypatch.setattr(console_workload, 'PAGE_SIZE', 5)
    world = await build_world(person, project, case_count=60)
    await accept_runs(world, 6)
    engine = isolated_db.kw['bind'].engine

    async def received(**params: str) -> int:
        counts: list[int] = []

        def record(_connection: object, cursor: Any, statement: str, *_rest: object) -> None:
            if statement.startswith(('SELECT', 'WITH')):
                counts.append(cursor.rowcount)

        event.listen(engine, 'after_cursor_execute', record)
        try:
            await _workload(person, **params)
        finally:
            event.remove(engine, 'after_cursor_execute', record)
        assert min(counts) >= 0
        return sum(counts)

    few = await received(), await received(view='jobs')
    response = await world.send([world.item(number) for number in range(6, 60)], key='rest')
    assert [item['state'] for item in response.json()['items']] == ['accepted'] * 54, response.text

    assert (await received(), await received(view='jobs')) == few


async def test_overlapping_commits_for_one_person_both_keep_their_signals(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Number the second change after the first it waited for."""
    world = await build_world(person, project, case_count=2)
    await accept_runs(world)
    before = await _signals(isolated_db, person.owner_id)

    async with asyncio.timeout(20):
        async with person.sessions.begin() as holder:
            work: dict[UUID, set[Cause]] = {person.owner_id: {'wait_reason'}}
            await changes_crud.record_changes(holder, [], set(), person.clock[0], work=work)
            pid = await holder.scalar(text('SELECT pg_backend_pid()'))
            sending = asyncio.ensure_future(world.send([world.item(1)], key='second'))
            await until_blocked_by(person.sessions, pid, sending)
        assert (await sending).status_code == 202

    added = (await _signals(isolated_db, person.owner_id))[len(before) :]
    assert [impact for _, _, impact in added] == ['detail', 'summary']
    last = added[-1][0]
    assert added[0][0] < last
    assert await _head(isolated_db, person.owner_id) == (last, last)


async def _pending_edit(
    isolated_db: Factory,
    person: Person,
    project: UUID,
    administrator: UUID,
    tc_id: UUID,
    base_revision: int,
    replacement: dict[str, Any],
) -> UUID:
    """Store one author agent's pending edit of a TC."""
    proposal_id = uuid4()
    async with isolated_db.begin() as db:
        author = await db.scalar(select(Account.id).where(Account.owner_id == administrator, Account.kind == 'author'))
        if author is None:
            author = uuid4()
            db.add(Account(id=author, owner_id=administrator, kind='author'))
            await db.flush()
        db.add(
            Proposal(
                id=proposal_id,
                project_id=project,
                proposal_key=f'P-{proposal_id}',
                author_id=author,
                submitter_kind='author_agent',
                entity='tc',
                operation='update',
                target_id=tc_id,
                target_key=(await test_cases.case_names(db, {tc_id}))[tc_id][0],
                base_revision=base_revision,
                replacement=replacement,
                reason='A clearer name',
                submitted_at=person.clock[0],
                state='pending',
            )
        )
    return proposal_id


async def test_only_an_approval_that_renames_the_tc_signals_it(
    person: Person,
    project: UUID,
    administrator: UUID,
    isolated_db: Factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rejection overlapping someone else's rename leaves only that rename's signal."""
    world = await queued_world(person, project)
    admin = await issue_session_headers(isolated_db, administrator)
    steps = [{'title': 'Open', 'bodyMarkdown': 'The form is shown.'}]
    content: dict[str, Any] = {'name': 'Renamed', 'exclusiveRun': False, 'outlineMarkdown': 'Sign in', 'steps': steps}
    content |= {'toolIds': []}
    rejected = await _pending_edit(isolated_db, person, project, administrator, world.cases[0], 1, content)
    decide = decisions.decide

    async def renamed_meanwhile(db: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        case_url = f'{API}/projects/{project}/test-cases/{world.cases[0]}'
        edited = await person.client.put(case_url, headers=admin, json=content | {'expectedRevision': 1})
        assert edited.status_code == 200, edited.text
        return await decide(db, *args, **kwargs)

    def post(proposal_id: UUID, **body: str) -> Awaitable[httpx.Response]:
        headers = person.headers | {'Idempotency-Key': str(proposal_id)}
        return person.client.post(f'{API}/proposals/{proposal_id}/decision', headers=headers, json=body)

    monkeypatch.setattr(decisions, 'decide', renamed_meanwhile)
    rejection = post(rejected, decision='reject', reason='Not now')
    assert (await _one_signal(person, isolated_db, 'detail', rejection)).status_code == 200
    monkeypatch.setattr(decisions, 'decide', decide)

    kept = content | {'outlineMarkdown': 'Sign in twice'}
    approved = await _pending_edit(isolated_db, person, project, administrator, world.cases[0], 2, kept)
    assert (await _no_signal(person, isolated_db, post(approved, decision='approve'))).status_code == 200


async def test_a_new_name_is_signalled_to_whoever_has_it_listed(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """Signal a renamed project or TC, however it was renamed, and no other edit."""
    world = await queued_world(person, project)
    admin = await issue_session_headers(isolated_db, administrator)
    case_url = f'{API}/projects/{project}/test-cases/{world.cases[0]}'
    steps = [{'title': 'Open', 'bodyMarkdown': 'The form is shown.'}]
    content: dict[str, Any] = {
        'name': 'Sign in again',
        'exclusiveRun': False,
        'outlineMarkdown': 'Sign in',
        'steps': steps,
    }
    content |= {'toolIds': [str(world.tool_id)]}

    renamed = person.client.post(f'{API}/projects/{project}', headers=admin, json={'name': 'Renamed'})
    assert (await _one_signal(person, isolated_db, 'detail', renamed)).status_code == 200
    edited = person.client.put(case_url, headers=person.headers, json=content | {'expectedRevision': 1})
    assert (await _one_signal(person, isolated_db, 'detail', edited)).status_code == 200
    [item] = (await _workload(person, view='jobs'))['items']
    assert (item['projectName'], item['tcName']) == ('Renamed', 'Sign in again')
    outline = content | {'outlineMarkdown': 'Sign in twice', 'expectedRevision': 2}
    unnamed = person.client.put(case_url, headers=person.headers, json=outline)
    assert (await _no_signal(person, isolated_db, unnamed)).status_code == 200

    replacement = content | {'name': 'Proposed name', 'toolIds': []}
    proposal_id = await _pending_edit(isolated_db, person, project, administrator, world.cases[0], 3, replacement)
    decided = person.client.post(
        f'{API}/proposals/{proposal_id}/decision',
        headers=person.headers | {'Idempotency-Key': 'approve'},
        json={'decision': 'approve'},
    )
    assert (await _one_signal(person, isolated_db, 'detail', decided)).status_code == 200
    [item] = (await _workload(person, view='jobs'))['items']
    assert item['tcName'] == 'Proposed name'
