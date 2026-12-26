import asyncio
import json

from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlencode
from uuid import UUID, uuid4

import httpx
import pytest

from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.pool import QueuePool

from backend.app.catalog.service import projects
from backend.app.console.crud import changes as changes_crud
from backend.app.console.domain import stream as stream_rules
from backend.app.console.model.changes import Change as ChangeRecord
from backend.app.console.schema.stream import Change, Ping
from backend.app.console.service.stream import (
    CLOSE_GRACE_SECONDS,
    HEARTBEAT_SECONDS,
    MAX_STREAMS,
    POLL_SECONDS,
    QUEUE_MAX,
    RETENTION_INTERVAL_SECONDS,
    ChangeStreams,
)
from backend.app.user.model import Account, AccountProject
from backend.app.user.service import add_human
from backend.common.exception.contract_failure import ContractFailureError
from backend.database import commit_watch
from backend.database.db import async_db_session, create_database_async_engine
from tests.support import console_accounts
from tests.support.change_stream import END, ManualClock, Reader, resets
from tests.support.console_accounts import API, ORIGIN, assert_contract_error, issue_session_headers
from tests.support.contract_tables import STREAM
from tests.support.project_locks import until_blocked_by

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Collection

    from fastapi import FastAPI
    from sqlalchemy.engine import Connection as Connectable
    from starlette.types import Message


pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]


@dataclass
class World:
    factory: Factory
    project: UUID
    other_project: UUID
    admin: UUID
    member: UUID
    clock: ManualClock
    hub: ChangeStreams
    app: FastAPI
    client: httpx.AsyncClient
    readers: list[Reader]

    async def headers(self, user: UUID | None = None) -> dict[str, str]:
        return await issue_session_headers(self.factory, user or self.member)

    async def open(
        self,
        headers: dict[str, str] | None = None,
        *,
        project: UUID | str | None = 'mine',
        after: str | None = None,
    ) -> Reader:
        token = (headers or await self.headers())['Cookie'].split('=', 1)[1]
        stream = await self.hub.open(
            token,
            project_id=project if isinstance(project, UUID) else self.project if project == 'mine' else None,
            after=after,
            verify=lambda _actor: None,
        )
        reader = Reader(stream)
        self.readers.append(reader)
        return reader

    async def record(self, *, rounds: int = 1, users: tuple[UUID, ...] = (), project: UUID | None = None) -> list[UUID]:
        """Commit changes of new rounds in a project and of personal inboxes."""
        keys = sorted(uuid4() for _ in range(rounds))
        async with self.factory.begin() as db:
            await changes_crud.record_changes(
                db, [(project or self.project, key, 1) for key in keys], set(users), self.clock.now()
            )
        return keys

    async def cursor(self, headers: dict[str, str]) -> dict:
        response = await self.client.get(
            f'{API}/projects/{self.project}/execution-view', params={'screen': 'S4'}, headers=headers
        )
        assert response.status_code == 200
        return response.json()


@pytest.fixture
async def world(isolated_db: Factory, administrator: UUID) -> AsyncGenerator[World]:
    """Two projects, a member of the first and a hub on a manual clock installed in the application."""
    async with isolated_db.begin() as db:
        project = (await projects.create_project(db, key='QA', name='QA')).id
        other = (await projects.create_project(db, key='ZZ', name='Other')).id
        member = await add_human(db, email='member@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=member, project_id=project))
    clock = ManualClock()
    with console_accounts.console_app() as app:
        hub = app.state.change_streams = ChangeStreams(isolated_db, clock=clock)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            world = World(isolated_db, project, other, administrator, member, clock, hub, app, client, [])
            try:
                yield world
            finally:
                for reader in world.readers:
                    await reader.close()
                    reader.stream.release()
                await hub.aclose()


def _summary(changes: list[Change]) -> list[tuple[str, str, int]]:
    return [(change.scope, change.type, change.seq) for change in changes]


async def test_the_view_cursor_continues_without_a_gap(world: World) -> None:
    """Changes after the snapshot of a view are replayed, and each event ID resumes right after it."""
    headers = await world.headers()
    await world.record(users=(world.member,))
    view = await world.cursor(headers)
    assert (view['projectSeq'], view['selfSeq']) == (1, 1)
    keys = await world.record(rounds=2, users=(world.member,))
    await world.record(users=(world.admin,), project=world.other_project)

    reader = await world.open(headers, after=view['cursor'])
    received = [await reader.change() for _ in range(3)]
    replayed = [change for change, _ in received]
    assert _summary(replayed) == [
        ('project', 'round.changed', 2),
        ('project', 'round.changed', 3),
        ('self', 'inbox.changed', 2),
    ]
    assert [change.entity_id for change in replayed] == [*keys, world.member]
    assert replayed[0].project_id == world.project
    assert await reader.nothing()

    resumed = await world.open(headers, after=received[0][1])
    assert _summary(await resumed.changes(2)) == _summary(replayed[1:])
    assert await resumed.nothing()


async def test_a_commit_between_the_check_and_the_registration_is_delivered(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing committed after the opening snapshot is skipped."""
    read_heads = changes_crud.read_heads

    async def then_commit(db: AsyncSession, scopes: Collection[changes_crud.Scope]) -> dict:
        found = await read_heads(db, scopes)
        monkeypatch.setattr(changes_crud, 'read_heads', read_heads)
        await world.record()
        return found

    monkeypatch.setattr(changes_crud, 'read_heads', then_commit)
    reader = await world.open()
    assert _summary(await reader.changes(1)) == [('project', 'round.changed', 1)]


async def test_interleaved_commits_arrive_in_sequence_order(world: World) -> None:
    """A second writer waits for the first at the stream head, so a sequence number never appears late."""
    reader = await world.open()
    first, second = uuid4(), uuid4()
    async with world.factory() as db:
        await db.begin()
        await changes_crud.record_changes(db, [(world.project, first, 1)], set(), world.clock.now())
        pid = await db.scalar(text('SELECT pg_backend_pid()'))

        async def commit_second() -> None:
            async with world.factory.begin() as other:
                await changes_crud.record_changes(other, [(world.project, second, 1)], set(), world.clock.now())

        waiting = asyncio.create_task(commit_second())
        await until_blocked_by(world.factory, pid, waiting)
        await world.hub.publish()
        assert await reader.nothing()
        await db.commit()
    await waiting
    assert [(change.seq, change.entity_id) for change in await reader.changes(2)] == [(1, first), (2, second)]


async def test_a_rolled_back_change_wakes_nothing(world: World) -> None:
    """Only a committed write is reported to the publisher."""
    written: list[frozenset[str]] = []
    stop = commit_watch.watch(written.append)
    try:
        async with world.factory() as db:
            await db.begin()
            await changes_crud.record_changes(db, [(world.project, uuid4(), 1)], set(), world.clock.now())
            await db.flush()
            await db.rollback()
    finally:
        stop()
    assert written == []


async def test_the_poll_finds_a_change_no_commit_woke_for(world: World) -> None:
    """A change written where the publisher cannot see the commit, as by another process, arrives by polling."""
    reader = await world.open()
    assert await reader.nothing()
    await _write_unnoticed(world, 1)
    assert await reader.nothing()
    world.clock.advance(1)
    assert _summary(await reader.changes(1)) == [('project', 'round.changed', 1)]


async def _write_unnoticed(world: World, seq: int, *, scope: str = 'project', key: UUID | None = None) -> None:
    """Store one change, of the member's project unless named, without reporting it to the publisher."""
    values = {'scope': scope, 'id': key or world.project, 'seq': seq}
    async with world.factory.begin() as db:
        await db.execute(
            text(
                'INSERT INTO stream_head (scope, id, seq) VALUES (:scope, :id, :seq) '
                'ON CONFLICT (scope, id) DO UPDATE SET seq = :seq'
            ),
            values,
        )
        await db.execute(
            text(
                'INSERT INTO change (scope, id, seq, type, entity_id, version, at) '
                'VALUES (:scope, :id, :seq, :type, :entity, 1, :at)'
            ),
            values
            | {
                'type': 'round.changed' if scope == 'project' else 'inbox.changed',
                'entity': uuid4() if scope == 'project' else values['id'],
                'at': world.clock.now(),
            },
        )


async def _delivered(connection: Connection, count: int) -> list[tuple[str, str | None, int]]:
    """The scope, project and sequence number of the next changes the response carries."""
    found = []
    for _ in range(count):
        event_line, _, data_line = (await connection.next())['body'].decode().split('\n')[:3]
        assert event_line == 'event: change'
        change = json.loads(data_line.removeprefix('data: '))
        found.append((change['scope'], change.get('projectId'), change['seq']))
    return found


async def test_streams_hold_no_connection_and_share_their_reads(world: World, isolated_db: Factory) -> None:
    """With the deployed pool of five, open responses of several people and projects leave it free for requests.

    One round of publishing costs the same statements for all of them as for one.
    """
    async with isolated_db.begin() as db:
        outsider = await add_human(db, email='outsider@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=outsider, project_id=world.other_project))
    # Signed in before any stream opens, so that no new session makes the publisher check the open ones again.
    member, other, admin = [await world.headers(user) for user in (world.member, outsider, world.admin)]
    engine = create_database_async_engine(isolated_db.kw['bind'].url, pool_size=5, max_overflow=0)
    statements: list[str] = []
    event.listen(engine.sync_engine, 'before_cursor_execute', lambda *args: statements.append(args[2]))
    previous = async_db_session.kw['bind']
    async_db_session.configure(bind=engine)
    try:
        async with AsyncExitStack() as responses:

            async def listen(headers: dict[str, str], project: UUID | None) -> Connection:
                query = {} if project is None else {'projectId': str(project)}
                connection = await responses.enter_async_context(connected(world, query, signed_in=headers))
                assert (await connection.next())['status'] == 200
                return connection

            async def statements_of_one_round() -> int:
                statements.clear()
                await world.hub.publish()
                return len(statements)

            first = await listen(member, world.project)
            await world.clock.waiting(POLL_SECONDS)
            await _write_unnoticed(world, 1)
            alone = await statements_of_one_round()
            mine, theirs = str(world.project), str(world.other_project)
            assert await _delivered(first, 1) == [('project', mine, 1)]

            expected = [(first, [('project', mine, 2), ('self', None, 1)])]
            for headers, project, changes in [
                (member, world.project, [('project', mine, 2), ('self', None, 1)]),
                (member, None, [('self', None, 1)]),
                (other, world.other_project, [('project', theirs, 1), ('self', None, 1)]),
                (other, None, [('self', None, 1)]),
                (admin, world.project, [('project', mine, 2), ('self', None, 1)]),
                (admin, world.other_project, [('project', theirs, 1), ('self', None, 1)]),
                (admin, None, [('self', None, 1)]),
            ]:
                expected.append((await listen(headers, project), changes))
            await world.clock.waiting(POLL_SECONDS)
            await _write_unnoticed(world, 2)
            await _write_unnoticed(world, 1, key=world.other_project)
            for user in (world.member, outsider, world.admin):
                await _write_unnoticed(world, 1, scope='self', key=user)

            assert alone > 0
            assert await statements_of_one_round() == alone
            assert isinstance(engine.pool, QueuePool)
            assert engine.pool.checkedout() == 0
            async with asyncio.timeout(10):
                assert (await world.cursor(member))['projectSeq'] == 2
            for connection, changes in expected:
                assert await _delivered(connection, len(changes)) == changes
    finally:
        async_db_session.configure(bind=previous)
        await engine.dispose()


async def test_an_idle_poll_is_one_statement_outside_a_transaction(world: World, isolated_db: Factory) -> None:
    """A poll that finds nothing new reads the heads alone; a change is then read from a snapshot again."""
    reader = await world.open()
    assert await reader.nothing()
    autocommit: list[bool] = []

    def seen(connection: Connectable, *_: object) -> None:
        autocommit.append(getattr(connection.connection.dbapi_connection, 'autocommit', False))

    engine = isolated_db.kw['bind'].sync_engine
    event.listen(engine, 'before_cursor_execute', seen)
    try:
        await world.hub.publish()
        assert autocommit == [True]

        await _write_unnoticed(world, 1)
        autocommit.clear()
        await world.hub.publish()
        # The pooled connection that served the idle read is back to running transactions.
        assert autocommit[0] is True and len(autocommit) > 1 and not any(autocommit[1:])
    finally:
        event.remove(engine, 'before_cursor_execute', seen)
    assert _summary(await reader.changes(1)) == [('project', 'round.changed', 1)]


@pytest.mark.parametrize('foreign', ['person', 'project', 'no_project'])
async def test_a_cursor_from_elsewhere_resets_without_changes(world: World, foreign: str) -> None:
    """A cursor of another person or project gets a reset and no signal."""
    headers = await world.headers(world.admin if foreign == 'project' else world.member)
    issued_to = await world.headers(world.admin) if foreign == 'person' else headers
    after = (await world.cursor(issued_to))['cursor']
    project = {'project': world.other_project, 'no_project': None}.get(foreign, world.project)
    await world.record(users=(world.member, world.admin), project=project or world.project)

    reader = await world.open(headers, project=project, after=after)
    assert resets(await reader.rest()) == ['invalid_cursor']


@pytest.mark.parametrize(('lost', 'reason'), [('deleted', 'expired'), ('too_many', 'gap'), ('ahead', 'gap')])
async def test_a_cursor_that_cannot_be_replayed_resets(
    world: World, monkeypatch: pytest.MonkeyPatch, lost: str, reason: str
) -> None:
    """A position that would skip changes is never continued from."""
    headers = await world.headers()
    await world.record()
    after = (await world.cursor(headers))['cursor']
    if lost == 'ahead':
        async with world.factory.begin() as db:
            await db.execute(text('DELETE FROM change'))
            await db.execute(text('DELETE FROM stream_head'))
    else:
        await world.record(rounds=2)
    if lost == 'deleted':
        async with world.factory.begin() as db:
            await db.execute(text('DELETE FROM change WHERE seq = 2'))
    if lost == 'too_many':
        monkeypatch.setattr(stream_rules, 'REPLAY_MAX', 1)

    reader = await world.open(headers, after=after)
    assert resets(await reader.rest()) == [reason]


async def test_a_full_replay_is_not_backlog(world: World) -> None:
    """Both scopes may replay as much as one resume allows, which is more than the queue holds."""
    headers = await world.headers()
    after = (await world.cursor(headers))['cursor']
    await world.record(rounds=256)
    for _ in range(3):
        await world.record(rounds=0, users=(world.member,))
    reader = await world.open(headers, after=after)
    assert [change.seq for change in await reader.changes(259)] == [*range(1, 257), 1, 2, 3]
    assert await reader.nothing()


async def test_more_waiting_than_the_queue_holds_closes_the_stream(world: World) -> None:
    """A backlog over the limit ends the stream without another message."""
    reader = await world.open()
    await world.record(rounds=QUEUE_MAX + 1)
    await asyncio.wait_for(reader.stream.stopping.wait(), 5)
    assert await reader.rest() == []


async def test_more_changes_than_a_statement_has_parameters_are_recorded_at_once(world: World) -> None:
    """One person's runs can outnumber the 32767 parameters of a PostgreSQL statement."""
    runs = [(world.project, uuid4(), 2) for _ in range(33_000)]
    async with world.factory.begin() as db:
        await changes_crud.record_view_changes(db, world.member, world.clock.now(), runs=runs, inbox=[world.member])
    query = select(ChangeRecord.scope, ChangeRecord.seq, ChangeRecord.entity_id, ChangeRecord.version)
    async with world.factory() as db:
        rows = await db.execute(query.order_by(ChangeRecord.scope, ChangeRecord.seq))
        recorded = [tuple(row) for row in rows]
    ordered = enumerate(sorted(key for _, key, _ in runs), start=1)
    # The personal signal takes its own position as its version.
    assert recorded == [*(('project', seq, key, 2) for seq, key in ordered), ('self', 1, world.member, 1)]


async def test_a_backlog_over_the_queue_is_not_read(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stream that is going to be closed for its backlog does not load it first."""
    read_changes = changes_crud.read_changes
    reads: list[dict] = []

    async def noting(db: AsyncSession, after: dict) -> list:
        reads.append(after)
        return await read_changes(db, after)

    reader = await world.open()
    monkeypatch.setattr(changes_crud, 'read_changes', noting)
    await world.record(rounds=QUEUE_MAX + 1)
    await asyncio.wait_for(reader.stream.stopping.wait(), 5)
    assert await reader.rest() == []
    assert reads == []


async def test_heartbeats_every_five_seconds_without_moving_the_cursor(world: World) -> None:
    """A quiet stream sends the server time and no event ID."""
    reader = await world.open()
    for _ in range(2):
        assert await reader.nothing()
        world.clock.advance(5)
        message = await reader.message()
        assert isinstance(message.data, Ping)
        assert (message.event, message.id, message.data.server_time) == ('heartbeat', None, world.clock.now())


async def test_the_stream_closes_when_the_session_expires(world: World) -> None:
    """The expiry of the session ends the stream on time."""
    reader = await world.open()
    world.clock.advance((reader.stream.expires_at - world.clock.now()).total_seconds())
    assert await reader.rest() == []


async def _revoke(world: World, how: str, headers: dict[str, str]) -> None:
    admin = await world.headers(world.admin)
    admin['Idempotency-Key'] = str(uuid4())
    if how == 'logout':
        response = await world.client.delete(f'{API}/session', headers=headers)
    elif how == 'disable':
        async with world.factory() as db:
            epoch = (await db.get_one(Account, world.member)).session_epoch
        response = await world.client.post(
            f'{API}/users/{world.member}/disable', headers=admin, json={'expectedVersion': epoch}
        )
    else:
        response = await world.client.put(
            f'{API}/users/{world.member}/projects',
            headers=admin,
            json={'expectedProjectIds': [str(world.project)], 'projectIds': []},
        )
    assert response.status_code == 204, response.text


@pytest.mark.parametrize(('how', 'last'), [('logout', []), ('disable', []), ('unassign', ['scope_changed'])])
async def test_losing_the_session_or_access_stops_delivery_at_the_commit(world: World, how: str, last: list) -> None:
    """The commit itself wakes the check: the clock does not move."""
    headers = await world.headers()
    reader = await world.open(headers)
    await _revoke(world, how, headers)
    await asyncio.wait_for(reader.stream.stopping.wait(), 5)
    await world.record(users=(world.member,))
    await world.hub.publish()
    assert resets(await reader.rest()) == last


_UNNOTICED = {
    'session': 'UPDATE session SET revoked_at = now() WHERE account_id = :id',
    'access': 'DELETE FROM account_project WHERE account_id = :id',
    'permission': ("INSERT INTO account_permission (account_id, code, effect) VALUES (:id, 'console.qa.read', 'deny')"),
}


async def _revoke_unnoticed(world: World, what: str) -> None:
    async with world.factory.begin() as db:
        await db.execute(text(_UNNOTICED[what]), {'id': world.member})


@pytest.mark.parametrize('what', ['session', 'access', 'permission'])
async def test_every_delivery_checks_the_session_first(world: World, what: str) -> None:
    """A revocation nobody announced is found before the next change goes out."""
    reader = await world.open()
    assert await reader.nothing()
    await _revoke_unnoticed(world, what)
    await world.record()
    assert [message.event for message in await reader.rest()] == ([] if what == 'session' else ['reset'])


async def test_a_quiet_stream_is_checked_every_minute(world: World) -> None:
    """Without any change, a revoked session is found after sixty seconds."""
    reader = await world.open()
    assert await reader.nothing()
    await _revoke_unnoticed(world, 'session')
    world.clock.advance(59)
    assert (await reader.message()).event == 'heartbeat'
    assert await reader.nothing()
    world.clock.advance(1)
    assert all(message.event == 'heartbeat' for message in await reader.rest())


@pytest.mark.parametrize(
    ('who', 'query', 'status', 'code'),
    [
        ('nobody', {}, 401, 'SESSION_EXPIRED'),
        ('member', {'projectId': 'other'}, 404, 'NOT_FOUND'),
        ('member', {'after': 'not a cursor'}, 422, 'INVALID_PAYLOAD'),
        ('member', {'userId': 'other'}, 422, 'INVALID_PAYLOAD'),
        ('other_tab', {}, 401, 'SESSION_EXPIRED'),
    ],
)
async def test_refused_streams(world: World, who: str, query: dict, status: int, code: str) -> None:
    """A refused request holds no stream slot."""
    headers = {} if who == 'nobody' else await world.headers()
    if who == 'other_tab':
        headers['X-QA-User'] = str(world.admin)
    else:
        headers.pop('X-QA-User', None)
    query = {key: str(world.other_project) if value == 'other' else value for key, value in query.items()}
    assert_contract_error(await world.client.get(f'{API}/events', params=query, headers=headers), status, code)
    assert world.hub.open_count == 0


async def test_streams_are_admitted_apart_from_requests(world: World) -> None:
    """Open streams are capped on their own and leave ordinary requests alone."""
    headers = await world.headers()
    readers = [await world.open(headers, project=None) for _ in range(MAX_STREAMS)]
    assert_contract_error(await world.client.get(f'{API}/events', headers=headers), 503, 'RETRY_LATER')
    assert (await world.client.get(f'{API}/me', headers=headers)).status_code == 200
    readers[0].stream.release()
    readers[0].stream.release()
    assert world.hub.open_count == MAX_STREAMS - 1
    await world.open(headers, project=None)


async def test_shutting_down_ends_every_stream_and_admits_no_more(world: World) -> None:
    """A stopping server is not held open by its streams."""
    readers = [await world.open(), await world.open(project=None)]
    world.hub.shut_down()
    for reader in readers:
        assert await reader.next() == END
    with pytest.raises(ContractFailureError, match='RETRY_LATER'):
        await world.open()


class Connection:
    """Drive the application over ASGI, which an HTTP test client cannot do for a response that stays open."""

    def __init__(self, app: FastAPI, headers: dict[str, str], query: dict[str, str]) -> None:
        self.sent: asyncio.Queue[Message] = asyncio.Queue()
        self.gone = asyncio.Event()
        self.reading = asyncio.Event()
        self.reading.set()
        self.blocked = asyncio.Event()
        self._requested = False
        scope = {
            'type': 'http',
            'asgi': {'version': '3.0', 'spec_version': '2.3'},
            'http_version': '1.1',
            'method': 'GET',
            'scheme': 'https',
            'path': f'{API}/events',
            'raw_path': f'{API}/events'.encode(),
            'root_path': '',
            'query_string': urlencode(query).encode(),
            'headers': [
                (b'host', httpx.URL(ORIGIN).host.encode()),
                *((key.lower().encode(), value.encode()) for key, value in headers.items()),
            ],
            'client': ('127.0.0.1', 50000),
            'server': (httpx.URL(ORIGIN).host, 443),
        }
        self.done = asyncio.create_task(app(scope, self._receive, self._send))

    async def _receive(self) -> Message:
        if not self._requested:
            self._requested = True
            return {'type': 'http.request', 'body': b'', 'more_body': False}
        await self.gone.wait()
        return {'type': 'http.disconnect'}

    async def _send(self, message: Message) -> None:
        if message['type'] == 'http.response.body':
            if not self.reading.is_set():
                self.blocked.set()
            await self.reading.wait()
        await self.sent.put(message)

    async def next(self) -> Message:
        return await asyncio.wait_for(self.sent.get(), 5)


@asynccontextmanager
async def connected(
    world: World,
    query: dict[str, str],
    headers: dict[str, str] | None = None,
    *,
    signed_in: dict[str, str] | None = None,
) -> AsyncGenerator[Connection]:
    """A request held open until the test is done with it, by a newly signed-in member unless ``signed_in``."""
    connection = Connection(world.app, (signed_in or await world.headers()) | (headers or {}), query)
    try:
        yield connection
    finally:
        connection.done.cancel()
        await asyncio.gather(connection.done, return_exceptions=True)


async def test_the_response_streams_until_the_client_leaves(world: World) -> None:
    """A reconnecting browser's Last-Event-ID continues the stream, and leaving frees the slot at once."""
    headers = await world.headers()
    after = (await world.cursor(headers))['cursor']
    (key,) = await world.record()
    async with connected(world, {'projectId': str(world.project), 'after': after}) as connection:
        start = await connection.next()
        assert start['status'] == 200
        sent = {name.decode(): value.decode() for name, value in start['headers']}
        assert sent['content-type'].startswith('text/event-stream')
        assert (sent['cache-control'], sent['x-accel-buffering']) == ('no-store', 'no')
        assert 'content-length' not in sent
        lines = (await connection.next())['body'].decode().split('\n')
        assert lines[0] == 'event: change' and lines[1].startswith('id: ')
        assert f'"entityId":"{key}"' in lines[2] and lines[3:] == ['', '']
        connection.gone.set()
        await asyncio.wait_for(connection.done, 5)
        assert world.hub.open_count == 0


@pytest.mark.parametrize(('last_event_id', 'after', 'start'), STREAM['stream_start'])
async def test_where_a_stream_starts(world: World, last_event_id: str | None, after: str | None, start: str) -> None:
    """The last received ID comes before the URL's cursor, and without either the stream starts at the head."""
    await world.record(rounds=8)

    def cursor(name: str) -> str:
        if not name.startswith('p'):
            return name
        return stream_rules.encode(stream_rules.Cursor(world.member, world.project, int(name[1:]), 0))

    query = {'projectId': str(world.project)} | ({} if after is None else {'after': cursor(after)})
    header = {} if last_event_id is None else {'Last-Event-ID': cursor(last_event_id)}
    async with connected(world, query, header) as connection:
        assert (await connection.next())['status'] == 200
        await world.record()
        first = (await connection.next())['body'].decode()
    if start == 'invalid_cursor':
        assert first.startswith('event: reset\n') and '"reason":"invalid_cursor"' in first
    else:
        assert first.startswith('event: change\n') and f'"seq":{ {"head": 9, "p5": 6, "p7": 8}[start] },' in first


async def test_a_client_that_stopped_reading_does_not_keep_its_slot(world: World) -> None:
    """A blocked response is abandoned after the grace period."""
    async with connected(world, {}) as connection:
        assert (await connection.next())['status'] == 200
        connection.reading.clear()
        await world.clock.waiting(HEARTBEAT_SECONDS)
        world.clock.advance(HEARTBEAT_SECONDS)
        # The heartbeat cannot be handed over.
        await asyncio.wait_for(connection.blocked.wait(), 5)
        world.hub.shut_down()
        await world.clock.waiting(CLOSE_GRACE_SECONDS)
        assert world.hub.open_count == 1
        world.clock.advance(CLOSE_GRACE_SECONDS)
        await asyncio.wait_for(connection.done, 5)
        assert world.hub.open_count == 0


async def test_old_changes_are_deleted_at_start_and_hourly(world: World) -> None:
    """Keep changes for a day, reset cursors that miss deleted changes, and continue numbering."""

    async def kept() -> list[int]:
        async with world.factory() as db:
            return list(await db.scalars(select(ChangeRecord.seq).order_by(ChangeRecord.seq)))

    headers = await world.headers()
    await world.record()
    stale_cursor = (await world.cursor(headers))['cursor']
    await world.record()
    world.clock.advance(1)
    await world.record()
    world.clock.advance(timedelta(hours=24).total_seconds())
    purging = asyncio.create_task(world.hub.purge_periodically())
    try:
        # Each purge is over once the next one is being waited for.
        await world.clock.waiting(RETENTION_INTERVAL_SECONDS)
        assert await kept() == [3]
        reader = await world.open(headers, after=stale_cursor)
        assert resets(await reader.rest()) == ['expired']

        world.clock.advance(RETENTION_INTERVAL_SECONDS)
        await world.clock.waiting(RETENTION_INTERVAL_SECONDS)
        assert await kept() == []
        await world.record()
        assert await kept() == [4]
    finally:
        purging.cancel()
        await asyncio.gather(purging, return_exceptions=True)
