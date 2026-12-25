"""What the open runs and the owner are told when a PC's connection or session is another than was last announced."""

import asyncio

from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from sqlalchemy import select, text, update

from backend.app.catalog.model.projects import SutTarget
from backend.app.catalog.service import projects, test_cases
from backend.app.console.crud import changes as changes_crud
from backend.app.console.model.changes import Change
from backend.app.console.service import environment as console_environment
from backend.app.execution.model import rounds as round_model
from backend.app.execution.model import runs as run_model
from backend.app.user.model import AccountProject, DaemonObservation, DaemonOwner, DaemonRegistration, DaemonSession
from backend.app.user.service import daemon as user_daemon
from tests.support.console_accounts import API
from tests.support.console_execution import (
    SUT,
    accept_runs,
    build_world,
    claim_work,
    disable_account,
    disconnect_pc,
    other_member,
    queued_world,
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
from tests.support.contract_tables import STREAM
from tests.support.evidence_uploads import declared_files, result_with
from tests.support.execution_reports import ran_report, start_task
from tests.support.project_locks import ordered_behind_row_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.console_execution import World
    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]
type Recorded = tuple[str, str, int, UUID, int, str | None]

_SILENT = {'connected': 0, 'unconfirmed': 45, 'offline': 90, 'disconnected': 0}


async def _open_runs(person: Person, project: UUID, kinds: list[str]) -> dict[str, tuple[UUID, dict[str, Any]]]:
    """Open one run of each kind: ``f`` reported with files to come, ``r`` started, ``w`` still waiting."""
    if not kinds:
        return {}
    ordered = [kind for kind in ('f', 'r', 'w') if kind in kinds]
    await queued_world(person, project, len(ordered))
    opened: dict[str, tuple[UUID, dict[str, Any]]] = {}
    for kind in ordered:
        if kind == 'w':
            async with person.sessions() as db:
                waiting = await db.scalar(select(run_model.Run.id).where(run_model.Run.status == 'waiting'))
            assert waiting is not None
            opened[kind] = (waiting, {})
            continue
        held = tuple(given['task_id'] for _, given in opened.values())
        [given] = await claim_work(person, held=held)
        assert (await start_task(person, given, request_id=f'start-{kind}'))['body'] == {'granted': True}
        if kind == 'f':
            report = result_with(given, declared_files(given)[:1])
            assert (await send_control(person, 'tasks.result', report))['ok'] is True
        opened[kind] = (UUID(given['attempt_id']), given)
    return opened


async def _show(person: Person, connection: str, session: str | None) -> None:
    """Make the stored registration, session and last report read as this connection through this session."""
    now = user_daemon.now_utc()
    async with person.sessions.begin() as db:
        key = (person.owner_id, person.generation)
        registration = await db.get_one(DaemonRegistration, key)
        stored = await db.get(DaemonSession, key)
        if connection == 'none':
            await db.delete(registration)
            return
        if session is None:
            registration.first_hello_at = None
            registration.approved_at = now
            if stored is not None:
                await db.delete(stored)
            return
        assert stored is not None
        heard = now - timedelta(seconds=_SILENT[connection])
        stored.session_id, stored.started_at, stored.closed_at = session, heard, None
        (await db.get_one(DaemonObservation, key)).last_seen_at = heard
        if connection == 'disconnected':
            registration.retired_at, registration.retire_reason = now, 'revoked'


async def _publish(person: Person) -> None:
    async with person.sessions.begin() as db:
        await user_daemon.lock_view(db, person.owner_id)
        await console_environment.publish_view(
            db, person.owner_id, now=user_daemon.now_utc(), review_dispatch_enabled=False
        )


async def _sweep(person: Person) -> None:
    await console_environment.sweep_views(person.sessions, review_dispatch_enabled=False)


async def _versions(sessions: Factory) -> dict[UUID, int]:
    async with sessions() as db:
        return {row.id: row.version for row in await db.execute(select(run_model.Run.id, run_model.Run.version))}


async def _round_versions(sessions: Factory) -> list[int]:
    async with sessions() as db:
        return list(await db.scalars(select(round_model.Round.version).order_by(round_model.Round.id)))


async def _changes(sessions: Factory) -> list[Recorded]:
    async with sessions() as db:
        rows = await db.scalars(select(Change).order_by(Change.scope, Change.id, Change.seq))
        return [(row.scope, row.type, row.seq, row.entity_id, row.version, row.impact) for row in rows]


async def _new_changes(sessions: Factory, before: list[Recorded]) -> list[Recorded]:
    seen = set(before)
    return [change for change in await _changes(sessions) if change not in seen]


def _run_signals(changes: list[Recorded]) -> dict[UUID, int]:
    signalled = [(entity, version) for _, kind, _, entity, version, _ in changes if kind == 'run.changed']
    assert len(signalled) == len(dict(signalled))
    return dict(signalled)


@pytest.mark.parametrize(
    ('announced', 'announced_session', 'connection', 'session', 'runs', 'raised', 'impact'),
    STREAM['connection_changes'],
)
async def test_the_open_runs_are_told_of_another_connection_or_session_as_the_contract_table_says(
    person: Person,
    project: UUID,
    announced: str,
    announced_session: str | None,
    connection: str,
    session: str | None,
    runs: list[str],
    raised: list[str],
    impact: str | None,
) -> None:
    """Raise and signal exactly the runs the contract names, and the owner's work only for another connection."""
    opened = await _open_runs(person, project, runs)
    await _show(person, connection, session)
    async with person.sessions.begin() as db:
        owner = await db.get_one(DaemonOwner, person.owner_id)
        owner.announced_connection, owner.announced_session_id = announced, announced_session
    versions, rounds = await _versions(person.sessions), await _round_versions(person.sessions)
    before = await _changes(person.sessions)

    await _publish(person)

    expected = {opened[kind][0]: versions[opened[kind][0]] + 1 for kind in raised}
    assert await _versions(person.sessions) == versions | expected
    assert await _round_versions(person.sessions) == rounds
    new = await _new_changes(person.sessions, before)
    assert _run_signals(new) == expected
    workload = [(change[0], change[3], change[5]) for change in new if change[1] == 'workload.changed']
    assert workload == ([] if impact is None else [('self', person.owner_id, impact)])
    async with person.sessions() as db:
        owner = await db.get_one(DaemonOwner, person.owner_id)
        assert (owner.announced_connection, owner.announced_session_id) == (connection, session)


@pytest.mark.parametrize('request_kind', ['result', 'stop'])
async def test_a_sweep_and_a_request_for_the_same_owner_both_get_their_signals_out(
    person: Person, project: UUID, request_kind: str
) -> None:
    """The sweep holds the owner while it waits for a run, and the request that needs the same run waits behind it."""
    opened = await _open_runs(person, project, ['r', 'w'])
    run_id, given = opened['r']
    person.clock[0] += timedelta(seconds=90)

    async def request() -> None:
        if request_kind == 'result':
            answer = await send_control(person, 'tasks.result', ran_report(given))
            assert answer['ok'] is True, answer
        else:
            response = await person.client.post(
                f'{API}/runs/{run_id}/stop',
                json={'expectedAttemptNo': 1, 'reason': 'enough'},
                headers=person.headers | {'Idempotency-Key': 'stop'},
            )
            assert response.status_code == 202, response.text

    before = await _changes(person.sessions)
    await ordered_behind_row_lock(person.sessions, 'run', run_id, lambda: _sweep(person), request)

    new = await _new_changes(person.sessions, before)
    assert [change[1] for change in new].count('workload.changed') == 1
    latest = {entity: version for _, kind, _, entity, version, _ in new if kind == 'run.changed'}
    assert latest == await _versions(person.sessions)


async def test_two_sweeps_that_overlap_signal_a_lost_connection_once(person: Person, project: UUID) -> None:
    """Leave an owner another sweep holds, and signal nothing again once it has been published."""
    opened = await _open_runs(person, project, ['r', 'w'])
    person.clock[0] += timedelta(seconds=90)
    versions = await _versions(person.sessions)
    before = await _changes(person.sessions)
    blocked = text('SELECT exists(SELECT FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid)))')

    async with asyncio.timeout(20):
        async with person.sessions.begin() as holder:
            await holder.execute(select(run_model.Run.id).where(run_model.Run.id == opened['r'][0]).with_for_update())
            pid = await holder.scalar(text('SELECT pg_backend_pid()'))
            first = asyncio.ensure_future(_sweep(person))
            async with person.sessions() as watch:
                while not await watch.scalar(blocked, {'pid': pid}):
                    assert not first.done()
                    await asyncio.sleep(0.01)
                    await watch.rollback()
            # The owner is taken, so this one leaves it for a later pass.
            await _sweep(person)
        await first
    await _sweep(person)

    new = await _new_changes(person.sessions, before)
    assert _run_signals(new) == {run: version + 1 for run, version in versions.items()}
    assert [change[1] for change in new].count('workload.changed') == 1


async def test_a_sweep_does_not_put_off_the_next_check_of_a_signal_that_arrives_while_it_runs(
    person: Person, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A heartbeat that follows the sweep's reading decides when to look next, though the stored time reads the same.

    The sweep finds the PC offline and due. The beat reaches a server whose clock is 45 seconds behind, so the
    time it sets for the next check is the very one the sweep had found stored.
    """
    heard = person.clock[0]
    person.clock[0] = heard + timedelta(seconds=90)
    await _sweep(person)
    await console_environment.check_every_view(person.sessions)
    original = user_daemon.read_environment_facts
    beats: list[asyncio.Task[None]] = []
    waiting = text(
        'SELECT count(*) FROM pg_stat_activity '
        'WHERE datname = current_database() AND cardinality(pg_blocking_pids(pid)) > 0'
    )

    async def read_then_beat(db: AsyncSession, owner_id: UUID, *, now: datetime) -> object:
        facts = await original(db, owner_id, now=now)
        if not beats:
            person.clock[0] = heard + timedelta(seconds=45)
            beats.append(asyncio.ensure_future(person.report()))
            # It is either committed already or waits for the owner the sweep holds.
            async with person.sessions() as watch:
                while not beats[0].done() and not await watch.scalar(waiting):
                    await asyncio.sleep(0.01)
                    await watch.rollback()
        return facts

    monkeypatch.setattr(user_daemon, 'read_environment_facts', read_then_beat)
    async with asyncio.timeout(20):
        await _sweep(person)
        await beats[0]

    async with person.sessions() as db:
        owner = await db.get_one(DaemonOwner, person.owner_id)
        assert (owner.announced_connection, owner.view_due_at) == ('connected', heard + timedelta(seconds=90))


async def test_a_sweep_reads_only_the_owners_whose_view_can_have_moved(
    person: Person, project: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Leave alone, unread, every account whose view cannot have changed yet."""
    other, _ = await other_member(person, project, person.sessions)
    read: list[UUID] = []
    original = user_daemon.read_environment_facts

    async def spy(db: AsyncSession, owner_id: UUID, *, now: Any) -> object:
        read.append(owner_id)
        return await original(db, owner_id, now=now)

    monkeypatch.setattr(user_daemon, 'read_environment_facts', spy)
    await _sweep(person)
    assert read == []

    person.clock[0] += timedelta(seconds=30)
    await other.report()
    read.clear()
    person.clock[0] += timedelta(seconds=15)
    await _sweep(person)
    assert set(read) == {person.owner_id}


async def _second_project(person: Person, world: World) -> World:
    """The same person with the same profiles in a round of another project."""
    owner = person.owner_id
    async with person.sessions.begin() as db:
        project = await projects.create_project(db, key='QB', name='QB')
        db.add(SutTarget(project_id=project.id, name='web', url=SUT['web'], kind='none'))
        db.add(AccountProject(account_id=owner, project_id=project.id))
        content = test_cases.CaseContent('Logout', 'Sign out', False, (test_cases.Step('Open', 'Shown.'),), ())
        case = (await test_cases.create_case(db, project.id, content, actor_id=owner)).id
    body = {'name': 'Other', 'sutVersion': 'v1', 'sutUrls': SUT, 'tcIds': [str(case)]}
    body['profiles'] = {role: str(world.profiles[letter]) for role, letter in world.chosen.items()}
    created = await person.client.post(
        f'{API}/projects/{project.id}/rounds', headers=person.headers | {'Idempotency-Key': str(uuid4())}, json=body
    )
    assert created.status_code == 201, created.text
    return replace(world, project_id=project.id, round_id=created.json()['roundId'], cases=[case])


@pytest.mark.parametrize('commit', [disconnect_pc, disable_account, replace_pc])
async def test_ending_a_registration_does_not_deadlock_with_a_commit_in_two_projects(
    person: Person,
    project: UUID,
    administrator: UUID,
    commit: Callable[[Person, UUID, UUID], Coroutine[Any, Any, Callable[[], Coroutine[Any, Any, None]]]],
) -> None:
    """The offered run is in the later project and the queued one in the earlier, where only the connection shows."""
    first = await build_world(person, project)
    worlds = sorted([first, await _second_project(person, first)], key=lambda world: world.project_id)
    earlier, later = worlds
    await accept_runs(later)
    await claim_work(person)
    await accept_runs(earlier)
    async with person.sessions.begin() as db:
        # Someone else answers for the earlier round, so that ending the account leaves that round as it is.
        await db.execute(
            update(round_model.RoundAssignee)
            .where(round_model.RoundAssignee.round_id == UUID(earlier.round_id))
            .values(user_id=administrator)
        )
    change = await commit(person, project, administrator)
    blocked = text('SELECT exists(SELECT FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid)))')
    now = user_daemon.now_utc()

    async with asyncio.timeout(20):
        # Another commit signals both projects, in the order every commit takes them.
        async with person.sessions.begin() as holder:
            await changes_crud.record_changes(holder, [(earlier.project_id, UUID(earlier.round_id), 1)], set(), now)
            pid = await holder.scalar(text('SELECT pg_backend_pid()'))
            ending = asyncio.ensure_future(change())
            async with person.sessions() as watch:
                while not await watch.scalar(blocked, {'pid': pid}):
                    assert not ending.done()
                    await asyncio.sleep(0.01)
                    await watch.rollback()
            await changes_crud.record_changes(holder, [(later.project_id, UUID(later.round_id), 1)], set(), now)
        await ending
