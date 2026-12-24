"""Receive evidence files, seal their run and keep unreferenced objects away from storage."""

import asyncio
import base64
import hashlib
import json
import threading

from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest
import yaml

from loguru import logger
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from backend.app.console.service import task_artifacts
from backend.app.execution.domain import artifacts as artifact_rules
from backend.app.execution.domain import evidence as evidence_rules
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import results as result_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import Round
from backend.app.system.model.instance import Audit
from backend.app.user.model import DaemonRegistration
from backend.app.user.service import daemon as user_daemon
from backend.core import storage
from backend.core.conf import settings
from backend.database import db as db_module
from tests.integration.console.test_task_claims import (
    _assignments,
    _leave_project,
    _send,
)
from tests.integration.console.test_task_claims import (
    app as app,
)
from tests.integration.console.test_task_claims import (
    person as person,
)
from tests.integration.console.test_task_claims import (
    project as project,
)
from tests.integration.console.test_task_results import (
    _granted,
    _output,
    _ran,
    _reviews,
    _run,
    _seals,
    _signals,
    _step,
)
from tests.integration.console.test_task_starts import _closures, _key
from tests.unit.execution.test_evidence_rules import _sample_png

if TYPE_CHECKING:
    from fastapi import FastAPI
    from mypy_boto3_s3 import S3Client
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_TABLES = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/evidence.yaml').read_text(encoding='utf-8')
)
_PNG = _sample_png()
_TEXT = b'[test] complete\n'
_SECRET = b'password=' + b'qwer' + b'1234'


def _data(given: dict[str, Any], artifact_id: str) -> bytes:
    paths = {item['artifact_id']: item['path'] for item in given['job_spec']['artifacts']}
    return _PNG if paths[artifact_id].rsplit('.', 1)[-1] == 'png' else _TEXT


def _key_body(given: dict[str, Any], artifact_id: str, **changes: object) -> dict[str, Any]:
    return _key(given) | {'artifact_id': artifact_id} | changes


async def _begin(
    person: Person,
    given: dict[str, Any],
    artifact_id: str,
    data: bytes,
    *,
    upload_id: str = 'UP1',
) -> dict[str, Any]:
    return await _send(
        person,
        'artifacts.begin',
        _key_body(given, artifact_id, upload_id=upload_id, size_bytes=len(data)),
    )


async def _chunk(
    person: Person,
    given: dict[str, Any],
    artifact_id: str,
    chunk: bytes,
    index: int,
    *,
    upload_id: str = 'UP1',
) -> dict[str, Any]:
    return await _send(
        person,
        'artifacts.chunk',
        _key_body(
            given,
            artifact_id,
            upload_id=upload_id,
            index=index,
            data_base64=base64.b64encode(chunk).decode('ascii'),
        ),
    )


async def _finish(
    person: Person,
    given: dict[str, Any],
    artifact_id: str,
    *,
    upload_id: str = 'UP1',
    request_id: str | None = None,
) -> dict[str, Any]:
    return await _send(
        person,
        'artifacts.finish',
        _key_body(given, artifact_id, upload_id=upload_id),
        request_id=request_id,
    )


async def _status(person: Person, given: dict[str, Any], artifact_id: str) -> dict[str, Any]:
    return await _send(person, 'artifacts.status', _key_body(given, artifact_id))


async def _fail(
    person: Person, given: dict[str, Any], artifact_id: str, *, reason: str = 'not_created'
) -> dict[str, Any]:
    return await _send(person, 'artifacts.fail', _key_body(given, artifact_id, reason=reason))


async def _put_chunks(
    person: Person,
    given: dict[str, Any],
    artifact_id: str,
    data: bytes,
    *,
    upload_id: str = 'UP1',
    size: int = 17,
    start: int = 0,
    stop: int | None = None,
) -> None:
    chunks = [data[index : index + size] for index in range(0, len(data), size)]
    for index, chunk in enumerate(chunks[start:stop]):
        response = await _chunk(person, given, artifact_id, chunk, start + index, upload_id=upload_id)
        assert response['ok'] is True, response


async def _upload(
    person: Person,
    given: dict[str, Any],
    artifact_id: str,
    data: bytes,
    *,
    upload_id: str = 'UP1',
    stop: int | None = None,
) -> dict[str, Any]:
    begun = await _begin(person, given, artifact_id, data, upload_id=upload_id)
    assert begun['ok'] is True, begun
    await _put_chunks(person, given, artifact_id, data, upload_id=upload_id, stop=stop)
    return await _finish(person, given, artifact_id, upload_id=upload_id)


async def _artifact_rows(db: AsyncSession) -> list[dict[str, Any]]:
    rows = await db.scalars(select(result_model.Artifact).order_by(result_model.Artifact.artifact_id))
    return [
        {
            'artifact_id': row.artifact_id,
            'step_id': row.step_id,
            'state': row.state,
            'upload_id': row.upload_id,
            'upload_round': row.upload_round,
            'size': row.size,
            'reason': row.reason,
        }
        for row in rows
    ]


async def _evidence_rows(db: AsyncSession) -> list[dict[str, Any]]:
    rows = await db.scalars(select(result_model.Evidence).order_by(result_model.Evidence.registered_at))
    return [
        {
            'id': row.id,
            'run_id': row.run_id,
            'step_id': row.step_id,
            'artifact_id': row.artifact_id,
            'object_key': row.object_key,
            'bytes': row.bytes,
            'sha256': row.sha256,
            'registered_at': row.registered_at,
        }
        for row in rows
    ]


async def _versions(db: AsyncSession) -> tuple[int, int]:
    run_version = await db.scalar(select(run_model.Run.version))
    round_version = await db.scalar(select(Round.version))
    assert run_version is not None and round_version is not None
    return run_version, round_version


async def _versions_async(factory: Factory) -> tuple[int, int]:
    async with factory() as db:
        return await _versions(db)


async def _object_keys(client: S3Client, run_id: UUID) -> list[str]:
    response = await asyncio.to_thread(client.list_objects_v2, Bucket=settings.S3_BUCKET, Prefix=f'evidence/{run_id}/')
    return [item['Key'] for item in response.get('Contents', [])]


async def _read_object(client: S3Client, key: str) -> bytes:
    def read() -> bytes:
        response = client.get_object(Bucket=settings.S3_BUCKET, Key=key)
        try:
            return response['Body'].read()
        finally:
            response['Body'].close()

    return await asyncio.to_thread(read)


def _temp_files(app: FastAPI) -> list[Path]:
    root = app.state.evidence_uploads.root
    return sorted(item for item in root.rglob('*') if item.is_file()) if root.exists() else []


async def test_a_registered_file_is_stored_and_the_last_file_seals_and_judges(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    app: FastAPI,
    worker_upload_client: S3Client,
) -> None:
    """Keep the original bytes, wait for every file, then seal and record the verdict once."""
    _, given = await _granted(person, project)
    report = _ran(
        given,
        output=_output(
            _step('1', artifact_ids=['s1-1', 's1-t']),
            _step('2'),
        ),
    )
    assert (await _send(person, 'tasks.result', report))['ok'] is True
    run_id = UUID(given['attempt_id'])
    UUID(given['task_id'])
    signals_before = await _signals(isolated_db)
    round_version_before = await _versions_async(isolated_db)

    png = _data(given, 's1-1')
    first = await _upload(person, given, 's1-1', png, upload_id='UP1')
    assert first['ok'] is True, first.get('error')
    assert first['body'] == {
        'artifact_id': 's1-1',
        'upload_id': 'UP1',
        'state': 'complete',
    }

    async with isolated_db() as db:
        assert (await _artifact_rows(db))[0] == {
            'artifact_id': 's1-1',
            'step_id': '1',
            'state': 'registered',
            'upload_id': 'UP1',
            'upload_round': 1,
            'size': len(png),
            'reason': None,
        }
        [evidence] = await _evidence_rows(db)
        assert evidence['id'] == UUID(evidence['object_key'].rsplit('/', 1)[-1])
        assert evidence['run_id'] == run_id
        assert evidence['artifact_id'] == 's1-1'
        assert evidence['bytes'] == len(png)
        assert evidence['sha256'] == hashlib.sha256(png).digest()
        assert evidence['registered_at'] == person.clock[0]
    run_version, _ = await _versions_async(isolated_db)
    assert run_version == round_version_before[0] + 1
    assert await _run(isolated_db) == ('running', None, None, False)
    assert await _seals(isolated_db) == []
    assert await _reviews(isolated_db) == []
    assert _temp_files(app) == []
    assert await _read_object(worker_upload_client, evidence['object_key']) == png

    text = _data(given, 's1-t')
    second = await _upload(person, given, 's1-t', text, upload_id='UP2')
    assert second['ok'] is True
    assert second['body'] == {'artifact_id': 's1-t', 'upload_id': 'UP2', 'state': 'complete'}
    assert await _run(isolated_db) == ('recorded', 'PASS', 'all as expected', True)
    assert await _assignments(isolated_db) == [(1, 8, 'D2', False, False)]
    assert _temp_files(app) == []
    async with isolated_db() as db:
        rows = await _evidence_rows(db)
    assert [row['artifact_id'] for row in rows] == ['s1-1', 's1-t']
    assert rows[1]['bytes'] == len(text)
    assert rows[1]['sha256'] == hashlib.sha256(text).digest()
    assert await _read_object(worker_upload_client, rows[1]['object_key']) == text
    [(items, seal_hash)] = await _seals(isolated_db)
    assert [item['artifact_id'] for item in items] == ['s1-1', 's1-t']
    assert items[0] == {
        'artifact_id': 's1-1',
        'step_id': '1',
        'state': 'registered',
        'bytes': len(png),
        'sha256': hashlib.sha256(png).hexdigest(),
    }
    assert artifact_rules.seal_manifest(items)[1] == seal_hash
    reviewed = await _reviews(isolated_db)
    assert len(reviewed) == 1 and reviewed[0][:3] == ('ended', 'review_held', True)
    assert reviewed[0][3] == seal_hash
    new_signals = (await _signals(isolated_db))[len(signals_before) :]
    assert sorted(new_signals) == ['round.changed', *(['run.changed'] * 2)]

    assert (await _status(person, given, 's1-1'))['body']['state'] == 'complete'
    assert (await _begin(person, given, 's1-1', png))['error']['code'] == 'conflict'
    assert (await _finish(person, given, 's1-1', upload_id='UP1'))['body']['state'] == 'complete'
    assert (await _fail(person, given, 's1-1'))['body']['state'] == 'complete'
    async with isolated_db() as db:
        assert await _evidence_rows(db) == rows


def _result_with(given: dict[str, Any], artifacts: list[str], **changes: Any) -> dict[str, Any]:
    steps = []
    for spec_step in given['job_spec']['input']['steps']:
        ids = [item for item in artifacts if item in spec_step['artifact_ids']]
        steps.append(_step(spec_step['step_id'], artifact_ids=ids))
    return _ran(given, output=_output(*steps), **changes)


async def _close_assignment(factory: Factory, person: Person) -> None:
    async with factory.begin() as db:
        await db.execute(update(dispatch_model.Assignment).values(closed_at=person.clock[0]))


async def _op_response(person: Person, given: dict[str, Any], op: str, artifact_id: str) -> dict[str, Any]:
    if op == 'artifacts.begin':
        return await _begin(person, given, artifact_id, _data(given, artifact_id))
    if op == 'artifacts.status':
        return await _status(person, given, artifact_id)
    if op == 'artifacts.fail':
        return await _fail(person, given, artifact_id)
    assert op == 'artifacts.finish'
    return await _finish(person, given, artifact_id, upload_id='UP1')


@pytest.mark.parametrize(
    'op',
    ['artifacts.begin', 'artifacts.chunk', 'artifacts.status', 'artifacts.fail', 'artifacts.finish'],
)
async def test_artifact_requests_with_an_out_of_range_assignment_number_are_stale(
    person: Person, project: UUID, op: str
) -> None:
    """Answer stale_dispatch for an assignment number too large for the offer column."""
    _, given = await _granted(person, project)
    data = _data(given, 's1-1')
    extra = {
        'artifacts.begin': {'upload_id': 'UP1', 'size_bytes': len(data)},
        'artifacts.chunk': {
            'upload_id': 'UP1',
            'index': 0,
            'data_base64': base64.b64encode(data[:1]).decode('ascii'),
        },
        'artifacts.status': {},
        'artifacts.fail': {'reason': 'not_created'},
        'artifacts.finish': {'upload_id': 'UP1'},
    }[op]

    response = await _send(person, op, _key_body(given, 's1-1', dispatch_gen=2**31, **extra))

    assert response.get('ok') is False, response
    assert response['error'] == {'code': 'stale_dispatch', 'retryable': False}


@pytest.mark.parametrize(('listed', 'phase', 'op', 'expected'), _TABLES['artifact_requests'])
async def test_artifact_requests_answer_as_the_table_says(  # ruff:ignore[complex-structure]
    person: Person,
    project: UUID,
    isolated_db: Factory,
    listed: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    phase: str,
    op: str,
    expected: str,
) -> None:
    """Give each artifact operation the table answer for its phase and slot."""
    _, given = await _granted(person, project)
    artifact_id = 's1-1' if listed else 's1-2'
    if phase == 'before_result':
        response = await _op_response(person, given, op, artifact_id)
    else:
        assert (await _send(person, 'tasks.result', _result_with(given, ['s1-1'])))['ok'] is True
        if phase == 'open':
            pass
        elif phase == 'closed_by_result':
            assert (await _upload(person, given, 's1-1', _data(given, 's1-1')))['ok'] is True
        else:
            assert phase == 'closed_by_server'
            if listed and op == 'artifacts.finish':
                assert (await _begin(person, given, 's1-1', _data(given, 's1-1'), upload_id='UP1'))['ok'] is True
            await _close_assignment(isolated_db, person)
        response = await _op_response(person, given, op, artifact_id)
    if expected in ('process', 'stored', 'failed', 'pending'):
        assert response['ok'] is True, response
        body = response['body']
        if expected == 'process':
            if op == 'artifacts.begin':
                assert body['state'] == 'uploading'
            elif op == 'artifacts.fail':
                assert body['state'] == 'failed'
        elif expected == 'stored':
            assert body['state'] in ('complete', 'failed')
        elif expected == 'failed':
            assert body == {'artifact_id': artifact_id, 'upload_id': None, 'state': 'failed'}
        else:
            assert body['state'] == 'pending'
    else:
        assert response['ok'] is False, response
        assert response['error']['code'] == expected


@pytest.mark.parametrize(('state', 'op', 'expected'), _TABLES['settled_files'])
async def test_settled_files_keep_their_answer_as_the_table_says(
    person: Person,
    project: UUID,
    state: str,
    op: str,
    expected: str,
) -> None:
    """Keep the stored answer for a settled registered, quarantined or missing file."""
    _, given = await _granted(person, project)
    artifact_id = 's1-t' if state != 'registered' else 's1-1'
    assert (await _send(person, 'tasks.result', _result_with(given, [artifact_id])))['ok'] is True
    if state == 'registered':
        finish = await _upload(person, given, artifact_id, _data(given, artifact_id))
    elif state == 'quarantined':
        finish = await _upload(person, given, artifact_id, _SECRET)
    else:
        finish = await _upload(person, given, artifact_id, b'')
    assert finish['ok'] is True, finish
    if op == 'artifacts.begin':
        response = await _begin(person, given, artifact_id, b'x', upload_id='UP2')
    elif op == 'artifacts.chunk':
        response = await _chunk(person, given, artifact_id, b'x', 0, upload_id='UP1')
    elif op == 'artifacts.finish':
        response = await _finish(person, given, artifact_id, upload_id='UP1')
    elif op == 'artifacts.status':
        response = await _status(person, given, artifact_id)
    else:
        response = await _fail(person, given, artifact_id)
    if artifact_rules.settled_answer(state, op) == 'conflict':
        assert response['ok'] is False, response
        assert response['error']['code'] == 'conflict'
    else:
        assert response['ok'] is True, response
        assert response['body']['state'] == expected


async def _pending_count(factory: Factory) -> int:
    async with factory() as db:
        rows = await db.scalars(
            select(result_model.Artifact).where(result_model.Artifact.state.in_(('declared', 'uploading')))
        )
        return len(list(rows))


@pytest.mark.parametrize(('op', 'result', 'left', 'run_change', 'round_change', 'changes'), _TABLES['file_signals'])
async def test_file_commits_raise_the_versions_and_leave_the_signals_of_the_table(  # ruff:ignore[complex-structure]
    person: Person,
    project: UUID,
    isolated_db: Factory,
    monkeypatch: pytest.MonkeyPatch,
    op: str,
    result: str,
    left: int,
    run_change: int,
    round_change: int,
    changes: list[str],
) -> None:
    """Raise run and round versions and record signals exactly as the table says."""
    _, given = await _granted(person, project)
    settled_result = result in ('registered', 'quarantined', 'missing')
    if settled_result:
        initial = left + 1
    elif result == 'stored':
        initial = 1
    else:
        initial = left
    target = 's1-t' if result in ('quarantined', 'missing') else 's1-1'
    pool = ['s1-1', 's1-t']
    artifacts_list = [target, *[item for item in pool if item != target][: initial - 1]]
    assert len(artifacts_list) == initial
    assert (await _send(person, 'tasks.result', _result_with(given, artifacts_list)))['ok'] is True

    if op == 'artifacts.begin':
        before = (await _versions_async(isolated_db), await _signals(isolated_db))
        response = await _begin(person, given, target, _data(given, target))
    elif op == 'artifacts.chunk':
        assert (await _begin(person, given, target, _data(given, target)))['ok'] is True
        before = (await _versions_async(isolated_db), await _signals(isolated_db))
        data = _data(given, target)
        response = await _chunk(person, given, target, data[:4], 0)
    elif op == 'artifacts.status':
        assert (await _begin(person, given, target, _data(given, target)))['ok'] is True
        before = (await _versions_async(isolated_db), await _signals(isolated_db))
        response = await _status(person, given, target)
    elif result == 'stored':
        assert (await _upload(person, given, target, _data(given, target)))['ok'] is True
        before = (await _versions_async(isolated_db), await _signals(isolated_db))
        response = await _finish(person, given, target, upload_id='UP1')
    elif result in ('uploading', 'ok'):
        raise AssertionError('handled above')
    elif result in ('unavailable', 'conflict'):
        data = _data(given, target)
        declared = len(data) + (1 if result == 'conflict' else 0)
        assert (
            await _send(
                person,
                'artifacts.begin',
                _key_body(given, target, upload_id='UP1', size_bytes=declared),
            )
        )['ok'] is True
        await _put_chunks(person, given, target, data)
        before = (await _versions_async(isolated_db), await _signals(isolated_db))
        if result == 'unavailable':

            def fail_put(*_args: object, **_kwargs: object) -> None:
                raise OSError('storage unavailable')

            monkeypatch.setattr(storage, 'put_object', fail_put)
        response = await _finish(person, given, target, upload_id='UP1')
    else:
        data = _SECRET if result == 'quarantined' else b'' if result == 'missing' else _data(given, target)
        if op == 'artifacts.finish':
            assert (await _begin(person, given, target, data))['ok'] is True
            await _put_chunks(person, given, target, data)
            before = (await _versions_async(isolated_db), await _signals(isolated_db))
            response = await _finish(person, given, target, upload_id='UP1')
        else:
            before = (await _versions_async(isolated_db), await _signals(isolated_db))
            response = await _fail(person, given, target)

    after_versions = await _versions_async(isolated_db)
    after_signals = await _signals(isolated_db)
    if result == 'unavailable':
        assert response['ok'] is False and response['error']['code'] == 'unavailable'
    elif result == 'conflict':
        assert response['ok'] is False and response['error']['code'] == 'conflict'
    elif result == 'ok':
        assert response['ok'] is True
    else:
        expected_state = {'registered': 'complete', 'quarantined': 'complete', 'missing': 'failed'}.get(
            result, 'complete'
        )
        assert response['ok'] is True, response
        if op == 'artifacts.begin' or op == 'artifacts.status':
            assert response['body']['state'] == 'uploading'
        elif op == 'artifacts.fail':
            assert response['body']['state'] == 'failed'
        else:
            assert response['body']['state'] == expected_state
    assert await _pending_count(isolated_db) == left
    assert after_versions == (
        before[0][0] + run_change,
        before[0][1] + round_change,
    )
    assert sorted(after_signals[len(before[1]) :]) == sorted(changes)


@pytest.mark.parametrize(('table_request', 'has_temp', 'expected'), _TABLES['after_unavailable'])
async def test_a_storage_failure_leaves_the_round_for_the_next_request_as_the_table_says(
    person: Person,
    project: UUID,
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    table_request: str,
    has_temp: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    expected: str,
) -> None:
    """Keep the upload round for the next request after an unavailable finish."""
    _, given = await _granted(person, project)
    artifact_id = 's1-1'
    assert (await _send(person, 'tasks.result', _result_with(given, [artifact_id])))['ok'] is True
    data = _data(given, artifact_id)
    assert (await _begin(person, given, artifact_id, data, upload_id='UP1'))['ok'] is True
    await _put_chunks(person, given, artifact_id, data)
    original_put = storage.put_object

    def fail_put(*_args: object, **_kwargs: object) -> None:
        raise OSError('storage unavailable')

    monkeypatch.setattr(storage, 'put_object', fail_put)
    failed = await _finish(person, given, artifact_id, upload_id='UP1', request_id='finish-one')
    assert failed['ok'] is False and failed['error']['code'] == 'unavailable'
    artifact_key = (UUID(given['task_id']), given['dispatch_gen'], artifact_id)
    if not has_temp:
        app.state.evidence_uploads.discard(artifact_key)
    assert len(_temp_files(app)) == (1 if has_temp else 0)

    monkeypatch.setattr(storage, 'put_object', original_put)
    if table_request == 'status':
        response = await _status(person, given, artifact_id)
        assert response['ok'] is True, response
        assert response['body'] == {
            'artifact_id': artifact_id,
            'upload_id': 'UP1',
            'state': 'uploading',
        }
    elif table_request == 'same_finish':
        response = await _finish(person, given, artifact_id, upload_id='UP1', request_id='finish-one')
        if expected == 'process':
            assert response['ok'] is True, response
            assert response['body']['state'] == 'complete'
        else:
            assert response['ok'] is False and response['error']['code'] == 'conflict'
    else:
        assert table_request == 'begin_new_upload'
        response = await _begin(person, given, artifact_id, data, upload_id='UP2')
        assert response['ok'] is True, response
        assert response['body'] == {
            'artifact_id': artifact_id,
            'upload_id': 'UP2',
            'state': 'uploading',
        }
    if table_request == 'same_finish' and expected == 'process':
        async with person.sessions() as db:
            [row] = await _artifact_rows(db)
        assert row['state'] == 'registered'
        assert _temp_files(app) == []


@pytest.mark.parametrize(('result', 'lookup', 'kept', 'state_out', 'answer'), _TABLES['finish_saves'])
async def test_finish_saves_keep_or_delete_the_object_and_answer_as_the_table_says(  # ruff:ignore[complex-structure]
    person: Person,
    project: UUID,
    isolated_db: Factory,
    app: FastAPI,
    worker_upload_client: S3Client,
    monkeypatch: pytest.MonkeyPatch,
    result: str,
    lookup: str | None,
    kept: str,
    state_out: str,
    answer: str,
) -> None:
    """Keep or delete the put object and answer as the finish-save table says."""
    _, given = await _granted(person, project)
    artifact_id = 's1-1'
    run_id = UUID(given['attempt_id'])
    assert (await _send(person, 'tasks.result', _result_with(given, [artifact_id])))['ok'] is True
    data = _data(given, artifact_id)
    expected_upload = 'UP2' if result == 'upload_replaced' else 'UP1'
    started = threading.Event()
    release = threading.Event()
    original_put = storage.put_object
    response: dict[str, Any]
    finish_task: asyncio.Task[dict[str, Any]] | None = None

    def slow_put(client: S3Client, bucket: str, key: str, raw: bytes) -> None:
        started.set()
        if not release.wait(5):
            raise OSError('test did not release the put')
        original_put(client, bucket, key, raw)

    if result == 'registered':
        response = await _upload(person, given, artifact_id, data, upload_id='UP1')
    elif result == 'put_failed':
        assert (await _begin(person, given, artifact_id, data))['ok'] is True
        await _put_chunks(person, given, artifact_id, data)

        def fail_put(*_args: object, **_kwargs: object) -> None:
            raise OSError('storage unavailable')

        monkeypatch.setattr(storage, 'put_object', fail_put)
        response = await _finish(person, given, artifact_id, upload_id='UP1')
    elif result == 'rolled_back':
        assert (await _begin(person, given, artifact_id, data))['ok'] is True
        await _put_chunks(person, given, artifact_id, data)

        async def fail_register(  # ruff:ignore[unused-async]
            *_args: object, **_kwargs: object
        ) -> Any:
            raise RuntimeError('registration rolled back')

        monkeypatch.setattr(task_artifacts, 'finish_register', fail_register)
        response = await _finish(person, given, artifact_id, upload_id='UP1')
    else:
        assert (await _begin(person, given, artifact_id, data, upload_id='UP1'))['ok'] is True
        await _put_chunks(person, given, artifact_id, data, upload_id='UP1')
        monkeypatch.setattr(storage, 'put_object', slow_put)
        finish_task = asyncio.create_task(
            _finish(person, given, artifact_id, upload_id='UP1', request_id='finish-save')
        )
        assert await asyncio.to_thread(started.wait, 5)
        if result == 'upload_replaced':
            replaced = await _begin(person, given, artifact_id, data, upload_id='UP2')
            assert replaced['ok'] is True
        elif result == 'already_settled':
            settled = await _fail(person, given, artifact_id)
            assert settled['ok'] is True
        elif result == 'closed_by_server':
            await _close_assignment(isolated_db, person)
        elif result == 'registration_changed':
            async with isolated_db.begin() as db:
                registration = await db.scalar(select(DaemonRegistration))
                assert registration is not None
                registration.retired_at = person.clock[0]
                registration.retire_reason = 'replaced'
        else:
            assert result == 'commit_unknown'
            original_commit = db_module._commit

            if lookup == 'found':

                async def commit_found(db: AsyncSession) -> None:
                    await original_commit(db)
                    raise ConnectionError('commit response lost')

                monkeypatch.setattr(db_module, '_commit', commit_found)
            else:

                async def commit_lost(  # ruff:ignore[unused-async]
                    db: AsyncSession,
                ) -> None:
                    db_module.keep_side_effects(db, reason='connection lost')
                    raise ConnectionError('commit response lost')

                monkeypatch.setattr(db_module, '_commit', commit_lost)
                if lookup == 'failed':

                    async def fail_lookup(  # ruff:ignore[unused-async]
                        *_args: object, **_kwargs: object
                    ) -> Any:
                        raise TimeoutError('lookup failed')

                    monkeypatch.setattr(task_artifacts, 'finish_lookup', fail_lookup)
        release.set()
        assert finish_task is not None
        response = await finish_task

    if answer == 'stored':
        assert response['ok'] is True, response
        assert response['body']['state'] == ('complete' if state_out == 'registered' else 'failed')
    else:
        assert response['ok'] is False, response
        expected_code = {
            'unavailable': 'unavailable',
            'conflict': 'conflict',
            'stale_dispatch': 'stale_dispatch',
            'stale_epoch': 'stale_epoch',
        }[answer]
        assert response['error']['code'] == expected_code
        assert response['error']['retryable'] is (expected_code == 'unavailable')

    async with isolated_db() as db:
        [artifact] = await _artifact_rows(db)
        evidence = await _evidence_rows(db)
        run = await db.scalar(select(run_model.Run))
    if state_out == 'registered':
        assert artifact['state'] == 'registered'
        assert artifact['upload_id'] == 'UP1'
        assert artifact['size'] == len(data)
        assert artifact['reason'] is None
        assert len(evidence) == 1
        assert run is not None and run.status == 'recorded'
    elif state_out == 'settled':
        assert artifact['state'] == 'missing'
        assert artifact['size'] is None
        assert artifact['reason'] == 'not_created'
        assert evidence == []
        assert run is not None and run.ended_at is not None
    else:
        assert artifact['state'] == 'uploading'
        assert artifact['upload_id'] == expected_upload
        assert artifact['size'] == len(data)
        assert evidence == []
        assert run is not None and run.status == 'running'
    keys = await _object_keys(worker_upload_client, run_id)
    assert len(keys) == (1 if kept == 'keep' else 0)
    expected_temp = (
        0
        if result
        in (
            'registered',
            'already_settled',
            'closed_by_server',
            'registration_changed',
        )
        or (result == 'commit_unknown' and lookup == 'found')
        else 1
    )
    assert len(_temp_files(app)) == expected_temp


async def test_a_quarantined_secret_file_leaves_no_original_or_object(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    app: FastAPI,
    worker_upload_client: S3Client,
) -> None:
    """Treat the joined secret as one suspicious file, store only its safe code and never put it."""
    _, given = await _granted(person, project)
    report = _result_with(given, ['s1-t'])
    assert (await _send(person, 'tasks.result', report))['ok'] is True
    run_id = UUID(given['attempt_id'])
    expected_reason = evidence_rules.classify_file('txt', _SECRET).reason
    assert expected_reason == 'named_secret'
    logged: list[str] = []
    sink = logger.add(logged.append, level='DEBUG')
    try:
        assert (await _begin(person, given, 's1-t', _SECRET, upload_id='UP1'))['ok'] is True
        await _put_chunks(person, given, 's1-t', _SECRET, size=4)
        finished = await _finish(person, given, 's1-t', upload_id='UP1')
    finally:
        logger.remove(sink)

    assert finished['ok'] is True, finished
    assert finished['body'] == {'artifact_id': 's1-t', 'upload_id': 'UP1', 'state': 'complete'}
    async with isolated_db() as db:
        [artifact] = await _artifact_rows(db)
        assert artifact == {
            'artifact_id': 's1-t',
            'step_id': '1',
            'state': 'quarantined',
            'upload_id': 'UP1',
            'upload_round': 1,
            'size': None,
            'reason': expected_reason,
        }
        assert await _evidence_rows(db) == []
        stored_text: list[str] = [
            json.dumps(audit.details, ensure_ascii=False) + str(audit.reason_code)
            for audit in await db.scalars(select(Audit))
        ]
        for seal in await db.scalars(select(result_model.Seal)):
            stored_text.extend((json.dumps(seal.items, ensure_ascii=False), seal.manifest_hash.hex()))
        stored_text.extend(f'{run.verdict} {run.reason}' for run in await db.scalars(select(run_model.Run)))
    assert _SECRET.decode() not in ''.join(stored_text) + ''.join(logged)
    assert hashlib.sha256(_SECRET).hexdigest() not in ''.join(stored_text) + ''.join(logged)
    assert await _object_keys(worker_upload_client, run_id) == []
    assert _temp_files(app) == []
    assert await _run(isolated_db) == ('recorded', 'PASS', 'all as expected', True)
    [(items, seal_hash)] = await _seals(isolated_db)
    assert items == [
        {
            'artifact_id': 's1-t',
            'step_id': '1',
            'state': 'quarantined',
            'reason': expected_reason,
        }
    ]
    assert artifact_rules.seal_manifest(items)[1] == seal_hash
    reviewed = await _reviews(isolated_db)
    assert len(reviewed) == 1 and reviewed[0][3] == seal_hash


async def test_a_missing_file_can_be_failed_and_the_last_file_ends_the_run(
    person: Person, project: UUID, isolated_db: Factory, app: FastAPI
) -> None:
    """Settle one listed place as missing, clean its temp, and wait for the other file."""
    _, given = await _granted(person, project)
    assert (await _send(person, 'tasks.result', _result_with(given, ['s1-t', 's2-1'])))['ok'] is True
    data = _data(given, 's1-t')
    assert (await _begin(person, given, 's1-t', data, upload_id='UP1'))['ok'] is True
    assert len(_temp_files(app)) == 1
    failed = await _fail(person, given, 's1-t', reason='bad reason!')
    assert failed['ok'] is True, failed
    assert failed['body'] == {'artifact_id': 's1-t', 'upload_id': 'UP1', 'state': 'failed'}
    assert _temp_files(app) == []
    async with isolated_db() as db:
        rows = await _artifact_rows(db)
        artifact = next(row for row in rows if row['artifact_id'] == 's1-t')
        assert artifact == {
            'artifact_id': 's1-t',
            'step_id': '1',
            'state': 'missing',
            'upload_id': 'UP1',
            'upload_round': 1,
            'size': None,
            'reason': 'reported_by_pc',
        }
        assert next(row for row in rows if row['artifact_id'] == 's2-1')['state'] == 'declared'
    assert await _run(isolated_db) == ('running', None, None, False)
    assert await _seals(isolated_db) == [] and await _reviews(isolated_db) == []
    assert (await _status(person, given, 's1-t'))['body'] == {
        'artifact_id': 's1-t',
        'upload_id': 'UP1',
        'state': 'failed',
    }
    assert (await _begin(person, given, 's1-t', data, upload_id='UP2'))['error']['code'] == 'conflict'
    repeated = await _finish(person, given, 's1-t', upload_id='UP1')
    assert repeated['ok'] is True and repeated['body']['state'] == 'failed'
    assert (await _fail(person, given, 's1-t'))['body']['state'] == 'failed'

    png = _data(given, 's2-1')
    registered = await _upload(person, given, 's2-1', png, upload_id='UP2')
    assert registered['ok'] is True and registered['body']['state'] == 'complete'
    assert await _run(isolated_db) == ('recorded', 'PASS', 'all as expected', True)
    assert _temp_files(app) == []
    [(items, seal_hash)] = await _seals(isolated_db)
    assert [item['artifact_id'] for item in items] == ['s1-t', 's2-1']
    assert items[0] == {
        'artifact_id': 's1-t',
        'step_id': '1',
        'state': 'missing',
        'reason': 'reported_by_pc',
    }
    assert items[1]['bytes'] == len(png)
    assert artifact_rules.seal_manifest(items)[1] == seal_hash


async def test_two_last_files_finishing_together_seal_and_judge_once(
    person: Person, project: UUID, isolated_db: Factory, app: FastAPI
) -> None:
    """Serialize the final two commits under the round lock and conclude the run once."""
    _, given = await _granted(person, project)
    assert (await _send(person, 'tasks.result', _result_with(given, ['s1-1', 's2-1'])))['ok'] is True
    png = _data(given, 's1-1')
    other = _data(given, 's2-1')
    assert (await _begin(person, given, 's1-1', png, upload_id='UP1'))['ok'] is True
    await _put_chunks(person, given, 's1-1', png, upload_id='UP1')
    assert (await _begin(person, given, 's2-1', other, upload_id='UP2'))['ok'] is True
    await _put_chunks(person, given, 's2-1', other, upload_id='UP2')
    before_versions = await _versions_async(isolated_db)
    before_signals = await _signals(isolated_db)
    first, second = await asyncio.gather(
        _finish(person, given, 's1-1', upload_id='UP1'),
        _finish(person, given, 's2-1', upload_id='UP2'),
    )
    assert first['ok'] is True and first['body']['state'] == 'complete'
    assert second['ok'] is True and second['body']['state'] == 'complete'
    assert await _run(isolated_db) == ('recorded', 'PASS', 'all as expected', True)
    assert len(await _seals(isolated_db)) == 1
    assert len(await _reviews(isolated_db)) == 1
    assert len(await _evidence_rows_in(isolated_db)) == 2
    assert _temp_files(app) == []
    after_versions = await _versions_async(isolated_db)
    assert after_versions == (before_versions[0] + 2, before_versions[1] + 1)
    assert sorted((await _signals(isolated_db))[len(before_signals) :]) == [
        'round.changed',
        'run.changed',
        'run.changed',
    ]


async def _evidence_rows_in(factory: Factory) -> list[dict[str, Any]]:
    async with factory() as db:
        return await _evidence_rows(db)


async def test_another_model_with_files_waits_for_them_and_ends_without_verdict(
    person: Person, project: UUID, isolated_db: Factory, app: FastAPI
) -> None:
    """Show steps and wait for files, but never give the other model's work a verdict."""
    _, given = await _granted(person, project)
    report = _result_with(given, ['s1-1'], observed_model='another-model')
    assert (await _send(person, 'tasks.result', report))['ok'] is True
    assert await _run(isolated_db) == ('running', None, None, False)
    assert await _seals(isolated_db) == [] and await _reviews(isolated_db) == []
    png = _data(given, 's1-1')
    finished = await _upload(person, given, 's1-1', png, upload_id='UP1')
    assert finished['ok'] is True and finished['body']['state'] == 'complete'
    assert await _run(isolated_db) == ('aborted', None, None, True)
    assert await _closures(isolated_db) == [('model_mismatch', None, None)]
    assert await _reviews(isolated_db) == []
    [(items, seal_hash)] = await _seals(isolated_db)
    assert items == [
        {
            'artifact_id': 's1-1',
            'step_id': '1',
            'state': 'registered',
            'bytes': len(png),
            'sha256': hashlib.sha256(png).hexdigest(),
        }
    ]
    assert artifact_rules.seal_manifest(items)[1] == seal_hash


async def test_a_server_restart_forgets_received_chunks_and_a_new_round_continues(
    person: Person, project: UUID, isolated_db: Factory, app: FastAPI
) -> None:
    """Clear the temp folder on startup, answer conflict for the old round and take a new one."""
    _, given = await _granted(person, project)
    assert (await _send(person, 'tasks.result', _result_with(given, ['s1-1'])))['ok'] is True
    png = _data(given, 's1-1')
    assert (await _begin(person, given, 's1-1', png, upload_id='UP1'))['ok'] is True
    await _put_chunks(person, given, 's1-1', png, upload_id='UP1', stop=1)
    assert len(_temp_files(app)) == 1
    app.state.evidence_uploads.reset()
    assert _temp_files(app) == []
    old = await _finish(person, given, 's1-1', upload_id='UP1')
    assert old['ok'] is False and old['error']['code'] == 'conflict'
    assert (await _begin(person, given, 's1-1', png, upload_id='UP1'))['error']['code'] == 'conflict'
    assert (await _status(person, given, 's1-1'))['body']['state'] == 'uploading'
    assert (await _begin(person, given, 's1-1', png, upload_id='UP2'))['body']['state'] == 'uploading'
    await _put_chunks(person, given, 's1-1', png, upload_id='UP2')
    new = await _finish(person, given, 's1-1', upload_id='UP2')
    assert new['ok'] is True and new['body']['state'] == 'complete'
    assert await _run(isolated_db) == ('recorded', 'PASS', 'all as expected', True)
    assert _temp_files(app) == []


async def test_a_finish_cancelled_while_putting_still_registers_the_file(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    app: FastAPI,
    worker_upload_client: S3Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finish the started put and registration even when the caller stopped waiting."""
    _, given = await _granted(person, project)
    artifact_id = 's1-1'
    assert (await _send(person, 'tasks.result', _result_with(given, [artifact_id])))['ok'] is True
    data = _data(given, artifact_id)
    assert (await _begin(person, given, artifact_id, data))['ok'] is True
    await _put_chunks(person, given, artifact_id, data)
    started = threading.Event()
    release = threading.Event()
    original_put = storage.put_object

    def slow_put(client: S3Client, bucket: str, key: str, raw: bytes) -> None:
        started.set()
        if not release.wait(5):
            raise OSError('test did not release the put')
        original_put(client, bucket, key, raw)

    monkeypatch.setattr(storage, 'put_object', slow_put)
    finish_task = asyncio.create_task(
        _finish(person, given, artifact_id, upload_id='UP1', request_id='cancelled-finish')
    )
    assert await asyncio.to_thread(started.wait, 5)
    finish_task.cancel()
    await asyncio.sleep(0)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await finish_task

    assert await _run(isolated_db) == ('recorded', 'PASS', 'all as expected', True)
    async with isolated_db() as db:
        [artifact] = await _artifact_rows(db)
        rows = await _evidence_rows(db)
    assert artifact['state'] == 'registered'
    assert len(rows) == 1
    assert len(await _object_keys(worker_upload_client, UUID(given['attempt_id']))) == 1
    assert _temp_files(app) == []


async def test_undeclared_places_and_size_mismatch_follow_the_contract_errors(
    person: Person, project: UUID, app: FastAPI
) -> None:
    """Reject undeclared places and discard a mismatched upload round."""
    _, given = await _granted(person, project)
    assert (await _send(person, 'tasks.result', _result_with(given, ['s1-1'])))['ok'] is True
    unknown = 'not-a-slot'
    assert (await _begin(person, given, unknown, b'x'))['error']['code'] == 'artifact_not_declared'
    assert (await _status(person, given, unknown))['error']['code'] == 'artifact_not_declared'
    assert (await _fail(person, given, unknown))['error']['code'] == 'artifact_not_declared'
    assert (await _chunk(person, given, unknown, b'x', 0))['error']['code'] == 'conflict'
    assert (await _finish(person, given, unknown))['error']['code'] == 'conflict'

    data = _data(given, 's1-1')
    assert (
        await _send(
            person,
            'artifacts.begin',
            _key_body(given, 's1-1', upload_id='UP1', size_bytes=len(data) + 1),
        )
    )['ok'] is True
    await _put_chunks(person, given, 's1-1', data)
    mismatch = await _finish(person, given, 's1-1', upload_id='UP1')
    assert mismatch['ok'] is False and mismatch['error']['code'] == 'conflict'
    assert _temp_files(app) == []
    assert (await _status(person, given, 's1-1'))['body'] == {
        'artifact_id': 's1-1',
        'upload_id': 'UP1',
        'state': 'uploading',
    }
    assert (await _begin(person, given, 's1-1', data, upload_id='UP2'))['body']['state'] == 'uploading'
    await _put_chunks(person, given, 's1-1', data, upload_id='UP2')
    fixed = await _finish(person, given, 's1-1', upload_id='UP2')
    assert fixed['ok'] is True and fixed['body']['state'] == 'complete'


async def test_the_database_refuses_bad_artifact_states_and_evidence_shapes(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Accept only settled artifact shapes and valid evidence identities and sizes."""
    _, given = await _granted(person, project)
    assert (await _send(person, 'tasks.result', _result_with(given, ['s1-1', 's2-1'])))['ok'] is True
    artifacts_table = result_model.Artifact
    where = (artifacts_table.job_id == UUID(given['task_id']), artifacts_table.assignment_no == 1)
    for values in (
        {'state': 'quarantined', 'size': 5, 'reason': 'named_secret'},
        {'state': 'missing', 'size': None, 'reason': None},
        {'state': 'missing', 'size': None, 'reason': 'Named-Secret'},
        {'state': 'uploading', 'size': -1, 'reason': None},
    ):
        with pytest.raises(IntegrityError):
            async with isolated_db.begin() as db:
                await db.execute(
                    update(artifacts_table)
                    .where(*where, artifacts_table.artifact_id == 's1-1')
                    .values(upload_id='UP1', upload_round=1, **values)
                )
    async with isolated_db.begin() as db:
        await db.execute(
            update(artifacts_table)
            .where(*where, artifacts_table.artifact_id == 's1-1')
            .values(state='registered', size=5, reason=None, upload_id='UP1', upload_round=1)
        )
    run_id = UUID(given['attempt_id'])
    key = f'evidence/{run_id}/database-check'
    evidence = {
        'run_id': run_id,
        'step_id': '1',
        'object_key': key,
        'bytes': 5,
        'sha256': hashlib.sha256(b'x').digest(),
        'registered_at': person.clock[0],
    }
    async with isolated_db.begin() as db:
        db.add(result_model.Evidence(id=UUID(int=1), artifact_id='s1-1', **evidence))
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(result_model.Evidence(id=UUID(int=2), artifact_id='s2-1', **evidence))
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(
                result_model.Evidence(
                    id=UUID(int=3),
                    artifact_id='s1-1',
                    **(evidence | {'object_key': f'evidence/{run_id}/other'}),
                )
            )
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            await db.execute(
                update(artifacts_table)
                .where(*where, artifacts_table.artifact_id == 's2-1')
                .values(state='registered', size=5, reason=None, upload_id='UP1', upload_round=1)
            )
            db.add(
                result_model.Evidence(
                    id=UUID(int=4),
                    artifact_id='s2-1',
                    **(evidence | {'object_key': f'evidence/{run_id}/bad-bytes', 'bytes': 0}),
                )
            )
    async with isolated_db.begin() as db:
        await db.execute(
            update(artifacts_table)
            .where(*where, artifacts_table.artifact_id == 's1-1')
            .values(state='missing', size=None, reason='file_missing')
        )


async def test_files_keep_arriving_after_the_requester_loses_project_access(
    person: Person, project: UUID, isolated_db: Factory, app: FastAPI
) -> None:
    """Keep receiving files for an execution that was already allowed."""
    _, given = await _granted(person, project)
    assert (await _send(person, 'tasks.result', _result_with(given, ['s1-1'])))['ok'] is True
    await _leave_project(person)
    pg = _data(given, 's1-1')
    finished = await _upload(person, given, 's1-1', pg, upload_id='UP1')
    assert finished['ok'] is True and finished['body']['state'] == 'complete'
    assert await _run(isolated_db) == ('recorded', 'PASS', 'all as expected', True)
    assert _temp_files(app) == []


async def test_a_credential_lock_failure_after_put_removes_the_object_once(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    app: FastAPI,
    worker_upload_client: S3Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Delete the new object when the final credential check fails, without deleting it twice."""
    _, given = await _granted(person, project)
    artifact_id = 's1-1'
    assert (await _send(person, 'tasks.result', _result_with(given, [artifact_id])))['ok'] is True
    data = _data(given, artifact_id)
    assert (await _begin(person, given, artifact_id, data, upload_id='UP1'))['ok'] is True
    await _put_chunks(person, given, artifact_id, data)
    started = threading.Event()
    release = threading.Event()
    original_put = storage.put_object

    def slow_put(client: S3Client, bucket: str, key: str, raw: bytes) -> None:
        started.set()
        if not release.wait(5):
            raise OSError('test did not release the put')
        original_put(client, bucket, key, raw)

    monkeypatch.setattr(storage, 'put_object', slow_put)
    finish_task = asyncio.create_task(_finish(person, given, artifact_id, upload_id='UP1', request_id='locked-finish'))
    assert await asyncio.to_thread(started.wait, 5)
    deleted: list[str] = []
    original_delete = storage.delete_object

    def record_delete(client: S3Client, bucket: str, key: str) -> None:
        deleted.append(key)
        original_delete(client, bucket, key)

    class LockTimeoutError(Exception):
        sqlstate = '55P03'

    def fail_lock(*_args: object, **_kwargs: object) -> None:
        raise DBAPIError('SELECT', {}, LockTimeoutError())

    monkeypatch.setattr(storage, 'delete_object', record_delete)
    monkeypatch.setattr(user_daemon, 'lock_control_credential', fail_lock)
    release.set()
    response = await finish_task
    assert response['ok'] is False, response
    assert response['error'] == {'code': 'unavailable', 'retryable': True}
    assert await _object_keys(worker_upload_client, UUID(given['attempt_id'])) == []
    assert len(deleted) == 1
    assert len(_temp_files(app)) == 1
    async with isolated_db() as db:
        [artifact] = await _artifact_rows(db)
    assert artifact['state'] == 'uploading'


async def test_a_cancelled_begin_does_not_replace_a_newer_round(
    person: Person, project: UUID, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hold the row transaction until the old worker thread ends so a new round keeps its temp file."""
    _, given = await _granted(person, project)
    assert (await _send(person, 'tasks.result', _result_with(given, ['s1-1'])))['ok'] is True
    data = _data(given, 's1-1')
    uploads = app.state.evidence_uploads
    original_begin = uploads.begin
    started = threading.Event()
    release = threading.Event()
    calls = [0]

    def delayed_begin(key: tuple[UUID, int, str], **kwargs: object) -> bool:
        calls[0] += 1
        if calls[0] == 1:
            started.set()
            if not release.wait(5):
                raise OSError('test did not release the begin')
        return original_begin(key, **kwargs)

    monkeypatch.setattr(uploads, 'begin', delayed_begin)
    old_task = asyncio.create_task(_begin(person, given, 's1-1', data, upload_id='UP1'))
    assert await asyncio.to_thread(started.wait, 5)
    old_task.cancel()
    await asyncio.sleep(0.05)
    new_task = asyncio.create_task(_begin(person, given, 's1-1', data, upload_id='UP2'))
    try:
        await asyncio.sleep(0.1)
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await old_task
    newer = await new_task
    assert newer['ok'] is True, newer
    assert newer['body'] == {'artifact_id': 's1-1', 'upload_id': 'UP2', 'state': 'uploading'}
    chunk = await _chunk(person, given, 's1-1', data[:4], 0, upload_id='UP2')
    assert chunk['ok'] is True, chunk


async def test_settled_answers_remove_the_remaining_temp_file(
    person: Person,
    project: UUID,
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Drop the temp file when status or finish reports a quarantined place after a lost lookup."""
    _, given = await _granted(person, project)
    assert (await _send(person, 'tasks.result', _result_with(given, ['s1-t', 's2-t'])))['ok'] is True
    for artifact_id, upload_id in (('s1-t', 'UP1'), ('s2-t', 'UP2')):
        assert (await _begin(person, given, artifact_id, _SECRET, upload_id=upload_id))['ok'] is True
        await _put_chunks(person, given, artifact_id, _SECRET, upload_id=upload_id, size=4)
    uploads = app.state.evidence_uploads
    job_id = UUID(given['task_id'])

    def key(artifact_id: str) -> tuple[UUID, int, str]:
        return (job_id, 1, artifact_id)

    original_commit = db_module._commit
    original_lookup = task_artifacts.finish_lookup

    async def commit_lost(db: AsyncSession) -> None:
        await original_commit(db)
        raise ConnectionError('commit response lost')

    async def fail_lookup(*_args: object, **_kwargs: object) -> Any:  # ruff:ignore[unused-async]
        raise TimeoutError('lookup failed')

    def lose_lookup() -> None:
        monkeypatch.setattr(db_module, '_commit', commit_lost)
        monkeypatch.setattr(task_artifacts, 'finish_lookup', fail_lookup)

    def restore_lookup() -> None:
        monkeypatch.setattr(db_module, '_commit', original_commit)
        monkeypatch.setattr(task_artifacts, 'finish_lookup', original_lookup)

    lose_lookup()
    first = await _finish(person, given, 's1-t', upload_id='UP1')
    restore_lookup()
    assert first['ok'] is False and first['error']['code'] == 'unavailable'
    assert uploads.matches(key('s1-t'), round_no=1, upload_id='UP1')
    assert len(_temp_files(app)) == 2

    status = await _status(person, given, 's1-t')
    assert status['ok'] is True, status
    assert status['body'] == {'artifact_id': 's1-t', 'upload_id': 'UP1', 'state': 'complete'}
    assert not uploads.matches(key('s1-t'), round_no=1, upload_id='UP1')
    assert len(_temp_files(app)) == 1

    lose_lookup()
    second = await _finish(person, given, 's2-t', upload_id='UP2')
    restore_lookup()
    assert second['ok'] is False and second['error']['code'] == 'unavailable'
    assert uploads.matches(key('s2-t'), round_no=1, upload_id='UP2')
    assert len(_temp_files(app)) == 1

    repeated = await _finish(person, given, 's2-t', upload_id='UP2')
    assert repeated['ok'] is True, repeated
    assert repeated['body'] == {'artifact_id': 's2-t', 'upload_id': 'UP2', 'state': 'complete'}
    assert not uploads.matches(key('s2-t'), round_no=1, upload_id='UP2')
    assert _temp_files(app) == []


async def test_cancelled_begins_release_their_temp_slots(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove the temp file of a cancelled begin so it does not hold one of the four upload slots."""
    _, given = await _granted(person, project)
    artifacts_list = ['s1-1', 's1-2', 's1-t', 's2-1', 's2-2']
    assert (await _send(person, 'tasks.result', _result_with(given, artifacts_list)))['ok'] is True
    uploads = app.state.evidence_uploads
    original_begin = uploads.begin
    for number, artifact_id in enumerate(artifacts_list[:4], start=1):
        started = threading.Event()
        release = threading.Event()

        def delayed_begin(
            key: tuple[UUID, int, str],
            *,
            _started: threading.Event = started,
            _release: threading.Event = release,
            **kwargs: object,
        ) -> bool:
            _started.set()
            if not _release.wait(5):
                raise OSError('test did not release the begin')
            return original_begin(key, **kwargs)

        monkeypatch.setattr(uploads, 'begin', delayed_begin)
        task = asyncio.create_task(
            _begin(person, given, artifact_id, _data(given, artifact_id), upload_id=f'UP{number}')
        )
        assert await asyncio.to_thread(started.wait, 5)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert _temp_files(app) == []
    async with isolated_db() as db:
        rows = await _artifact_rows(db)
    assert [row['state'] for row in rows if row['artifact_id'] in artifacts_list[:4]] == ['declared'] * 4
    fifth = await _begin(person, given, 's2-2', _data(given, 's2-2'), upload_id='UP5')
    assert fifth['ok'] is True, fifth
    assert fifth['body'] == {'artifact_id': 's2-2', 'upload_id': 'UP5', 'state': 'uploading'}
