import asyncio

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext, suppress
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path
from time import sleep
from typing import TYPE_CHECKING, Literal
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import yaml

from botocore.exceptions import ClientError

from backend.app.system.model import Instance
from backend.app.user.model import Account
from backend.app.user.service.bootstrap import add_human
from backend.common.log import log
from backend.core import entry_gate, registrar
from backend.core import storage as evidence_storage
from tests.support.console_accounts import API, ORIGIN, assert_contract_error
from tests.support.sql_statements import statements_sent

if TYPE_CHECKING:
    from collections.abc import Generator

    from loguru import Message
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration
_CASES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'isolation.yaml').read_text(encoding='utf-8')
)['isolation_readiness']


@contextmanager
def _capture_isolation_warnings(monkeypatch: pytest.MonkeyPatch) -> Generator[list[tuple[str, str]]]:
    """Capture only instance isolation warnings from an independent process state."""
    monkeypatch.setattr(entry_gate, '_warned_resources', set())
    warnings: list[tuple[str, str]] = []

    def capture(message: Message) -> None:
        fields = message.record['extra']
        if fields.get('event') == 'instance_isolation_failed':
            assert set(fields) == {'event', 'resource', 'reason'}
            assert message.record['level'].name == 'WARNING'
            warnings.append((fields['resource'], fields['reason']))

    handler = log.add(capture, level='WARNING', catch=False)
    try:
        yield warnings
    finally:
        log.remove(handler)


def _set_bucket_probe(storage: Mock, probe: str) -> None:
    body = {
        'marker_matches': registrar.settings.INSTANCE_ID.encode(),
        'marker_invalid': b'\xff',
        'marker_mismatch': b'foreign-fixture',
    }.get(probe)
    if body is not None:
        storage.get_object.side_effect = lambda **_kw: {'Body': BytesIO(body)}
    else:
        storage.get_object.side_effect = {
            'marker_missing': ClientError({'Error': {'Code': 'NoSuchKey'}}, 'GetObject'),
            'unreadable': ClientError({'Error': {'Code': 'AccessDenied'}}, 'GetObject'),
            'timeout': TimeoutError(),
            'not_checked': AssertionError('The bucket must not be checked'),
        }[probe]


@pytest.mark.parametrize(
    ('db_state', 'probe', 'status', 'protected_status'),
    [
        pytest.param(*case, marks=pytest.mark.fresh_db)
        if case[0] in ('missing_instance', 'instance_id_mismatch')
        else case
        for case in _CASES
    ],
)
async def test_instance_and_bucket_entry_gate(
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    db_state: str,
    probe: str,
    status: int,
    protected_status: int | Literal['pass'],
) -> None:
    """Observe the gate and S3 marker reader, including the branch that skips the probe."""
    async with isolated_db.begin() as db:
        await add_human(db, email='owner@example.org', hashed_password='fixture', role='admin')
        row = await db.get_one(Instance, True)
        if db_state == 'missing_instance':
            await db.delete(row)
        elif db_state == 'instance_id_mismatch':
            row.instance_id = 'foreign-fixture'

    storage = Mock()
    _set_bucket_probe(storage, probe)
    app = registrar.register_app(evidence_client=storage)
    with _capture_isolation_warnings(monkeypatch) as isolation_warnings:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            response = await client.get('/ready')
            assert response.status_code == status
            assert response.json()['state'] == ('ready' if status == 200 else 'unavailable')
            protected = await client.get(f'{API}/me')
            if protected_status == 'pass':
                assert_contract_error(protected, 401, 'SESSION_EXPIRED')
            else:
                assert_contract_error(protected, protected_status, 'UNAVAILABLE')

    if probe == 'not_checked':
        assert isolation_warnings == [('database', db_state)]
        storage.get_object.assert_not_called()
    else:
        assert isolation_warnings == ([('evidence_bucket', probe)] if status == 503 else [])
        if status == 200:
            # After a success the protected request does not read storage again.
            storage.get_object.assert_called_once()
        else:
            # A failure is not remembered, so the protected request reads storage again.
            assert storage.get_object.call_count == 2
        assert storage.get_object.call_args.kwargs['Key'] == evidence_storage.EVIDENCE_INSTANCE_MARKER


async def test_verified_gate_checks_each_request_in_one_statement(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Keep seed verification but never reuse readiness after the only administrator is disabled."""
    check_storage = AsyncMock()
    async with isolated_db.begin() as db:
        admin = await add_human(db, email='owner@example.org', hashed_password='fixture', role='admin')
    assert await entry_gate.read_entry_state(check_storage=check_storage) == entry_gate.EntryState.READY
    with statements_sent(isolated_db) as sent:
        assert await entry_gate.read_entry_state(check_storage=check_storage) == entry_gate.EntryState.READY
    assert len(sent) == 1

    async with isolated_db.begin() as db:
        (await db.get_one(Account, admin)).status = 'disabled'
    assert await entry_gate.read_entry_state(check_storage=check_storage) == entry_gate.EntryState.UNAVAILABLE
    assert check_storage.await_count == 2


async def test_evidence_marker_accepts_a_slow_storage_response() -> None:
    """Read an installation marker from a socket after the former read timeout."""
    marker = registrar.settings.INSTANCE_ID.encode()

    class MarkerHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            sleep(1.25)
            self.send_response_only(200)
            self.send_header('Content-Length', str(len(marker)))
            with suppress(ConnectionError):
                self.end_headers()
                self.wfile.write(marker)

    with HTTPServer(('127.0.0.1', 0), MarkerHandler) as server, ThreadPoolExecutor(max_workers=1) as executor:
        server.timeout = 3
        config = registrar.settings.model_copy(update={'S3_ENDPOINT_URL': f'http://127.0.0.1:{server.server_port}'})
        storage = evidence_storage.create_evidence_client(config)
        assert storage is not None
        response = executor.submit(server.handle_request)
        with closing(storage):
            await evidence_storage.check_evidence_storage(storage, config.S3_BUCKET, config.INSTANCE_ID)
        response.result()


async def test_entry_gate_times_out_when_storage_never_responds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cancel a stalled storage probe three seconds after the database check started."""
    loop = asyncio.get_running_loop()
    started = clock = loop.time()
    monkeypatch.setattr(loop, 'time', lambda: clock)
    monkeypatch.setattr(entry_gate, 'async_db_session', nullcontext)

    def read_database(_db: object) -> entry_gate.EntryState:
        nonlocal clock
        clock = started + 1
        return entry_gate.EntryState.READY

    async def process_ready_callbacks() -> None:
        for _ in range(15):
            await asyncio.sleep(0)

    monkeypatch.setattr(entry_gate, '_read_database_state', AsyncMock(side_effect=read_database))
    read_storage = AsyncMock(side_effect=asyncio.Event().wait)
    with _capture_isolation_warnings(monkeypatch) as isolation_warnings:
        task = asyncio.create_task(entry_gate.read_entry_state(check_storage=read_storage))
        try:
            await process_ready_callbacks()
            read_storage.assert_awaited_once()
            clock = started + 2.99
            await process_ready_callbacks()
            assert not task.done()

            clock = started + 3
            await process_ready_callbacks()
            assert task.done()
            assert task.result() == entry_gate.EntryState.UNAVAILABLE
            assert isolation_warnings == [('evidence_bucket', 'timeout')]
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


async def test_gate_reuses_the_marker_check_and_readiness_reads_it_every_time(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Protect requests from a remembered success until readiness sees the bucket fail."""
    async with isolated_db.begin() as db:
        await add_human(db, email='owner@example.org', hashed_password='fixture', role='admin')
    storage = Mock()
    _set_bucket_probe(storage, 'marker_matches')
    app = registrar.register_app(evidence_client=storage)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        for _ in range(2):
            assert_contract_error(await client.get(f'{API}/me'), 401, 'SESSION_EXPIRED')
        assert storage.get_object.call_count == 1
        assert (await client.get('/ready')).status_code == 200
        assert (await client.head('/ready')).status_code == 200
        assert storage.get_object.call_count == 3

        _set_bucket_probe(storage, 'unreadable')
        assert_contract_error(await client.get(f'{API}/me'), 401, 'SESSION_EXPIRED')
        assert (await client.get('/ready')).status_code == 503
        assert_contract_error(await client.get(f'{API}/me'), 503, 'UNAVAILABLE')


@pytest.mark.fresh_db
async def test_isolation_warning_rearms_only_after_that_resource_passes(
    isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Suppress changing reasons and skip bucket recovery until it has actually been checked."""
    own_id = registrar.settings.INSTANCE_ID
    async with isolated_db.begin() as db:
        await add_human(db, email='owner@example.org', hashed_password='fixture', role='admin')

    async def set_database_instance(instance_id: str) -> None:
        async with isolated_db.begin() as db:
            (await db.get_one(Instance, True)).instance_id = instance_id

    storage = Mock()
    app = registrar.register_app(evidence_client=storage)
    another_app = registrar.register_app(evidence_client=storage)
    with _capture_isolation_warnings(monkeypatch) as isolation_warnings:
        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=another_app), base_url=ORIGIN) as another_client,
        ):
            _set_bucket_probe(storage, 'marker_missing')
            assert (await client.get('/ready')).status_code == 503
            _set_bucket_probe(storage, 'marker_invalid')
            assert (await another_client.get('/ready')).status_code == 503
            assert isolation_warnings == [('evidence_bucket', 'marker_missing')]

            await set_database_instance('foreign-fixture')
            _set_bucket_probe(storage, 'marker_matches')
            assert (await client.get('/ready')).status_code == 503
            assert (await another_client.get('/ready')).status_code == 503
            assert storage.get_object.call_count == 2
            assert isolation_warnings == [('evidence_bucket', 'marker_missing'), ('database', 'instance_id_mismatch')]

            await set_database_instance(own_id)
            _set_bucket_probe(storage, 'marker_mismatch')
            assert (await client.get('/ready')).status_code == 503
            assert len(isolation_warnings) == 2

            await set_database_instance('foreign-fixture')
            assert (await client.get('/ready')).status_code == 503
            assert isolation_warnings[-1] == ('database', 'instance_id_mismatch')
            assert len(isolation_warnings) == 3

            await set_database_instance(own_id)
            _set_bucket_probe(storage, 'marker_matches')
            assert (await client.get('/ready')).status_code == 200
            _set_bucket_probe(storage, 'timeout')
            assert (await client.get('/ready')).status_code == 503
            assert (await another_client.get('/ready')).status_code == 503
            assert isolation_warnings == [
                ('evidence_bucket', 'marker_missing'),
                ('database', 'instance_id_mismatch'),
                ('database', 'instance_id_mismatch'),
                ('evidence_bucket', 'timeout'),
            ]
