import asyncio

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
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
from backend.app.user.service.bootstrap import add_human
from backend.common.log import log
from backend.core import entry_gate, registrar
from backend.core import storage as evidence_storage
from tests.support.console_accounts import API, ORIGIN, assert_contract_error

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
        assert storage.get_object.call_count == 2
        assert storage.get_object.call_args.kwargs['Key'] == evidence_storage.EVIDENCE_INSTANCE_MARKER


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


@pytest.mark.usefixtures('isolated_db')
async def test_entry_gate_times_out_when_storage_never_responds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the entry check when the storage probe outlasts the shared deadline."""

    async def wait_for_storage(*_args: object) -> None:
        await asyncio.Event().wait()

    read_storage = AsyncMock(side_effect=wait_for_storage)
    monkeypatch.setattr(evidence_storage, 'check_evidence_storage', read_storage)
    monkeypatch.setattr(entry_gate, '_warned_resources', set())
    app = registrar.register_app(evidence_client=Mock())

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        async with asyncio.timeout(3.5):
            response = await client.get('/ready')

    read_storage.assert_awaited_once()
    assert response.status_code == 503
    assert response.json() == {'state': 'unavailable'}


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
