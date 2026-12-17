import asyncio
import os

from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from backend.app.release.service import checks
from backend.core.isolation_checks import IsolationRecorder
from backend.core.isolation_journal import CHECKPOINT, Checkpoint, Journal
from tests.support.isolation_contract import CASES, EPOCH, minute

if TYPE_CHECKING:
    from pathlib import Path

    from backend.app.release.domain.checks import Coverage, Purpose

pytestmark = pytest.mark.unit


async def _arrivals(recorder: IsolationRecorder, arrivals: list[list]) -> None:
    for ms, kind, request_id, attempts in arrivals:
        point = EPOCH + timedelta(milliseconds=ms)
        for _ in range(attempts):
            recorder.observe(kind, point, UUID(request_id))
        await recorder.flush(point)


@pytest.mark.parametrize(('ms', 'kind', 'request_id', 'attempts'), CASES['isolation_arrivals'])
async def test_arrival_immediately_journals_only_the_first(
    tmp_path: Path, ms: int, kind: checks.RejectionKind, request_id: str, attempts: int
) -> None:
    """Exercise every arrival row and coalesce simultaneous attempts before touching the journal."""
    point = EPOCH + timedelta(milliseconds=ms)
    recorder = IsolationRecorder(tmp_path, 'test', now=lambda: point)
    await recorder.initialize()
    await _arrivals(recorder, [[ms, kind, request_id, attempts]])
    records = [row for _, _, row in recorder.batch()]
    assert [(row.request_id, row.checked_at, row.phase, row.count) for row in records] == [
        (UUID(request_id), point, 'first', 1)
    ]
    recorder.close()


@pytest.mark.parametrize(('start', 'kind', 'first_id', 'first_count', 'repeat_count'), CASES['isolation_windows'])
async def test_window_vectors(
    tmp_path: Path, start: int, kind: checks.RejectionKind, first_id: str, first_count: int, repeat_count: int | None
) -> None:
    """Reconcile all arrivals and close the final window without another HTTP request."""
    recorder = IsolationRecorder(tmp_path, 'test', now=lambda: EPOCH)
    await recorder.initialize()
    await _arrivals(recorder, CASES['isolation_arrivals'])
    await recorder.flush(minute(180))
    rows = [row for _, _, row in recorder.batch() if row.kind == kind and row.window_start == minute(start)]
    assert {row.request_id for row in rows} == {UUID(first_id)}
    assert {row.window_end for row in rows} == {minute(start + 60)}
    assert rows[0].checked_at >= minute(start) and rows[0].checked_at < minute(start + 60)
    assert {row.phase: row.count for row in rows} == (
        {'first': first_count, 'repeat': repeat_count} if repeat_count is not None else {'first': first_count}
    )
    if repeat_count is not None:
        assert rows[-1].checked_at == minute(start + 60)
    recorder.close()


@pytest.mark.parametrize(('blocked', 'windows', 'retained', 'start', 'end', 'markers'), CASES['isolation_pressure'])
async def test_isolation_pressure_vectors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    blocked: str,
    windows: int,
    retained: int,
    start: int | None,
    end: int | None,
    markers: int,
) -> None:
    """Exercise both bounded buffers and recover the suppressed range at a UTC minute boundary."""
    monkeypatch.setattr(os, 'fsync', lambda _descriptor: None)  # Exercise real layout without thousands of syncs.
    recorder = IsolationRecorder(tmp_path, 'test', now=lambda: EPOCH)
    await recorder.initialize()
    state = recorder.kinds['database_instance']
    for index in range(windows):
        point = minute(60 * index)
        recorder.observe('database_instance', point, uuid4())
        if blocked == 'database':
            await recorder.flush(point)
        assert len(state.pending) <= 2
    if blocked == 'database' and start is not None:
        # Confirm one prior commit so space for the next window is available again.
        slot, first = next(state.records())
        assert first.window_start == EPOCH
        state.acknowledged.add((slot, 'first'))
    await recorder.flush(minute(60 * windows))
    rows = [row for _, row in state.records()]
    reclaimed = int(blocked == 'database' and start is not None)
    assert sum(row.phase == 'first' for row in rows) + reclaimed == retained
    suppressed = [row for row in rows if row.phase == 'suppressed']
    assert len(suppressed) == markers
    if markers:
        assert start is not None and end is not None
        assert (suppressed[0].window_start, suppressed[0].window_end, suppressed[0].count) == (
            minute(start),
            minute(end),
            None,
        )
        recorder.observe('database_instance', minute(end), uuid4())
        await recorder.flush(minute(end))
        restored = [row for _, row in state.records() if row.window_start == minute(end)]
        assert [row.phase for row in restored] == ['first']
    # Backpressure for one kind cannot consume another kind's reserved space.
    other_at = minute(60 * windows)
    recorder.observe('legacy_cookie', other_at, uuid4())
    await recorder.flush(other_at)
    assert len(list(recorder.kinds['legacy_cookie'].records())) == 1
    files = await asyncio.to_thread(lambda: list(tmp_path.rglob('*.journal')))
    sizes = [path.stat().st_size for path in files]
    assert sizes == [2 * 1024 * 1024] * 4
    assert sum(sizes) == 8 * 1024 * 1024
    recorder.close()


async def test_suppression_ends_only_at_the_next_window_boundary(tmp_path: Path) -> None:
    """Keep new requests suppressed for the rest of the minute after the writer recovers."""
    recorder = IsolationRecorder(tmp_path, 'test', now=lambda: EPOCH)
    await recorder.initialize()
    state = recorder.kinds['legacy_cookie']
    try:
        # The stalled writer has room for two windows. The third starts suppression.
        for seconds in (0, 60, 120):
            recorder.observe('legacy_cookie', minute(seconds), uuid4())
        await recorder.flush(minute(120))

        # The writer has drained both windows by the middle of the suppressed minute.
        await recorder.flush(minute(150))
        recorder.observe('legacy_cookie', minute(151), uuid4())
        last_in_window = minute(180) - timedelta(microseconds=1)
        recorder.observe('legacy_cookie', last_in_window, uuid4())
        await recorder.flush(last_in_window)
        assert [row.window_start for _, row in state.records() if row.phase == 'first'] == [EPOCH, minute(60)]
        assert all(row.phase != 'suppressed' for _, row in state.records())

        resumed = uuid4()
        recorder.observe('legacy_cookie', minute(180), resumed)
        await recorder.flush(minute(180))
        assert [
            (row.phase, row.window_start, row.window_end, row.count)
            for _, row in state.records()
            if row.window_start >= minute(120)
        ] == [
            ('suppressed', minute(120), minute(180), None),
            ('first', minute(180), minute(240), 1),
        ]
        assert next(row.request_id for _, row in state.records() if row.window_start == minute(180)) == resumed
    finally:
        recorder.close()


@pytest.mark.parametrize(('purpose', 'state', 'first', 'crossed', 'presence', 'result'), CASES['isolation_coverage'])
def test_isolation_verification_outcome(
    purpose: Purpose, state: Coverage, *, first: bool, crossed: bool, presence: str, result: str
) -> None:
    """Never count silence in an unverified window as a verified zero."""
    assert checks.assess_coverage(purpose, state, first=first, crossed=crossed) == (presence, result)


async def test_first_owner_restored_inside_same_window(tmp_path: Path) -> None:
    """A restart within the minute keeps the first request and marks additional counts as a lower bound."""
    owner = uuid4()
    first = IsolationRecorder(tmp_path, 'test', now=lambda: EPOCH)
    await first.initialize()
    first.observe('legacy_cookie', EPOCH, owner)
    await first.flush(EPOCH)
    first.observe('legacy_cookie', minute(1), uuid4())  # Lost before the repeat sync.
    first.close()
    recovered = IsolationRecorder(tmp_path, 'test', now=lambda: minute(2))
    await recovered.initialize()
    recovered.observe('legacy_cookie', minute(3), uuid4())
    await recovered.flush(minute(60))
    state = recovered.kinds['legacy_cookie']
    rows = [row for _, row in state.records()]
    assert [(row.request_id, row.phase, row.count) for row in rows] == [(owner, 'first', 1), (owner, 'repeat', 1)]
    checkpoint = state.journal.get(CHECKPOINT)
    assert isinstance(checkpoint, Checkpoint)
    assert checkpoint.unverified == ((int(EPOCH.timestamp()), int(minute(60).timestamp())),)
    assert (
        state.coverage(int(EPOCH.timestamp()), minute(60), database_verified=True, database_suppressed=False)
        == 'unverified'
    )
    recovered.close()


async def test_torn_repeat_preserves_the_synced_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Recover the first frame when the newer repeat frame was interrupted during writing."""
    from backend.core import isolation_journal

    owner = uuid4()
    recorder = IsolationRecorder(tmp_path, 'test', now=lambda: EPOCH)
    await recorder.initialize()
    recorder.observe('legacy_cookie', EPOCH, owner)
    await recorder.flush(EPOCH)
    recorder.observe('legacy_cookie', minute(1), uuid4())
    pwrite = os.pwrite

    def tear_repeat(descriptor: int, frame: bytes, offset: int) -> int:
        if offset == isolation_journal.WINDOWS.start * 2 * isolation_journal._FRAME_BYTES:
            return pwrite(descriptor, frame[:18], offset)
        return pwrite(descriptor, frame, offset)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'pwrite', tear_repeat)
        await recorder.flush(minute(60))

    recorder.close()
    recovered = IsolationRecorder(tmp_path, 'test', now=lambda: minute(61))
    await recovered.initialize()
    rows = [row for _, row in recovered.kinds['legacy_cookie'].records()]
    assert [(row.request_id, row.phase, row.count) for row in rows] == [(owner, 'first', 1)]
    checkpoint = recovered.kinds['legacy_cookie'].journal.get(CHECKPOINT)
    assert isinstance(checkpoint, Checkpoint) and checkpoint.unverified
    recovered.close()


async def test_replay_retry_caps_delay_at_sixty_seconds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Retry a DB outage with the prescribed backoff and resume as soon as a write succeeds."""
    from unittest.mock import AsyncMock

    from backend.core import isolation_checks

    retries: list[float] = []
    stopped = asyncio.CancelledError()
    recorder = IsolationRecorder(tmp_path, 'test', now=lambda: EPOCH)
    pending = AsyncMock(side_effect=[False] * 8 + [True, False, stopped])

    monkeypatch.setattr(isolation_checks, 'replay_batch', pending)
    monkeypatch.setattr(asyncio, 'sleep', AsyncMock(side_effect=retries.append))
    with pytest.raises(asyncio.CancelledError):
        await isolation_checks.run_replay(AsyncMock(), 'test', recorder)
    assert retries == [1, 2, 4, 8, 16, 32, 60, 60, 1]


async def test_journal_refuses_a_file_over_two_mib(tmp_path: Path) -> None:
    """Keep the 2 MiB cap independent of the implementation's sizing constant."""
    file = tmp_path / 'legacy_cookie.journal'
    with file.open('wb') as existing:
        existing.truncate(2 * 1024 * 1024 + 1)
    journal = Journal(file, notify=lambda: None)
    try:
        with pytest.raises(OSError, match='exceeds its fixed size'):
            await journal.load()
    finally:
        journal.close()
