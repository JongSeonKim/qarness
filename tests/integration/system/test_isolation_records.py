import asyncio
import operator
import os
import sys

from io import BytesIO
from threading import Event
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest

from botocore.exceptions import ClientError
from sqlalchemy import func, select

from backend.app.release.model import ReleaseCheck
from backend.app.release.service import checks
from backend.app.system.model import Audit, Installation
from backend.app.user.service.bootstrap import add_human
from backend.core import isolation_checks, isolation_journal, registrar
from tests.support.console_accounts import API, ORIGIN, assert_contract_error
from tests.support.isolation_contract import CASES, EPOCH, minute

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path
    from typing import BinaryIO

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


async def _installation(sessions: async_sessionmaker[AsyncSession], instance_id: str) -> None:
    async with sessions.begin() as db:
        (await db.get_one(Installation, True)).instance_id = instance_id


def _record(kind: checks.RejectionKind, request_id: UUID) -> checks.RejectionRecord:
    return checks.RejectionRecord(kind, request_id, EPOCH, minute(60), 'first', EPOCH, 1)


async def _assert_matching_audit(sessions: async_sessionmaker[AsyncSession], expected: int) -> None:
    async with sessions() as db:
        checks_rows = (await db.scalars(select(ReleaseCheck))).all()
        audits = (
            await db.scalars(
                select(Audit).where(Audit.event.in_(['stack_isolation_rejected', 'stack_isolation_suppressed']))
            )
        ).all()
    assert len(checks_rows) == len(audits) == expected
    by_window = {(row.reason_code, row.details['window_start'], row.details['phase']): row for row in audits}
    for row in checks_rows:
        event = 'stack_isolation_suppressed' if row.phase == 'suppressed' else 'stack_isolation_rejected'
        expected_details = {
            'target': row.target,
            'window_start': row.window_start.isoformat(),
            'window_end': row.window_end.isoformat(),
            'phase': row.phase,
            'count': row.count,
        }
        match = by_window[row.kind.upper(), row.window_start.isoformat(), row.phase]
        assert match.details == expected_details
        assert (match.event, match.reason_code, match.request_id, match.at) == (
            event,
            row.kind.upper(),
            row.request_id,
            row.checked_at,
        )
        assert (match.source, match.subject_type, match.outcome) == ('system', 'instance', 'rejected')


@pytest.mark.parametrize('index', range(len(CASES['isolation_rejections'])))
async def test_isolation_replay_vectors(index: int, isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Replay a progressively longer prefix to check ownership and window-level duplicate suppression."""
    instance_id = registrar.settings.INSTANCE_ID
    for request_id, kind, own, _ in CASES['isolation_rejections'][: index + 1]:
        await _installation(isolated_db, instance_id if own else 'foreign-fixture')
        assert (
            await isolation_checks.store_rejections(isolated_db, instance_id, [_record(kind, UUID(request_id))]) is own
        )
    await _assert_matching_audit(isolated_db, CASES['isolation_rejections'][index][3])
    if index > 0:
        async with isolated_db() as db:
            first = (await db.scalars(select(ReleaseCheck).where(ReleaseCheck.kind == 'database_instance'))).one()
        assert first.request_id == UUID(CASES['isolation_rejections'][1][0])


@pytest.mark.parametrize(('db_state', 'probe', 'status', 'kind'), CASES['isolation_readiness'])
async def test_isolation_readiness_vectors(
    isolated_db: async_sessionmaker[AsyncSession], db_state: str, probe: str, status: int, kind: str | None
) -> None:
    """Observe the real gate and S3 marker reader, including the branch that skips the probe."""
    instance_id = registrar.settings.INSTANCE_ID
    async with isolated_db.begin() as db:
        await add_human(db, email='owner@example.org', hashed_password='fixture', role='admin')
    if db_state != 'own':
        await _installation(isolated_db, 'foreign-fixture')
    storage = Mock()
    body = {
        'marker_matches': instance_id.encode(),
        'marker_invalid': b'\xff',
        'marker_mismatch': b'foreign-fixture',
    }.get(probe)
    if body is not None:
        storage.get_object.side_effect = lambda **_kw: {'Body': BytesIO(body)}
    elif probe in {'marker_missing', 'unreadable', 'timeout'}:
        storage.get_object.side_effect = {
            'marker_missing': ClientError({'Error': {'Code': 'NoSuchKey'}}, 'GetObject'),
            'unreadable': ClientError({'Error': {'Code': 'AccessDenied'}}, 'GetObject'),
            'timeout': TimeoutError(),
        }[probe]
    app = registrar.register_app(evidence_client=storage)
    recorder = app.state.isolation_recorder
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        response = await client.get('/ready')
        assert response.status_code == status
        assert response.json()['state'] == ('ready' if status == 200 else 'unavailable')
        if status == 503:
            denied = await client.get(f'{API}/me')
            assert denied.status_code == 503 and denied.json()['code'] == 'UNAVAILABLE'
    if probe == 'not_checked':
        storage.get_object.assert_not_called()
    else:
        assert storage.get_object.call_count == (1 if status == 200 else 2)
        assert storage.get_object.call_args.kwargs['Key'] == registrar.installation.EVIDENCE_INSTANCE_MARKER
    observed = [value for value, state in recorder.kinds.items() if state.pending]
    assert observed == ([kind] if kind else [])


@pytest.mark.parametrize(('stage', 'first', 'repeat', 'verdict'), CASES['isolation_restart'])
async def test_isolation_restart_vectors(
    tmp_path: Path,
    isolated_db: async_sessionmaker[AsyncSession],
    stage: str,
    first: int,
    repeat: int | None,
    verdict: str,
) -> None:
    """Reopen actual fixed-size files and retry a transaction committed before acknowledgement."""
    instance_id = registrar.settings.INSTANCE_ID
    recorder = isolation_checks.IsolationRecorder(tmp_path, instance_id, now=lambda: EPOCH)
    await recorder.initialize()
    request_id = uuid4()
    recorder.observe('legacy_cookie', EPOCH, request_id)
    if stage != 'before_first_sync':
        await recorder.flush(EPOCH)
    for _ in range(9):
        recorder.observe('legacy_cookie', minute(1), uuid4())
    if stage in ('after_repeat_sync', 'after_commit_before_ack'):
        await recorder.flush(minute(60))
    if stage == 'after_commit_before_ack':
        assert await isolation_checks.store_rejections(
            isolated_db, instance_id, [row for _, _, row in recorder.batch()]
        )

    recorder.close()
    recovered = isolation_checks.IsolationRecorder(tmp_path, instance_id, now=lambda: minute(61))
    await recovered.initialize()
    assert bool(await isolation_checks.replay_batch(isolated_db, instance_id, recovered)) is bool(first)
    async with isolated_db() as db:
        rows = (await db.scalars(select(ReleaseCheck))).all()
    phases = {row.phase: row.count for row in rows}
    assert (phases.get('first', 0), phases.get('repeat')) == (first, repeat)
    assert {row.request_id for row in rows} == ({request_id} if first else set())
    checkpoint = recovered.kinds['legacy_cookie'].journal.get(isolation_journal.CHECKPOINT)
    assert isinstance(checkpoint, isolation_journal.Checkpoint)
    assert checkpoint.unverified
    state = recovered.kinds['legacy_cookie'].coverage(
        int(EPOCH.timestamp()), minute(61), database_verified=True, database_suppressed=False
    )
    assert checks.assess_coverage('quiet', state, first=bool(first), crossed=False)[0] == verdict
    await _assert_matching_audit(isolated_db, int(bool(first)) + int(repeat is not None))
    recovered.close()


async def test_refusals_finish_while_a_journal_sync_is_blocked(
    isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finish synthetic-cookie and foreign-DB refusals before releasing the blocked write."""
    async with isolated_db.begin() as db:
        await add_human(db, email='owner@example.org', hashed_password='fixture', role='admin')
    instance_id = registrar.settings.INSTANCE_ID
    app = registrar.register_app()
    recorder = app.state.isolation_recorder
    recorder.now = lambda: EPOCH
    await recorder.initialize()
    recorder.observe('author_credential', EPOCH, uuid4())
    await recorder.flush(EPOCH)
    entered, release = asyncio.Event(), Event()
    original_sync = isolation_journal._sync_slot
    loop = asyncio.get_running_loop()

    def block(file: BinaryIO, slot: int, generation: int, entry: isolation_journal.Slot) -> None:
        if isinstance(entry, isolation_journal.Window) and entry.start == int(EPOCH.timestamp()):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(10):
                raise AssertionError('The test did not release the writer')
        original_sync(file, slot, generation, entry)

    monkeypatch.setattr(isolation_journal, '_sync_slot', block)
    writer = asyncio.create_task(recorder.run_writer())
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            async with asyncio.timeout(5):
                first = await client.get(f'{API}/me', headers={'Cookie': 'qarness_access=synthetic-0'})
                assert first.status_code == 401
                await entered.wait()
                for start in range(1, 41, 10):
                    responses = await asyncio.gather(
                        *(
                            client.get(f'{API}/me', headers={'Cookie': f'qarness_access=synthetic-{index}'})
                            for index in range(start, start + 10)
                        )
                    )
                    assert all(response.status_code == 401 for response in responses)
                directory = recorder.kinds['legacy_cookie'].journal.path.parent
                journal_sizes = await asyncio.to_thread(
                    lambda: [file.stat().st_size for file in directory.iterdir() if file.is_file()]
                )
                assert journal_sizes == [2 * 1024 * 1024] * 4
                assert sum(journal_sizes) == 8 * 1024 * 1024
                # Replay already-synced entries even though another journal's writer is blocked.
                assert await isolation_checks.replay_batch(isolated_db, instance_id, recorder)
                await _installation(isolated_db, 'foreign-fixture')
                assert (await client.get('/ready')).status_code == 503
                assert (await client.get(f'{API}/me')).status_code == 503
                assert not release.is_set()
    finally:
        release.set()
        recorder.stop()
        await writer
    await _installation(isolated_db, instance_id)
    await recorder.flush(minute(60))
    assert await isolation_checks.replay_batch(isolated_db, instance_id, recorder)
    async with isolated_db() as db:
        rows = (await db.scalars(select(ReleaseCheck).where(ReleaseCheck.kind == 'legacy_cookie'))).all()
    assert {row.phase: row.count for row in rows} == {'first': 1, 'repeat': 40}
    assert {row.request_id for row in rows} == {UUID(first.headers['x-request-id'])}
    await _assert_matching_audit(isolated_db, 5)
    recorder.close()


async def test_foreign_database_pressure_keeps_the_journal_bounded(
    tmp_path: Path, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hold DB ownership away from the app for more than a day of /ready windows."""
    monkeypatch.setattr(registrar.settings, 'ISOLATION_SPOOL_DIR', tmp_path)
    instance_id = registrar.settings.INSTANCE_ID
    app = registrar.register_app()
    recorder = app.state.isolation_recorder
    point: datetime = EPOCH
    recorder.now = lambda: point
    await recorder.initialize()
    await _installation(isolated_db, 'foreign-fixture')
    state = recorder.kinds['database_instance']
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        for index in range(isolation_journal.WINDOW_LIMIT + 2):
            point = minute(index * 60)
            response = await client.get('/ready')
            assert response.status_code == 503
            await recorder.flush(point)
            if index % 120 == 0:
                assert await isolation_checks.replay_batch(isolated_db, instance_id, recorder) is False

    files = await asyncio.to_thread(lambda: list(tmp_path.rglob('*')))
    journal_sizes = [path.stat().st_size for path in files if path.is_file()]
    assert journal_sizes == [2 * 1024 * 1024] * 4
    assert sum(journal_sizes) == 8 * 1024 * 1024
    assert sum(row.phase == 'first' for _, row in state.records()) == isolation_journal.WINDOW_LIMIT
    assert state.gap is not None and state.gap.start == int(minute(86400).timestamp())
    async with isolated_db() as db:
        assert await db.scalar(select(func.count()).select_from(ReleaseCheck)) == 0
    await _installation(isolated_db, instance_id)
    assert await isolation_checks.replay_batch(isolated_db, instance_id, recorder)
    await recorder.flush(minute(86520))
    assert [(row.window_start, row.window_end) for _, row in state.records() if row.phase == 'suppressed'] == [
        (minute(86400), minute(86520))
    ]
    await _assert_matching_audit(isolated_db, 64)
    while await isolation_checks.replay_batch(isolated_db, instance_id, recorder):
        pass
    await _assert_matching_audit(isolated_db, isolation_journal.WINDOW_LIMIT + 1)
    recorder.close()


async def test_first_and_suppressed_share_a_utc_window(
    isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep a synced first through same-window suppression and count it in the verifier."""
    settings = registrar.settings
    recorder = isolation_checks.IsolationRecorder(settings.ISOLATION_SPOOL_DIR, settings.INSTANCE_ID, now=lambda: EPOCH)
    await recorder.initialize()
    recorder.observe('legacy_cookie', EPOCH, uuid4())
    await recorder.flush(EPOCH)
    owner = uuid4()
    recorder.observe('legacy_cookie', minute(60), owner)
    await recorder.flush(minute(60))
    state = recorder.kinds['legacy_cookie']
    old_slot, old_window = next(state.records())
    assert old_window.window_start == EPOCH
    state.acknowledged.add((old_slot, 'first'))
    sync = isolation_journal._sync_slot

    def fail_reclaim(file: BinaryIO, slot: int, generation: int, entry: isolation_journal.Slot) -> None:
        if slot == old_slot and entry is None:
            raise OSError('fixture reclaim failure')
        sync(file, slot, generation, entry)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(isolation_journal, '_sync_slot', fail_reclaim)
            await recorder.flush(minute(61))
        await recorder.flush(minute(120))
        assert await isolation_checks.replay_batch(isolated_db, settings.INSTANCE_ID, recorder)
        async with isolated_db() as db:
            rows = (await db.scalars(select(ReleaseCheck).where(ReleaseCheck.window_start == minute(60)))).all()
        phases = {row.phase: row for row in rows}
        assert set(phases) == {'first', 'suppressed'}
        first, suppressed = phases['first'], phases['suppressed']
        assert (first.request_id, first.window_end, first.count) == (owner, minute(120), 1)
        assert (suppressed.checked_at, suppressed.window_end, suppressed.count) == (minute(61), minute(120), None)
        assert suppressed.request_id != owner
        coverage = state.coverage(
            int(minute(60).timestamp()), minute(120), database_verified=True, database_suppressed=True
        )
        assert checks.assess_coverage('quiet', coverage, first=True, crossed=False) == ('present', 'fail')
        assert checks.assess_coverage('denial_probe', coverage, first=True, crossed=False) == ('present', 'hold')
        await _assert_matching_audit(isolated_db, 2)
    finally:
        recorder.close()


def _durable_checkpoint(path: Path) -> isolation_journal.Checkpoint:
    frame_size = isolation_journal._FRAME_BYTES
    with path.open('rb') as file:
        pair = file.read(2 * frame_size)
    frames = [
        decoded
        for start in (0, frame_size)
        if (decoded := isolation_journal._decode(pair[start : start + frame_size], isolation_journal.CHECKPOINT))
        is not None
    ]
    _, entry = max(frames, key=operator.itemgetter(0))
    assert isinstance(entry, isolation_journal.Checkpoint)
    return entry


async def test_startup_syncs_dirty_checkpoints_before_accepting_requests(
    isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the ASGI lifespan closed until all four dirty checkpoints have been synchronized."""
    app = registrar.register_app()
    recorder = app.state.isolation_recorder
    recorder.now = lambda: EPOCH
    entered, serving, shutdown = asyncio.Event(), asyncio.Event(), asyncio.Event()
    release = Event()
    synchronized: set[int] = set()
    loop = asyncio.get_running_loop()
    fsync = os.fsync

    def monitor(descriptor: int) -> None:
        info = os.fstat(descriptor)
        if info.st_size == 2 * 1024 * 1024:
            frame_size = isolation_journal._FRAME_BYTES
            # The first generation of slot zero lives in its second frame.
            frame = os.pread(descriptor, frame_size, frame_size)
            decoded = isolation_journal._decode(frame, isolation_journal.CHECKPOINT)
            if decoded:
                entry = decoded[1]
                if isinstance(entry, isolation_journal.Checkpoint) and entry.dirty:
                    loop.call_soon_threadsafe(entered.set)
                    if not release.wait(5):
                        raise AssertionError('The test did not release checkpoint synchronization')
                    fsync(descriptor)
                    synchronized.add(info.st_ino)
                    return
        fsync(descriptor)

    async def serve() -> None:
        async with app.router.lifespan_context(app):
            serving.set()
            await shutdown.wait()

    monkeypatch.setattr(os, 'fsync', monitor)
    task = asyncio.create_task(serve())
    try:
        async with asyncio.timeout(5):
            await entered.wait()
            assert not serving.is_set() and not synchronized
            release.set()
            await serving.wait()
        assert len(synchronized) == 4
        for state in recorder.kinds.values():
            assert _durable_checkpoint(state.journal.path).dirty
    finally:
        release.set()
        shutdown.set()
        await task


async def test_shutdown_keeps_open_window_dirty(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Keep unfinished windows dirty through normal shutdown while closing a quiet journal cleanly."""
    app = registrar.register_app()
    recorder = app.state.isolation_recorder
    recorder.now = lambda: EPOCH
    async with app.router.lifespan_context(app):
        recorder.observe('legacy_cookie', EPOCH, uuid4())
    busy, quiet = (recorder.kinds[kind].journal.path for kind in ('legacy_cookie', 'evidence_bucket'))
    assert _durable_checkpoint(busy).dirty
    assert not _durable_checkpoint(quiet).dirty


@pytest.mark.parametrize('failure', ['foreign_instance', 'database_error'])
async def test_failed_database_stage_never_records_bucket_rejection(
    isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """Skip an unreadable bucket entirely when the database already makes entry unavailable."""
    if failure == 'foreign_instance':
        await _installation(isolated_db, 'foreign-fixture')
    else:
        from backend.database.errors import DatabaseOperationError

        monkeypatch.setattr(registrar.installation, 'read_installation', AsyncMock(side_effect=DatabaseOperationError))
    storage = Mock()
    storage.get_object.side_effect = TimeoutError
    app = registrar.register_app(evidence_client=storage)
    recorder = app.state.isolation_recorder
    recorder.now = lambda: EPOCH
    await recorder.initialize()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            assert (await client.get('/ready')).status_code == 503
            assert_contract_error(await client.get(f'{API}/me'), 503, 'UNAVAILABLE')
        await recorder.flush(minute(60))
        storage.get_object.assert_not_called()
        assert [(row.kind, row.phase) for _, _, row in recorder.batch()] == (
            [('database_instance', 'first'), ('database_instance', 'repeat')] if failure == 'foreign_instance' else []
        )
    finally:
        recorder.close()


async def test_controller_fails_startup_when_another_process_locks_a_journal(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Refuse a second writer without waiting, then release partial startup locks for the retry."""
    app = registrar.register_app()
    path = app.state.isolation_recorder.kinds['evidence_bucket'].journal.path
    path.parent.mkdir(parents=True, exist_ok=True)
    child = await _start_lock_probe(path, hold=True)
    try:
        assert child.stdout is not None
        async with asyncio.timeout(6):
            assert await child.stdout.readline() == b'locked\n'
            with pytest.raises(
                isolation_journal.JournalLockedError, match='already locked by another controller process'
            ):
                async with app.router.lifespan_context(app):
                    pytest.fail('A second controller entered its lifespan')
            assert child.returncode is None
    finally:
        assert child.stdin is not None
        child.stdin.close()
        await child.wait()

    restarted = registrar.register_app()
    async with restarted.router.lifespan_context(restarted):
        contender = await _start_lock_probe(path, hold=False)
        async with asyncio.timeout(5):
            output, _ = await contender.communicate()
        assert (contender.returncode, output) == (1, b'busy\n')
    released = await _start_lock_probe(path, hold=False)
    async with asyncio.timeout(5):
        output, _ = await released.communicate()
    assert (released.returncode, output) == (0, b'locked\n')


async def _start_lock_probe(path: Path, *, hold: bool) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        sys.executable,
        '-c',
        """
import fcntl
import select
import sys

with open(sys.argv[1], 'a+b') as journal:
    try:
        fcntl.flock(journal, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print('busy', flush=True)
        raise SystemExit(1)
    print('locked', flush=True)
    if sys.argv[2] == 'True':
        select.select([sys.stdin], [], [], 5)
""",
        str(path),
        str(hold),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
