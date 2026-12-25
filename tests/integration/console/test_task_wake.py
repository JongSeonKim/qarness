"""Which PC is told that work may be waiting, after which commit, over the control WebSocket."""

import asyncio

from contextlib import suppress
from datetime import timedelta
from hashlib import sha256
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest

from sqlalchemy import event
from sqlalchemy.orm import Session

from backend.app.console.service import task_wake
from backend.app.execution.crud import queue_changes
from backend.app.user.model import AccountProject, DaemonRegistration
from backend.app.user.service import accounts, add_human
from backend.common.control_connections import ControlConnections, WakeTarget
from tests.support.console_accounts import API
from tests.support.console_actions import cancel_run, clean_up_run
from tests.support.console_execution import (
    accept_runs,
    build_world,
    claim_work,
    deny_permission,
    disable_account,
    disconnect_pc,
    other_member,
    replace_pc,
    request_new_attempt,
    send_control,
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
from tests.support.contract_tables import WAKE
from tests.support.daemon_control import request_payload
from tests.support.daemon_pairing import START
from tests.support.daemon_person import iso, with_pc
from tests.support.execution_reports import (
    confirmation_body,
    ended_report,
    late_confirmation,
    start_task,
    unconfirmed_report,
)
from tests.support.pc_socket import connect_pc_socket
from tests.support.task_examples import adopt_example_spec, example_runner, example_steps

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Generator
    from uuid import UUID

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_control import WebSocketClient
    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]
type Event = Callable[[], Awaitable[object]]

_WAKE_STEP = example_steps('task-wake.json')['wake']


class _Pc:
    """The person's PC on a WebSocket, and what the server sends to it on its own."""

    def __init__(self, socket: WebSocketClient, person: Person) -> None:
        self.socket = socket
        self.person = person
        self.session_id = person.session_id

    async def wakes(self) -> int:
        """Count the tasks.wake frames sent before the answer to a request that changes nothing."""
        probe = str(uuid4())
        frame = await self.socket.request(
            request_payload(
                op='artifacts.read',
                body={},
                request_id=probe,
                device_id=self.person.device_id,
                device_epoch=self.person.generation,
                session_id=self.session_id,
            )
        )
        count = 0
        while True:
            assert isinstance(frame, dict), frame
            if frame['request_id'] == probe:
                return count
            if frame['op'] == 'tasks.wake':
                expected = _WAKE_STEP['request'] | {
                    'request_id': frame['request_id'],
                    'device_id': self.person.device_id,
                    'device_epoch': self.person.generation,
                    'session_id': self.session_id,
                }
                assert frame == expected
                count += 1
            frame = await self.socket.receive()


async def _no_wait(_seconds: float) -> None:
    await asyncio.sleep(0)


@pytest.fixture(autouse=True)
def stopped_clock(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the merge interval from making a test wait."""
    monkeypatch.setattr(app.state, 'control_connections', ControlConnections(clock=lambda: 0.0, sleep=_no_wait))


async def _pc(app: FastAPI, person: Person, *, wake: bool = True) -> _Pc:
    socket = await connect_pc_socket(app, person, wake=wake)
    await person.reconcile()
    return _Pc(socket, person)


async def _job_queued(person: Person, project: UUID, *, waiting: bool) -> Event:
    world = await build_world(person, project)
    return lambda: accept_runs(world)


async def _waiting_job_removed(person: Person, project: UUID, *, waiting: bool) -> Event:
    count = 2 if waiting else 1
    world = await build_world(person, project, case_count=count)
    await accept_runs(world, count)
    [first, *_] = [run for run, _, _ in await world.runs()]
    return lambda: cancel_run(person.client, person.headers, first)


async def _occupancy_released(person: Person, project: UUID, *, waiting: bool) -> Event:
    count = 2 if waiting else 1
    world = await build_world(person, project, case_count=count)
    await accept_runs(world, count)
    [given] = await claim_work(person)
    assert (await start_task(person, given))['body'] == {'granted': True}
    return lambda: send_control(person, 'tasks.result', ended_report(given))


async def _same_case_retry_opened(person: Person, project: UUID, *, waiting: bool) -> Event:
    world = await build_world(person, project)
    await accept_runs(world)
    [given] = await claim_work(person)
    assert (await start_task(person, given))['body'] == {'granted': True}
    assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
    assert (await clean_up_run(person.client, person.headers, given['attempt_id'])).status_code == 200
    if waiting:
        await request_new_attempt(world, person.headers, world.seen())
    confirmed = late_confirmation(given, 4, observed_at=iso(person.clock[0]))
    return lambda: send_control(person, 'tasks.reconcile', confirmation_body(confirmed))


async def _claim_that_frees_a_slot(person: Person, project: UUID, *, waiting: bool) -> Event:
    """A claim that withdraws an offer the person may no longer have."""
    world = await build_world(person, project, case_count=2)
    await accept_runs(world, 2)
    await claim_work(person)
    await deny_permission(person)
    return lambda: claim_work(person)


async def _profile_saved(person: Person, project: UUID, *, waiting: bool) -> Event:
    world = await build_world(person, project)
    await accept_runs(world)
    revision = (await person.profile('tc_default'))['revision']
    value = {'provider': 'claude', 'model': 'mock-exec', 'reasoningEffort': 'high'}

    async def save() -> None:
        response = await person.save_default('tc_default', value, expected=revision)
        assert response.status_code == 200, response.text

    return save


_SCENARIOS = {
    'job_queued': _job_queued,
    'waiting_job_removed': _waiting_job_removed,
    'occupancy_released': _occupancy_released,
    'same_case_retry_opened': _same_case_retry_opened,
    'tasks.claim': _claim_that_frees_a_slot,
    'profile_saved': _profile_saved,
}


@pytest.mark.parametrize(('name', 'waiting', 'websocket', 'capable', 'sent'), WAKE['wake'])
async def test_each_event_wakes_the_pc_as_the_table_says(
    app: FastAPI,
    person: Person,
    project: UUID,
    name: str,
    *,
    waiting: bool,
    websocket: bool,
    capable: bool,
    sent: bool,
) -> None:
    """A row without a WebSocket is a PC that moved to HTTPS while its old socket is still open."""
    pc = await _pc(app, person, wake=capable)
    async with pc.socket:
        if not websocket:
            await person.hello(capabilities=['exec', 'artifacts', 'wake'])
            await person.reconcile()
        happen = await _SCENARIOS[name](person, project, waiting=waiting)
        # What the preparation itself signalled is not under test.
        await pc.wakes()

        await happen()

        assert await pc.wakes() == int(sent)


class _RejectedCommitError(Exception):
    pass


@pytest.fixture
def waking_commits_fail(monkeypatch: pytest.MonkeyPatch) -> Generator[Callable[[], list[int]]]:
    """Return the switch that fails each later commit with someone to wake, and lists how often it did."""
    read = task_wake.targets
    failed: list[int] = []

    async def marked(db: AsyncSession) -> list[Any]:
        found = await read(db)
        if found:
            db.info['reject_commit'] = True
        return found

    def reject(session: Session) -> None:
        if session.info.pop('reject_commit', False):
            failed.append(1)
            raise _RejectedCommitError

    def switch_on() -> list[int]:
        monkeypatch.setattr(task_wake, 'targets', marked)
        event.listen(Session, 'before_commit', reject)
        return failed

    yield switch_on
    if event.contains(Session, 'before_commit', reject):
        event.remove(Session, 'before_commit', reject)


@pytest.mark.parametrize('name', ['job_queued', 'waiting_job_removed', 'occupancy_released', 'same_case_retry_opened'])
async def test_nothing_is_sent_for_a_change_that_is_rolled_back(
    app: FastAPI,
    person: Person,
    project: UUID,
    waking_commits_fail: Callable[[], list[int]],
    name: str,
) -> None:
    """The notice goes out only after the commit: one that fails leaves the PC untold."""
    pc = await _pc(app, person)
    async with pc.socket:
        happen = await _SCENARIOS[name](person, project, waiting=True)
        await pc.wakes()
        failed = waking_commits_fail()

        with suppress(_RejectedCommitError, AssertionError):
            await happen()

        assert failed
        assert await pc.wakes() == 0


@pytest.mark.parametrize(
    'ending', ['late_confirmation', 'capacity_report', 'disconnect', 'replacement', 'account_disabled']
)
async def test_an_opened_retry_wakes_the_person_waiting_for_it(
    app: FastAPI,
    person: Person,
    project: UUID,
    administrator: UUID,
    isolated_db: Factory,
    ending: str,
) -> None:
    """The one waiting is not the one whose run was cleaned up, nor who cleaned it up."""
    world = await build_world(person, project)
    await accept_runs(world)
    [given] = await claim_work(person)
    assert (await start_task(person, given))['body'] == {'granted': True}
    assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
    cleaner_pc = await _pc(app, person)
    async with cleaner_pc.socket:
        assert (await clean_up_run(person.client, person.headers, given['attempt_id'])).status_code == 200
        other, seen = await other_member(person, project, isolated_db)
        waiting_pc = await _pc(app, other)
        async with waiting_pc.socket:
            await request_new_attempt(world, other.headers, seen)
            changes = {'disconnect': disconnect_pc, 'replacement': replace_pc, 'account_disabled': disable_account}
            change = await changes[ending](person, project, administrator) if ending in changes else None
            await cleaner_pc.wakes()
            assert await waiting_pc.wakes() == 1

            if change is not None:
                await change()
            elif ending == 'late_confirmation':
                confirmed = late_confirmation(given, 4, observed_at=iso(person.clock[0]))
                await send_control(person, 'tasks.reconcile', confirmation_body(confirmed))
            else:
                person.clock[0] += timedelta(seconds=6)
                await person.report()

            assert await waiting_pc.wakes() == 1
            assert await cleaner_pc.wakes() == 0


async def _member(
    person: Person, project: UUID, isolated_db: Factory, name: str, *, wake: bool
) -> tuple[Person, dict[str, Any]]:
    """One more member with a connected PC, and the profiles their run request shows."""
    async with isolated_db.begin() as db:
        member_id = await add_human(db, email=f'{name}@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=member_id, project_id=project))
    member = await with_pc(person.client, isolated_db, member_id, person.clock, token=f'{name}-token')
    await member.hello(capabilities=['exec', 'artifacts', *(['wake'] if wake else [])])
    await member.report()
    await member.reconcile()
    async with isolated_db.begin() as db:
        profile_id = await set_builtin(db, member_id, 'tc_default', 'C')
        profile = await accounts.find_profile(db, member_id, profile_id)
        assert profile is not None
    return member, {'tc': {'profileId': str(profile_id), 'revision': profile.revision}, 'review': None}


def _registration(owner_id: UUID, epoch: int) -> DaemonRegistration:
    """A registration that has been retired."""
    return DaemonRegistration(
        owner_id=owner_id,
        epoch=epoch,
        device_id=f'D{epoch}',
        device_name='retired',
        os='macos',
        arch='arm64',
        approved_at=START,
        credential_hash=sha256(f'{owner_id}:{epoch}'.encode()).digest(),
        credential_expires_at=START + timedelta(days=30),
        retired_at=START,
        retire_reason='revoked',
    )


async def test_the_targets_of_many_owners_are_found_with_two_queries(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """One query keeps the owners with waiting work, one their current PCs that negotiated wake notices."""
    world = await build_world(person, project, case_count=4)
    await accept_runs(world)
    await person.hello(capabilities=['exec', 'artifacts', 'wake'])
    members = {}
    for case, name in enumerate(('waiting', 'mute', 'gone'), start=1):
        members[name], seen = await _member(person, project, isolated_db, name, wake=name != 'mute')
        response = await person.client.post(
            f'{API}/rounds/{world.round_id}/runs',
            json={'expectedProfiles': seen, 'items': [world.item(case)]},
            headers=members[name].headers | {'Idempotency-Key': str(uuid4())},
        )
        assert [item['state'] for item in response.json()['items']] == ['accepted'], response.text
    idle, _ = await _member(person, project, isolated_db, 'idle', wake=True)
    async with isolated_db.begin() as db:
        # An earlier generation does not count, and a retired latest one hides the generation before it.
        db.add(_registration(person.owner_id, person.generation - 1))
        db.add(_registration(members['gone'].owner_id, members['gone'].generation + 1))

    async def targets(*owners: Person) -> tuple[set[WakeTarget], int]:
        statements: list[str] = []

        def count(_connection: object, _cursor: object, statement: str, *_rest: object) -> None:
            statements.append(statement)

        async with isolated_db.begin() as db:
            for owner in owners:
                queue_changes.note(db, owner.owner_id)
            connection = (await db.connection()).sync_connection
            event.listen(connection, 'before_cursor_execute', count)
            try:
                found = await task_wake.targets(db)
            finally:
                event.remove(connection, 'before_cursor_execute', count)
        return set(found), len(statements)

    waiting = members['waiting']
    assert await targets(person, waiting, members['mute'], members['gone'], idle) == (
        {
            WakeTarget(person.owner_id, person.generation, person.session_id),
            WakeTarget(waiting.owner_id, waiting.generation, waiting.session_id),
        },
        2,
    )
    assert await targets(idle) == (set(), 1)
    assert await targets() == (set(), 0)


async def test_a_cleanup_wakes_the_requester_for_the_slot_it_frees(app: FastAPI, person: Person, project: UUID) -> None:
    """The server's slot is free as soon as the cleanup commits."""
    world = await build_world(person, project, case_count=2)
    await accept_runs(world, 2)
    [given] = await claim_work(person)
    assert (await start_task(person, given))['body'] == {'granted': True}
    assert (await send_control(person, 'tasks.result', unconfirmed_report(given)))['ok'] is True
    pc = await _pc(app, person)
    async with pc.socket:
        await pc.wakes()

        assert (await clean_up_run(person.client, person.headers, given['attempt_id'])).status_code == 200

        assert await pc.wakes() == 1


async def test_the_task_wake_example_takes_new_work_as_written(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Replay the example, with the web request between its claims."""
    steps = example_steps('task-wake.json')
    world = await build_world(person, project)
    async with example_runner(app, person, steps, {}, hello='hello') as runner:
        await runner.replay(['claim-empty'])
        await accept_runs(world)
        job = await adopt_example_spec(isolated_db, steps['claim-after-wake'])
        runner.names = {'"T1"': f'"{job.id}"', '"A1"': f'"{job.run_id}"', '${account_ref}': 'U1'}
        await runner.answer_frame('wake')
        await runner.replay(['claim-after-wake'])
