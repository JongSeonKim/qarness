"""The change stream: its open connections and the one publisher that feeds them.

A stream holds no database connection. It is checked and positioned in one short transaction, and the publisher
reads for every open stream together: the heads of their scopes, the changes of the scopes that advanced and the
sessions of the streams about to receive something. Committed writes wake it, and it polls for what a wake missed.
A poll that finds no scope advanced and no session to check is one statement outside a transaction.
"""

import asyncio

from collections import defaultdict, deque
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import TYPE_CHECKING, Protocol

from loguru import logger as log

from backend.app.console.crud import changes as changes_crud
from backend.app.console.domain import stream as rules
from backend.app.console.schema import stream as wire
from backend.app.console.service import project_access
from backend.app.user.service import sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database import commit_watch
from backend.database.db import (
    begin_autocommit,
    begin_read_snapshot,
    open_request_session,
    request_transaction,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Collection, Iterable
    from uuid import UUID

    from backend.database import AsyncSession
    from backend.database.db import SessionFactory

MAX_STREAMS = 64
QUEUE_MAX = 256
HEARTBEAT_SECONDS = 5.0
IDLE_CHECK_SECONDS = 60.0
POLL_SECONDS = 1.0
# How long an ending stream may take to hand over its last bytes to a client that stopped reading.
CLOSE_GRACE_SECONDS = 5.0
RETENTION = timedelta(seconds=86400)
RETENTION_INTERVAL_SECONDS = 3600.0


async def position(db: AsyncSession, user_id: UUID, project_id: UUID) -> rules.Cursor:
    """Where the streams of one person and project stand in the snapshot the session reads."""
    heads = await changes_crud.read_heads(db, [('project', project_id), ('self', user_id)])
    return rules.Cursor(user_id, project_id, heads['project', project_id], heads['self', user_id])


class Clock(Protocol):
    def now(self) -> datetime: ...

    def monotonic(self) -> float: ...

    async def wait(self, event: asyncio.Event, seconds: float) -> None:
        """Return when ``event`` is set or ``seconds`` have passed."""
        ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic(self) -> float:
        return monotonic()

    async def wait(self, event: asyncio.Event, seconds: float) -> None:
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await event.wait()


@dataclass(frozen=True, slots=True)
class _Read:
    targets: list[Stream]
    heads: dict[changes_crud.Scope, int]
    found: dict[changes_crud.Scope, list[changes_crud.ChangeRow]]
    live: dict[UUID, sessions.LiveSession]
    # Streams further behind than their queue holds; their backlog was not read.
    overflowed: set[Stream]


class Stream:
    """One connection: what it still has to send and how far it has been fed."""

    def __init__(
        self,
        clock: Clock,
        *,
        session_id: UUID,
        expires_at: datetime,
        cursor: rules.Cursor,
        on_release: Callable[[Stream], None],
        refusal: wire.ResetReason | None = None,
    ) -> None:
        self._on_release = on_release
        self.session_id = session_id
        self.expires_at = expires_at
        self.user_id = cursor.user_id
        self.project_id = cursor.project_id
        # The last change queued for each scope, as a cursor.
        self.cursor = cursor
        self.checked_at: float | None = None
        self.released = False
        self._clock = clock
        # What the stream opened with. It was read with the access check and does not count as backlog.
        self._replay: deque[wire.Message] = deque()
        self._pending: deque[wire.Message] = deque()
        self._last: wire.Message | None = None
        self._closed = False
        self._ready = asyncio.Event()
        self.stopping = asyncio.Event()
        if refusal:
            self.reset(refusal)

    @property
    def positions(self) -> dict[changes_crud.Scope, int]:
        found: dict[changes_crud.Scope, int] = {}
        if self.project_id is not None:
            found['project', self.project_id] = self.cursor.project_seq
        found['self', self.user_id] = self.cursor.self_seq
        return found

    def replay(self, rows: Iterable[changes_crud.ChangeRow]) -> None:
        self._replay.extend(self._take(row) for row in rows)

    def overflows(self, incoming: int) -> bool:
        return len(self._pending) + incoming > QUEUE_MAX

    def queue(self, rows: Iterable[changes_crud.ChangeRow]) -> None:
        for row in rows:
            self._pending.append(self._take(row))
        self._ready.set()

    def _take(self, row: changes_crud.ChangeRow) -> wire.Message:
        """Advance past one change and return the message carrying it."""
        project = row.scope == 'project'
        self.cursor = replace(self.cursor, **{'project_seq' if project else 'self_seq': row.seq})
        data = wire.Change(
            scope=row.scope,
            seq=row.seq,
            type=row.type,
            entity_id=row.entity_id,
            version=row.version,
            recorded_at=row.at,
            project_id=row.id if project else None,
            generation=row.generation,
            impact=row.impact,
        )
        return wire.Message('change', data, rules.encode(self.cursor))

    def reset(self, reason: wire.ResetReason) -> None:
        """Drop what is waiting and end after telling the client to read everything again."""
        self._pending.clear()
        self._replay.clear()
        self._last = wire.Message('reset', wire.Reset(reason=reason))
        self._end()

    def close(self) -> None:
        """Drop what is waiting and end without another message."""
        self._closed = True
        self._pending.clear()
        self._replay.clear()
        self._end()

    def _end(self) -> None:
        self.stopping.set()
        self._ready.set()

    async def messages(self) -> AsyncIterator[wire.Message]:
        beat_at = self._clock.monotonic() + HEARTBEAT_SECONDS
        while not self._closed:
            if self._last is not None:
                yield self._last
                return
            remaining = (self.expires_at - self._clock.now()).total_seconds()
            if remaining <= 0:
                return
            now = self._clock.monotonic()
            if self._replay:
                yield self._replay.popleft()
            elif now >= beat_at:
                beat_at = now + HEARTBEAT_SECONDS
                yield wire.Message('heartbeat', wire.Ping(server_time=self._clock.now()))
            elif self._pending:
                yield self._pending.popleft()
            else:
                self._ready.clear()
                await self._clock.wait(self._ready, min(beat_at - now, remaining))

    async def encoded(self) -> AsyncIterator[bytes]:
        async for message in self.messages():
            yield message.encode()

    def release(self) -> None:
        """End the stream and give back its slot, once."""
        self._on_release(self)

    async def overdue(self) -> None:
        """Return once the stream has been ending for longer than its last bytes should take."""
        await self.stopping.wait()
        await self._clock.wait(asyncio.Event(), CLOSE_GRACE_SECONDS)


class ChangeStreams:
    """The streams of one application and their publisher."""

    def __init__(self, sessions_factory: SessionFactory, *, clock: Clock | None = None) -> None:
        self.clock: Clock = clock or SystemClock()
        self._factory = sessions_factory
        self._admitted = 0
        self._streams: set[Stream] = set()
        self._wake = asyncio.Event()
        self._recheck = False
        self._publisher: asyncio.Task[None] | None = None
        self._stop_watching: Callable[[], None] | None = None
        self._shut_down = False

    @property
    def open_count(self) -> int:
        return self._admitted

    async def open(
        self,
        token: str | None,
        *,
        project_id: UUID | None,
        after: str | None,
        verify: Callable[[sessions.Principal], None],
    ) -> Stream:
        """Check the session, the access and the cursor in one transaction and admit a stream.

        The caller releases the returned stream when its response ends.
        """
        if self._shut_down or self._admitted >= MAX_STREAMS:
            raise ContractFailureError('RETRY_LATER')
        self._admitted += 1
        try:
            async with request_transaction(self._factory) as db:
                await begin_read_snapshot(db)
                actor = await sessions.authenticate(db, token)
                verify(actor)
                if project_id is not None:
                    await project_access.require_qa(db, actor)
                    await project_access.project_for(db, actor, project_id)
                stream = await self._position(db, actor, project_id, after)
            if self._shut_down:
                raise ContractFailureError('RETRY_LATER')
        except BaseException:
            self._admitted -= 1
            raise
        if not stream.stopping.is_set():
            self._register(stream)
        return stream

    async def _position(
        self, db: AsyncSession, actor: sessions.Principal, project_id: UUID | None, after: str | None
    ) -> Stream:
        user = actor.account.id
        scopes: list[changes_crud.Scope] = [('self', user)]
        if project_id is not None:
            scopes.insert(0, ('project', project_id))
        heads = await changes_crud.read_heads(db, scopes)
        head = rules.Cursor(user, project_id, heads.get(('project', project_id), 0), heads['self', user])

        def stream(cursor: rules.Cursor, refusal: wire.ResetReason | None = None) -> Stream:
            return Stream(
                self.clock,
                session_id=actor.session.id,
                expires_at=actor.session.expires_at,
                cursor=cursor,
                on_release=self._release,
                refusal=refusal,
            )

        if after is None:
            return stream(head)
        cursor = rules.decode(after)
        # A cursor of another person or project is no position in this stream.
        if cursor is not None and (cursor.user_id, cursor.project_id) != (user, project_id):
            cursor = None
        behind: dict[changes_crud.Scope, int] = {}
        for scope in scopes:
            seq = cursor.seq_of(scope[0]) if cursor else 0
            oldest = await changes_crud.oldest_after(db, scope, seq) if cursor and seq < heads[scope] else None
            decision = rules.resume(matches=cursor is not None, after=seq, oldest=oldest, head=heads[scope])
            if decision == 'replay':
                behind[scope] = seq
            elif decision != 'continue':
                return stream(head, refusal=decision)
        assert cursor is not None
        opened = stream(cursor)
        if behind:
            rows = await changes_crud.read_changes(db, behind)
            if len(rows) != sum(heads[scope] - seq for scope, seq in behind.items()):
                return stream(head, refusal='gap')
            rows.sort(key=lambda row: (row.scope != 'project', row.seq))
            opened.replay(rows)
        return opened

    def _release(self, stream: Stream) -> None:
        """Give back the slot of a stream whose response has ended."""
        if stream.released:
            return
        stream.released = True
        stream.close()
        self._streams.discard(stream)
        self._admitted -= 1
        if not self._streams:
            self._unwatch()
            self._wake.set()

    def shut_down(self) -> None:
        """End every stream and admit no more, so that the server can stop."""
        self._shut_down = True
        for stream in tuple(self._streams):
            stream.close()
        self._wake.set()

    async def aclose(self) -> None:
        self.shut_down()
        self._unwatch()
        if self._publisher is not None:
            self._publisher.cancel()
            with suppress(asyncio.CancelledError):
                await self._publisher

    def _register(self, stream: Stream) -> None:
        self._streams.add(stream)
        if self._stop_watching is None:
            self._stop_watching = commit_watch.watch(self._committed)
        if self._publisher is None or self._publisher.done():
            self._publisher = asyncio.create_task(self._publish_while_open())
        self._wake.set()

    def _unwatch(self) -> None:
        if self._stop_watching is not None:
            self._stop_watching()
            self._stop_watching = None

    def _committed(self, tables: frozenset[str]) -> None:
        if tables & sessions.ACCESS_TABLES:
            self._recheck = True
        if self._recheck or 'change' in tables:
            self._wake.set()

    async def _publish_while_open(self) -> None:
        while self._streams:
            self._wake.clear()
            try:
                await self.publish()
            except Exception as exc:
                log.warning('Could not publish changes ({})', type(exc).__name__)
            if self._streams:
                await self.clock.wait(self._wake, POLL_SECONDS)

    async def publish(self) -> None:
        """Queue what the open streams have not had, after checking who is about to receive it."""
        for stream in self._streams:
            if stream.expires_at <= self.clock.now():
                stream.close()
        streams = [stream for stream in self._streams if not stream.stopping.is_set()]
        if not streams:
            return
        recheck, self._recheck = self._recheck, False
        now = self.clock.monotonic()
        try:
            read = await self._read(streams, recheck=recheck, now=now)
        except BaseException:
            self._recheck |= recheck
            raise
        if read is None:
            return
        for stream in read.targets:
            if not stream.stopping.is_set():
                self._feed(stream, read, now)

    async def _read(self, streams: list[Stream], *, recheck: bool, now: float) -> _Read | None:
        """Read for all streams from one snapshot: heads, the changes behind them and the sessions to check.

        Return ``None``, without opening the snapshot, when no scope advanced and no session is due.
        """
        scopes = {scope for item in streams for scope in item.positions}
        idle = {item for item in streams if item.checked_at is None or now - item.checked_at >= IDLE_CHECK_SECONDS}
        if not recheck and not idle:
            heads = await self._peek_heads(scopes)
            if not any(heads[scope] > seq for item in streams for scope, seq in item.positions.items()):
                return None
        async with request_transaction(self._factory) as db:
            await begin_read_snapshot(db)
            heads = await changes_crud.read_heads(db, scopes)
            behind: dict[changes_crud.Scope, int] = {}
            targets = []
            overflowed: set[Stream] = set()
            for stream in streams:
                advanced = {scope: seq for scope, seq in stream.positions.items() if heads[scope] > seq}
                if advanced or recheck or stream in idle:
                    targets.append(stream)
                if stream.overflows(sum(heads[scope] - seq for scope, seq in advanced.items())):
                    overflowed.add(stream)
                    continue
                for scope, seq in advanced.items():
                    behind[scope] = min(seq, behind.get(scope, seq))
            found: defaultdict[changes_crud.Scope, list[changes_crud.ChangeRow]] = defaultdict(list)
            for row in await changes_crud.read_changes(db, behind) if behind else []:
                found[row.scope, row.id].append(row)
            live = await sessions.live_sessions(db, [item.session_id for item in targets]) if targets else {}
        return _Read(targets, heads, found, live, overflowed)

    async def _peek_heads(self, scopes: Collection[changes_crud.Scope]) -> dict[changes_crud.Scope, int]:
        async with open_request_session(self._factory) as db:
            await begin_autocommit(db)
            return await changes_crud.read_heads(db, scopes)

    def _feed(self, stream: Stream, read: _Read, now: float) -> None:
        session = read.live.get(stream.session_id)
        if session is None or session.account_id != stream.user_id:
            stream.close()
            return
        if stream.project_id is not None and not session.reads(stream.project_id):
            stream.reset('scope_changed')
            return
        stream.checked_at = now
        if stream in read.overflowed:
            stream.close()
            return
        rows: list[changes_crud.ChangeRow] = []
        # Project changes first, then personal ones.
        for scope, seq in stream.positions.items():
            behind = read.heads[scope] - seq
            if behind <= 0:
                continue
            new = [row for row in read.found.get(scope, []) if row.seq > seq]
            if len(new) != behind:
                stream.reset('expired' if not new or new[0].seq > seq + 1 else 'gap')
                return
            rows += new
        if rows:
            stream.queue(rows)

    async def purge_expired(self) -> None:
        """Delete the changes kept longer than the stream replays them. The sequence numbers stay."""
        async with request_transaction(self._factory) as db:
            await changes_crud.delete_recorded_before(db, self.clock.now() - RETENTION)

    async def purge_periodically(self) -> None:
        while True:
            try:
                await self.purge_expired()
            except Exception as exc:
                log.warning('Could not delete old changes ({})', type(exc).__name__)
            await self.clock.wait(asyncio.Event(), RETENTION_INTERVAL_SECONDS)


async def subscribe(
    streams: ChangeStreams,
    token: str | None,
    *,
    project_id: UUID | None,
    after: str | None,
    verify: Callable[[sessions.Principal], None],
) -> Stream:
    """Open one stream of the application."""
    return await streams.open(token, project_id=project_id, after=after, verify=verify)
