"""Read a registered evidence original through the console route against real PostgreSQL and S3."""

import asyncio
import threading

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import yaml

from backend.app.user.service import add_human
from backend.core import registrar, storage
from backend.core.conf import settings
from backend.database.db import async_engine
from tests.integration.console.test_evidence_uploads import _data, _evidence_rows, _result_with, _upload
from tests.integration.console.test_task_claims import _leave_project, _send
from tests.integration.console.test_task_claims import app as app
from tests.integration.console.test_task_claims import person as person
from tests.integration.console.test_task_claims import project as project
from tests.integration.console.test_task_results import _granted
from tests.support.console_accounts import API, ORIGIN, assert_contract_error, issue_session_headers

if TYPE_CHECKING:
    from collections.abc import Callable
    from uuid import UUID

    from fastapi import FastAPI
    from mypy_boto3_s3 import S3Client
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_TABLES = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/evidence.yaml').read_text(encoding='utf-8')
)


class _BodyReader:
    """Count what an S3 response body was asked to read and whether it was closed."""

    def __init__(self, body: Any) -> None:
        self._body = body
        self.read_count = 0
        self.closed = False

    def read(self, amount: int = -1) -> bytes:
        raw = self._body.read(amount)
        self.read_count += len(raw)
        return raw

    def close(self) -> None:
        self.closed = True
        self._body.close()


class _CountingClient:
    """Wrap the test upload client to observe the streamed body of one read."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self.bodies: list[_BodyReader] = []

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        response: dict[str, Any] = self._client.get_object(**kwargs)
        reader = _BodyReader(response['Body'])
        self.bodies.append(reader)
        response['Body'] = reader
        return response


def _url(run_id: UUID | str, evidence_id: UUID | str) -> str:
    return f'{API}/runs/{run_id}/evidence/{evidence_id}'


async def _served(
    person: Person, project: UUID, isolated_db: Factory
) -> tuple[Any, dict[str, Any], dict[str, Any], bytes]:
    """One recorded run with its text file registered."""
    world, given = await _granted(person, project)
    artifact_id = 's1-t'
    assert (await _send(person, 'tasks.result', _result_with(given, [artifact_id])))['ok'] is True
    data = _data(given, artifact_id)
    uploaded = await _upload(person, given, artifact_id, data)
    assert uploaded['ok'] is True and uploaded['body']['state'] == 'complete', uploaded
    async with isolated_db() as db:
        [evidence] = await _evidence_rows(db)
    return world, given, evidence, data


async def _outsider_headers(isolated_db: Factory) -> dict[str, str]:
    async with isolated_db.begin() as db:
        member = await add_human(db, email='outsider@example.org', hashed_password='fixture', role='user')
    return await issue_session_headers(isolated_db, member)


@pytest.mark.parametrize(('case', 'status', 'code'), _TABLES['evidence_reads'])
async def test_a_registered_original_is_read_or_fails_as_the_table_says(  # ruff:ignore[complex-structure]
    person: Person,
    project: UUID,
    isolated_db: Factory,
    app: FastAPI,
    worker_upload_client: S3Client,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    status: int,
    code: str | None,
) -> None:
    """Relay the verified original, and answer every refusal as the contract names it."""
    world, given, evidence, data = await _served(person, project, isolated_db)
    url = _url(given['attempt_id'], evidence['id'])
    headers = person.headers
    changed = data
    if case == 'other_run':
        response = await world.send([world.item(expected=1)], key='second')
        assert response.status_code == 202, response.text
        [second] = response.json()['items']
        assert second['state'] == 'accepted', response.text
        url = _url(second['runId'], evidence['id'])
    elif case == 'not_registered':
        url = _url(given['attempt_id'], uuid4())
    elif case == 'no_project_access':
        headers = await _outsider_headers(isolated_db)
    elif case == 'timeout':

        def fail_read(*_args: object, **_kwargs: object) -> bytes:
            raise TimeoutError('storage read timed out')

        monkeypatch.setattr(storage, 'get_object', fail_read)
    elif case == 'unreachable':

        def fail_read(*_args: object, **_kwargs: object) -> bytes:
            raise ConnectionError('storage unreachable')

        monkeypatch.setattr(storage, 'get_object', fail_read)
    elif case == 'object_missing':
        await asyncio.to_thread(
            worker_upload_client.delete_object, Bucket=settings.S3_BUCKET, Key=evidence['object_key']
        )
    elif case == 'bytes_mismatch':
        changed = data + b'x'
        await asyncio.to_thread(
            storage.put_object, worker_upload_client, settings.S3_BUCKET, evidence['object_key'], changed
        )
    elif case == 'sha256_mismatch':
        changed = b'x' * len(data)
        await asyncio.to_thread(
            storage.put_object, worker_upload_client, settings.S3_BUCKET, evidence['object_key'], changed
        )

    response = await person.client.get(url, headers=headers)

    if status == 200:
        assert response.status_code == 200, response.text
        assert response.content == data
    else:
        assert code is not None
        assert_contract_error(response, status, code)
        assert data not in response.content
        assert changed not in response.content


@pytest.mark.parametrize(('path', 'media', 'disposition'), _TABLES['evidence_headers'])
async def test_original_headers_follow_the_contract(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    app: FastAPI,
    path: str,
    media: str,
    disposition: str,
) -> None:
    """Send the registered file with its media type, attachment name and no-store headers."""
    _, given = await _granted(person, project)
    artifact_id = next(entry['artifact_id'] for entry in given['job_spec']['artifacts'] if entry['path'] == path)
    assert (await _send(person, 'tasks.result', _result_with(given, [artifact_id])))['ok'] is True
    data = _data(given, artifact_id)
    uploaded = await _upload(person, given, artifact_id, data)
    assert uploaded['ok'] is True and uploaded['body']['state'] == 'complete', uploaded
    async with isolated_db() as db:
        [evidence] = await _evidence_rows(db)

    response = await person.client.get(_url(given['attempt_id'], evidence['id']), headers=person.headers)

    assert response.status_code == 200, response.text
    assert response.content == data
    assert response.headers['content-type'] == media
    assert response.headers['content-disposition'] == disposition
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['cache-control'] == 'private, no-store'


async def test_losing_project_access_closes_the_same_address(
    person: Person, project: UUID, isolated_db: Factory, app: FastAPI
) -> None:
    """Check access again on each read, so a revoked reader gets the same 404 as a missing file."""
    _, given, evidence, data = await _served(person, project, isolated_db)
    url = _url(given['attempt_id'], evidence['id'])
    assert (await person.client.get(url, headers=person.headers)).content == data

    await _leave_project(person)

    response = await person.client.get(url, headers=person.headers)
    assert_contract_error(response, 404, 'NOT_FOUND')
    assert data not in response.content


async def test_s3_read_runs_after_the_database_connection_is_returned(
    person: Person, project: UUID, isolated_db: Factory, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hold no database connection while the original is read outside the event loop."""
    _, given, evidence, data = await _served(person, project, isolated_db)
    started = threading.Event()
    release = threading.Event()
    original = storage.get_object

    def slow_read(client: S3Client, bucket: str, key: str, size: int) -> bytes:
        started.set()
        if not release.wait(5):
            raise OSError('test did not release the read')
        return original(client, bucket, key, size)

    monkeypatch.setattr(storage, 'get_object', slow_read)
    url = _url(given['attempt_id'], evidence['id'])
    task = asyncio.create_task(person.client.get(url, headers=person.headers))
    assert await asyncio.to_thread(started.wait, 5)
    checked_out = cast('Any', async_engine.sync_engine.pool).checkedout()
    release.set()
    response = await task

    assert checked_out == 0
    assert response.status_code == 200, response.text
    assert response.content == data


async def test_an_oversized_object_is_read_at_most_one_byte_past_the_registered_size(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    app: FastAPI,
    worker_upload_client: S3Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stop reading an oversized object at registered size + 1 and close the response body."""
    _, given, evidence, data = await _served(person, project, isolated_db)
    huge = data + b'x' * (1024 * 1024)
    await asyncio.to_thread(storage.put_object, worker_upload_client, settings.S3_BUCKET, evidence['object_key'], huge)
    client = _CountingClient(worker_upload_client)
    monkeypatch.setattr(app.state, 'evidence_upload_client', client)

    response = await person.client.get(_url(given['attempt_id'], evidence['id']), headers=person.headers)

    assert_contract_error(response, 503, 'STORAGE_UNAVAILABLE')
    assert len(client.bodies) == 1
    [body] = client.bodies
    assert body.read_count <= len(data) + 1
    assert body.closed


async def test_a_cancelled_read_holds_its_slot_until_the_thread_ends(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    fresh_http_app: Callable[[], FastAPI],
    worker_upload_client: S3Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep the external I/O slot held after cancellation until the S3 read thread finishes."""
    _, given, evidence, _ = await _served(person, project, isolated_db)
    url = _url(given['attempt_id'], evidence['id'])
    started = threading.Event()
    release = threading.Event()
    original = storage.get_object

    def slow_read(client: S3Client, bucket: str, key: str, size: int) -> bytes:
        started.set()
        if not release.wait(5):
            raise OSError('test did not release the read')
        return original(client, bucket, key, size)

    monkeypatch.setattr(storage, 'get_object', slow_read)
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value='ready'))
    monkeypatch.setattr(registrar.settings, 'REQUEST_CONCURRENCY_IO_LIMIT', 1)
    monkeypatch.setattr(registrar.settings, 'REQUEST_CONCURRENCY_QUEUE_LIMIT', 0)
    app = fresh_http_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        cancelled = asyncio.create_task(client.get(url, headers=person.headers))
        assert await asyncio.to_thread(started.wait, 5)
        cancelled.cancel()
        await asyncio.sleep(0.05)
        refused: httpx.Response | None = None
        try:
            assert not cancelled.done()
            refused = await asyncio.wait_for(client.get(url, headers=person.headers), timeout=1)
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await cancelled

    assert refused is not None
    assert refused.status_code == 503
