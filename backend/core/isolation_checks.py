import asyncio
import math

from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import msgspec

from backend.app.release.service import checks
from backend.app.system.service import audit, installation
from backend.common.log import log
from backend.core.isolation_journal import (
    CHECKPOINT,
    GAPS,
    OPEN_GAP,
    WINDOWS,
    WINDOW_SECONDS,
    Checkpoint,
    Gap,
    Journal,
    Window,
)
from backend.database.db import request_transaction
from backend.database.errors import DatabaseOperationError
from backend.utils.trace_id import get_request_trace_id

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.database import AsyncSession

_PENDING_LIMIT = 2
_BATCH_SIZE = 64
_RETRY_MAX = 60
_COUNT_MAX = 2**63 - 1


def _boundary(at: datetime) -> int:
    return math.floor(at.timestamp() / WINDOW_SECONDS) * WINDOW_SECONDS


def _ceil_boundary(at: datetime) -> int:
    return math.ceil(at.timestamp() / WINDOW_SECONDS) * WINDOW_SECONDS


def _utc(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def _unverified_intervals(previous: tuple[tuple[int, int], ...], start: int, end: int) -> tuple[tuple[int, int], ...]:
    ranges = list(previous)
    if start < end:
        ranges.append((start, end))
    merged: list[tuple[int, int]] = []
    for left, right in sorted(ranges):
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
        else:
            merged.append((left, right))
    if len(merged) > 8:
        # Preserve the newest gaps exactly and conservatively retain older uncertainty.
        merged = [(merged[0][0], merged[1][1]), *merged[2:]]
    return tuple(merged)


@dataclass(slots=True)
class PendingWindow:
    first: Window
    repeats: int = 0
    slot: int | None = None


class KindJournal:
    def __init__(self, kind: checks.RejectionKind, journal: Journal) -> None:
        self.kind = kind
        self.journal = journal
        self.pending: deque[PendingWindow] = deque()
        self.gap: Gap | None = None
        self.closing_gap: Gap | None = None
        self.blocked_until = 0
        self.resume_at: int | None = None
        self.acknowledged: set[tuple[int, str]] = set()
        self.initialized = False
        self.last_alarm: int | None = None

    def observe(self, at: datetime, request_id: UUID) -> bool:
        start = _boundary(at)
        for pending in self.pending:
            if pending.first.start == start:
                pending.repeats = min(pending.repeats + 1, _COUNT_MAX)
                return False
        if (self.gap is not None and (self.resume_at is None or start < self.resume_at)) or len(
            self.pending
        ) >= _PENDING_LIMIT:
            return self.suppress(start, at)
        self.pending.append(PendingWindow(Window(start, at, request_id)))
        return True

    def suppress(self, start: int, at: datetime) -> bool:
        fresh = self.gap is None or start < self.gap.start
        if fresh:
            self.gap = Gap(start, at, uuid4())
        self.blocked_until = max(self.blocked_until, start + WINDOW_SECONDS)
        self.resume_at = None
        return fresh

    async def initialize(self, now: datetime) -> None:
        damaged = await self.journal.load()
        boundary = _boundary(now)
        stored = self.journal.get(CHECKPOINT)
        checkpoint = stored if isinstance(stored, Checkpoint) else Checkpoint(boundary, boundary, False)
        start = checkpoint.verified_until
        end = boundary + WINDOW_SECONDS if checkpoint.dirty else _ceil_boundary(now)
        if damaged:
            start = min(start, boundary - WINDOW_SECONDS)
            end = max(end, boundary + WINDOW_SECONDS)
        intervals = _unverified_intervals(checkpoint.unverified, start, end)

        gap = self.journal.get(OPEN_GAP)
        if isinstance(gap, Gap):
            # A crash after copying the gap into a closed slot can leave both copies.
            closed = next(
                (entry for entry in self.entries() if isinstance(entry[1], Gap) and entry[1].start == gap.start), None
            )
            if closed is None:
                if self.gap is None or gap.start <= self.gap.start:
                    self.gap = gap
                self.blocked_until = max(self.blocked_until, _ceil_boundary(now))
            else:
                await self.journal.put(OPEN_GAP, None)

        for index, entry in self.entries():
            if not isinstance(entry, Window) or entry.repeats is not None:
                continue
            pending = next((window for window in self.pending if window.first.start == entry.start), None)
            if pending is not None:
                pending.first, pending.slot = entry, index
                pending.repeats = min(pending.repeats + 1, _COUNT_MAX)
            elif entry.start < boundary:
                await self.journal.put(index, msgspec.structs.replace(entry, repeats=0))
            else:
                self.pending.appendleft(PendingWindow(entry, slot=index))

        await self.journal.put(CHECKPOINT, msgspec.structs.replace(checkpoint, dirty=True, unverified=intervals))
        self.initialized = True

    def entries(self) -> Iterator[tuple[int, Window | Gap]]:
        for index, (_, entry) in self.journal.slots.items():
            if isinstance(entry, Window) or (isinstance(entry, Gap) and index in GAPS):
                yield index, entry

    def records(self) -> Iterator[tuple[int, checks.RejectionRecord]]:
        for index, entry in sorted(self.entries(), key=lambda row: row[1].start):
            since = _utc(entry.start)
            if isinstance(entry, Window):
                until = _utc(entry.start + WINDOW_SECONDS)
                if (index, 'first') not in self.acknowledged:
                    yield index, checks.RejectionRecord(self.kind, entry.request_id, since, until, 'first', entry.at, 1)
                if entry.repeats and (index, 'repeat') not in self.acknowledged:
                    yield (
                        index,
                        checks.RejectionRecord(
                            self.kind, entry.request_id, since, until, 'repeat', until, entry.repeats
                        ),
                    )
            elif entry.end is not None and (index, 'suppressed') not in self.acknowledged:
                yield (
                    index,
                    checks.RejectionRecord(
                        self.kind, entry.request_id, since, _utc(entry.end), 'suppressed', entry.at, None
                    ),
                )

    async def reclaim(self) -> None:
        # First records in still-open windows retain their reserved repeat slot.
        for index, entry in list(self.entries()):
            if isinstance(entry, Window):
                committed = (
                    entry.repeats is not None
                    and (index, 'first') in self.acknowledged
                    and (entry.repeats == 0 or (index, 'repeat') in self.acknowledged)
                )
            else:
                open_gap = self.journal.get(OPEN_GAP)
                committed = (index, 'suppressed') in self.acknowledged and not (
                    isinstance(open_gap, Gap) and open_gap.start == entry.start
                )
            if committed:
                await self.journal.put(index, None)
                self.acknowledged.difference_update((index, phase) for phase in ('first', 'repeat', 'suppressed'))

    async def _write_gap(self, now: datetime) -> None:
        if self.closing_gap is not None:
            await self._sync_closed_gap()
        gap = self.gap
        if gap is None:
            return
        if self.journal.get(OPEN_GAP) != gap:
            await self.journal.put(OPEN_GAP, gap)
        if (
            self.journal.free_slot(GAPS) is None
            or self.journal.free_slot(WINDOWS) is None
            or len(self.pending) >= _PENDING_LIMIT
        ):
            return
        resume = max(self.blocked_until, _ceil_boundary(now)) if self.resume_at is None else self.resume_at
        self.resume_at = resume
        if _boundary(now) >= resume:
            self.closing_gap = msgspec.structs.replace(gap, end=resume)
            self.gap, self.resume_at, self.blocked_until = None, None, 0
            await self._sync_closed_gap()

    async def _sync_closed_gap(self) -> None:
        gap = self.closing_gap
        assert gap is not None
        # Keep the open marker through the closed interval's sync. A fresh interval can open meanwhile.
        if not any(entry == gap for _, entry in self.entries()):
            slot = self.journal.free_slot(GAPS)
            assert slot is not None
            await self.journal.put(slot, gap)
        await self.journal.put(OPEN_GAP, None)
        self.closing_gap = None

    def coverage(
        self, start: int, now: datetime, *, database_verified: bool, database_suppressed: bool
    ) -> checks.Coverage:
        if start >= _boundary(now):
            return 'open'
        if database_suppressed or (self.gap is not None and start >= self.gap.start):
            return 'suppressed'
        closing = self.closing_gap
        if (closing is not None and closing.end is not None and closing.start <= start < closing.end) or any(
            isinstance(entry, Gap) and entry.end is not None and entry.start <= start < entry.end
            for _, entry in self.entries()
        ):
            return 'suppressed'
        saved = self.journal.get(CHECKPOINT)
        if (
            not isinstance(saved, Checkpoint)
            or start < saved.observed_from
            or any(gap_start <= start < gap_end for gap_start, gap_end in saved.unverified)
        ):
            return 'unverified'
        if (
            not database_verified
            or start >= saved.verified_until
            or any(row.window_start == _utc(start) for _, row in self.records())
        ):
            return 'pending'
        return 'verified'

    async def flush(self, now: datetime, *, stopping: bool = False) -> None:
        if not self.initialized:
            await self.initialize(now)
        await self.reclaim()
        boundary = _boundary(now)
        while self.pending:
            item = self.pending[0]
            first = item.first
            closed = first.start < boundary
            if item.slot is None:
                slot = self.journal.free_slot(WINDOWS)
                if slot is None:
                    self.suppress(first.start, first.at)
                    self.pending.popleft()
                    continue
                await self.journal.put(slot, msgspec.structs.replace(first, repeats=item.repeats) if closed else first)
                item.slot = slot
            elif closed:
                await self.journal.put(item.slot, msgspec.structs.replace(first, repeats=item.repeats))
            if not closed:
                break
            self.pending.popleft()
        await self._write_gap(now)

        checkpoint = self.journal.get(CHECKPOINT)
        assert isinstance(checkpoint, Checkpoint)
        verified_until = min(boundary, self.gap.start) if self.gap is not None else boundary
        desired = msgspec.structs.replace(
            checkpoint, verified_until=verified_until, dirty=not stopping or bool(self.pending or self.gap)
        )
        if desired != checkpoint:
            await self.journal.put(CHECKPOINT, desired)

    def write_failed(self, now: datetime) -> None:
        unsynced = [window for window in self.pending if window.slot is None]
        if unsynced:
            for window in unsynced:
                self.suppress(window.first.start, window.first.at)
            self.pending = deque(window for window in self.pending if window.slot is not None)
        else:
            self.suppress(_boundary(now), now)
        boundary = _boundary(now)
        if self.last_alarm != boundary:
            log.error('Isolation journal synchronization failed for {}', self.kind)
            self.last_alarm = boundary


class IsolationRecorder:
    def __init__(self, root: Path, instance_id: str, *, now: Callable[[], datetime]) -> None:
        self.now = now
        directory = root / sha256(instance_id.encode()).hexdigest()
        self.changed = asyncio.Event()
        self.written = asyncio.Event()
        self.kinds = {
            kind: KindJournal(kind, Journal(directory / f'{kind}.journal', notify=self.written.set))
            for kind in checks.TARGETS
        }
        self.stopping = False
        self.cursor = 0

    def report(self, kind: checks.RejectionKind) -> None:
        trace = get_request_trace_id()
        self.observe(kind, self.now(), UUID(trace) if trace else uuid4())

    def observe(self, kind: checks.RejectionKind, at: datetime, request_id: UUID) -> None:
        if self.kinds[kind].observe(at, request_id):
            self.changed.set()

    async def initialize(self) -> None:
        now = self.now()
        for state in self.kinds.values():
            try:
                await state.initialize(now)
            except OSError:
                state.write_failed(now)

    def close(self) -> None:
        for state in self.kinds.values():
            state.journal.close()

    async def flush(self, now: datetime, *, stopping: bool = False) -> None:
        for state in self.kinds.values():
            try:
                await state.flush(now, stopping=stopping)
            except OSError:
                state.write_failed(now)

    async def run_writer(self) -> None:
        while not self.stopping:
            self.changed.clear()
            await self.flush(self.now())
            self.written.set()
            try:
                await asyncio.wait_for(self.changed.wait(), timeout=1)
            except TimeoutError:
                pass
        await self.flush(self.now(), stopping=True)

    def stop(self) -> None:
        self.stopping = True
        self.changed.set()

    def batch(self) -> list[tuple[KindJournal, int, checks.RejectionRecord]]:
        kinds = list(self.kinds.values())
        streams = deque((state, state.records()) for state in (kinds[self.cursor :] + kinds[: self.cursor]))
        self.cursor = (self.cursor + 1) % len(kinds)
        result = []
        while streams and len(result) < _BATCH_SIZE:
            state, records = streams.popleft()
            row = next(records, None)
            if row is not None:
                index, record = row
                result.append((state, index, record))
                streams.append((state, records))
        return result


async def store_rejections(
    sessions: async_sessionmaker[AsyncSession], instance_id: str, records: list[checks.RejectionRecord]
) -> bool:
    async with request_transaction(sessions) as db:
        if await installation.read_installation(db, lock=True) != instance_id:
            return False
        for row in records:
            if await checks.record_rejection(db, row):
                audit.record_isolation_rejection(
                    db,
                    kind=row.kind,
                    target=row.target,
                    request_id=row.request_id,
                    at=row.checked_at,
                    window_start=row.window_start,
                    window_end=row.window_end,
                    phase=row.phase,
                    count=row.count,
                )
    return True


async def replay_batch(
    sessions: async_sessionmaker[AsyncSession], instance_id: str, recorder: IsolationRecorder
) -> bool | None:
    batch = recorder.batch()
    if not batch:
        return None
    async with asyncio.timeout(3):
        if not await store_rejections(sessions, instance_id, [row for _, _, row in batch]):
            return False
    for state, slot, record in batch:
        state.acknowledged.add((slot, record.phase))
    recorder.changed.set()
    return True


async def run_replay(sessions: async_sessionmaker[AsyncSession], instance_id: str, recorder: IsolationRecorder) -> None:
    delay = 1
    while True:
        recorder.written.clear()
        try:
            result = await replay_batch(sessions, instance_id, recorder)
        except DatabaseOperationError, TimeoutError:
            result = False
        if result is False:
            await asyncio.sleep(delay)
            delay = min(delay * 2, _RETRY_MAX)
        else:
            delay = 1
            if result is None:
                await recorder.written.wait()
