import asyncio
import base64
import gc
import hashlib
import threading
import tracemalloc

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from sqlalchemy import select, update

from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import results as result_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import RoundCase
from backend.app.review.model.attempts import ReviewAttempt, ReviewEvidence
from backend.core import storage
from backend.core.conf import settings
from backend.core.evidence_reads import EvidenceReads
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import (
    leave_project,
    other_member,
    replace_pc,
    send_control,
)
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.contract_tables import DAEMON_CONTROL
from tests.support.execution_reports import granted_run, ran_report

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from fastapi import FastAPI
    from mypy_boto3_s3 import S3Client
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_PIECE = 131_072
_CHECKS = DAEMON_CONTROL['x-evidence-read']['checks']


@pytest.fixture
def reads(app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> EvidenceReads:
    cache = EvidenceReads(tmp_path / 'reads')
    cache.reset()
    monkeypatch.setattr(app.state, 'evidence_reads', cache)
    return cache


def _left(cache: EvidenceReads) -> list[Path]:
    return list(cache.root.iterdir())


@dataclass
class Review:
    person: Person
    project: UUID
    sessions: Factory
    client: S3Client
    run_id: UUID
    tc_job: UUID
    job: UUID
    attempt: UUID

    async def store(self, artifact_id: str, data: bytes, *, step: str = '1') -> tuple[UUID, str]:
        evidence_id = uuid4()
        key = f'evidence/{self.run_id}/{evidence_id}'
        await asyncio.to_thread(self.client.put_object, Bucket=settings.S3_BUCKET, Key=key, Body=data)
        async with self.sessions.begin() as db:
            db.add(
                result_model.Evidence(
                    id=evidence_id,
                    run_id=self.run_id,
                    step_id=step,
                    artifact_id=artifact_id,
                    object_key=key,
                    bytes=len(data),
                    sha256=hashlib.sha256(data).digest(),
                    registered_at=self.person.clock[0],
                )
            )
        return evidence_id, key

    async def approve(self, *refs: str) -> None:
        async with self.sessions.begin() as db:
            job = await db.get_one(run_model.Job, self.job)
            assert job.spec is not None
            job.spec = job.spec | {'evidence_refs': list(refs)}

    def body(self, ref: str = 'E1', index: int = 0, **changes: object) -> dict[str, Any]:
        source = {'task_id': str(self.tc_job), 'attempt_id': str(self.run_id), 'dispatch_gen': 1}
        named = {'task_id': str(self.job), 'attempt_id': str(self.attempt), 'dispatch_gen': 1}
        return named | {'source_attempt': source, 'evidence_ref': ref, 'index': index} | changes

    async def read(self, ref: str = 'E1', index: int = 0, **changes: object) -> dict[str, Any]:
        return await send_control(self.person, 'artifacts.read', self.body(ref, index, **changes))

    async def sent(self) -> list[tuple[UUID, object]]:
        async with self.sessions() as db:
            rows = await db.scalars(select(ReviewEvidence))
            return [(row.evidence_id, row.sent_at) for row in rows]


@pytest.fixture
async def review(person: Person, project: UUID, isolated_db: Factory, worker_upload_client: S3Client) -> Review:
    # Reviews are not dispatched by this code, so the open assignment is stored directly.
    _, given = await granted_run(person, project)
    assert (await send_control(person, 'tasks.result', ran_report(given)))['ok'] is True
    run_id, tc_job = UUID(given['attempt_id']), UUID(given['task_id'])
    attempt, job = uuid4(), uuid4()
    async with isolated_db.begin() as db:
        run = await db.get_one(run_model.Run, run_id)
        offered = await db.get_one(dispatch_model.Assignment, (tc_job, 1))
        round_id = await db.scalar(select(RoundCase.round_id).where(RoundCase.id == run.case_id))
        assert round_id is not None
        db.add(
            ReviewAttempt(
                id=attempt,
                run_id=run_id,
                case_id=run.case_id,
                round_id=round_id,
                no=2,
                requester_id=person.owner_id,
                seal_hash=b'0' * 32,
                state='running',
                created_at=person.clock[0],
            )
        )
        await db.flush()
        db.add(
            run_model.Job(
                id=job,
                run_id=run_id,
                owner_id=person.owner_id,
                role='review',
                review_attempt_id=attempt,
                spec={
                    'source_attempt': {'task_id': str(tc_job), 'attempt_id': str(run_id), 'dispatch_gen': 1},
                    'evidence_refs': ['E1'],
                },
                spec_fingerprint='0' * 64,
                queue_no=1000,
                queued_at=person.clock[0],
                state='assigned',
            )
        )
        await db.flush()
        columns = ('device_id', 'generation', 'device_name', 'os', 'arch', 'profile_id', 'revision', 'provider')
        db.add(
            dispatch_model.Assignment(
                job_id=job,
                no=1,
                requested_model='mock-review',
                **{name: getattr(offered, name) for name in columns},
            )
        )
    return Review(person, project, isolated_db, worker_upload_client, run_id, tc_job, job, attempt)


async def test_a_file_is_read_in_pieces_from_one_download_and_its_first_transfer_is_recorded(
    review: Review, reads: EvidenceReads, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = bytes(range(256)) * 1100
    evidence_id, _ = await review.store('E1', data)
    downloads: list[str] = []
    download = storage.download_object

    def counted(*args: Any, **kwargs: Any) -> bool:
        downloads.append(args[2])
        return download(*args, **kwargs)

    monkeypatch.setattr(storage, 'download_object', counted)
    received = b''
    for index in range(3):
        answer = await review.read(index=index)
        assert answer['ok'] is True, answer
        body = answer['body']
        piece = base64.b64decode(body['data_base64'])
        assert body == {
            'evidence_ref': 'E1',
            'index': index,
            'size_bytes': len(data),
            'data_base64': body['data_base64'],
            'last': index == 2,
        }
        assert len(piece) == (_PIECE if index < 2 else len(data) - 2 * _PIECE)
        received += piece
        assert bool(await review.sent()) == (index == 2)
        if index == 0:
            # A grant does not change what the PC may read.
            async with review.sessions.begin() as db:
                await db.execute(
                    update(dispatch_model.Assignment)
                    .where(dispatch_model.Assignment.job_id == review.job)
                    .values(start_request_id='start', start_decision='granted')
                )
    assert received == data
    assert len(downloads) == 1
    first = review.person.clock[0]
    review.person.clock[0] = first + timedelta(seconds=7)
    assert (await review.read(index=2))['ok'] is True
    assert await review.sent() == [(evidence_id, first)]


@pytest.mark.parametrize('lost', ['restart', 'file'])
async def test_a_lost_temporary_file_is_downloaded_again(
    review: Review, reads: EvidenceReads, app: FastAPI, lost: str
) -> None:
    await review.store('E1', b'[test] log\n')
    assert (await review.read())['ok'] is True
    if lost == 'restart':
        restarted = EvidenceReads(reads.root)
        restarted.reset()
        app.state.evidence_reads = restarted
        assert _left(restarted) == []
    else:
        [kept] = _left(reads)
        kept.unlink()
    answer = await review.read()
    assert base64.b64decode(answer['body']['data_base64']) == b'[test] log\n'


async def test_simultaneous_requests_for_one_file_share_its_download(
    review: Review, reads: EvidenceReads, monkeypatch: pytest.MonkeyPatch
) -> None:
    await review.store('E1', b'[test] log\n')
    started, finish = threading.Event(), threading.Event()
    downloads: list[str] = []
    download = storage.download_object

    def held(*args: Any, **kwargs: Any) -> bool:
        downloads.append(args[2])
        started.set()
        assert finish.wait(10)
        return download(*args, **kwargs)

    monkeypatch.setattr(storage, 'download_object', held)
    calls = 0
    joined = asyncio.Event()
    chunk = reads.chunk

    async def observed(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        # The test resumes only after this request waits on the download it shares.
        if calls == 2:
            joined.set()
        return await chunk(*args, **kwargs)

    monkeypatch.setattr(reads, 'chunk', observed)
    requests = [asyncio.create_task(review.read()) for _ in range(2)]
    async with asyncio.timeout(10):
        await joined.wait()
    finish.set()
    answers = await asyncio.gather(*requests)
    assert [answer['ok'] for answer in answers] == [True, True]
    assert len(downloads) == 1 and started.is_set()


async def test_an_assignment_that_closes_during_the_download_sends_and_records_nothing(
    review: Review, reads: EvidenceReads, monkeypatch: pytest.MonkeyPatch
) -> None:
    await review.store('E1', b'[test] log\n')
    started, finish = threading.Event(), threading.Event()
    download = storage.download_object

    def held(*args: Any, **kwargs: Any) -> bool:
        started.set()
        assert finish.wait(10)
        return download(*args, **kwargs)

    monkeypatch.setattr(storage, 'download_object', held)
    request = asyncio.create_task(review.read())
    assert await asyncio.to_thread(started.wait, 10)
    # The download holds no database connection or lock, so this commits while it waits.
    async with asyncio.timeout(10), review.sessions.begin() as db:
        await db.execute(
            update(dispatch_model.Assignment)
            .where(dispatch_model.Assignment.job_id == review.job)
            .values(closed_at=review.person.clock[0], closed_by='server')
        )
    finish.set()
    assert (await request)['error'] == {'code': 'stale_dispatch', 'retryable': False}
    assert await review.sent() == []


type Broken = Callable[[Review, FastAPI, pytest.MonkeyPatch], Awaitable[dict[str, Any]]]


async def _not_review(review: Review, _app: FastAPI, _patch: pytest.MonkeyPatch) -> dict[str, Any]:
    async with review.sessions.begin() as db:
        await db.execute(
            update(dispatch_model.Assignment)
            .where(dispatch_model.Assignment.job_id == review.tc_job)
            .values(closed_at=None, closed_by=None)
        )
    return {'task_id': str(review.tc_job), 'attempt_id': str(review.run_id)}


async def _attempt_ended(review: Review, _app: FastAPI, _patch: pytest.MonkeyPatch) -> dict[str, Any]:
    async with review.sessions.begin() as db:
        await db.execute(
            update(ReviewAttempt)
            .where(ReviewAttempt.id == review.attempt)
            .values(state='ended', end_reason='review_held', ended_at=review.person.clock[0])
        )
    return {}


async def _access_lost(review: Review, _app: FastAPI, _patch: pytest.MonkeyPatch) -> dict[str, Any]:
    await leave_project(review.person)
    return {}


async def _source_differs(review: Review, _app: FastAPI, _patch: pytest.MonkeyPatch) -> dict[str, Any]:  # ruff:ignore[unused-async]
    return {'source_attempt': review.body()['source_attempt'] | {'dispatch_gen': 2}}


async def _ref_not_approved(review: Review, _app: FastAPI, _patch: pytest.MonkeyPatch) -> dict[str, Any]:
    await review.store('E2', b'[test] other\n')
    return {'evidence_ref': 'E2'}


async def _past_end(_review: Review, _app: FastAPI, _patch: pytest.MonkeyPatch) -> dict[str, Any]:  # ruff:ignore[unused-async]
    return {'index': 1}


async def _temp_full(review: Review, app: FastAPI, patch: pytest.MonkeyPatch) -> dict[str, Any]:  # ruff:ignore[unused-async]
    patch.setattr(app.state, 'evidence_reads', EvidenceReads(app.state.evidence_reads.root, max_concurrent=0))
    return {}


async def _storage_down(_review: Review, _app: FastAPI, patch: pytest.MonkeyPatch) -> dict[str, Any]:  # ruff:ignore[unused-async]
    def fail(*_args: object, **_kwargs: object) -> bool:
        raise ConnectionError

    patch.setattr(storage, 'download_object', fail)
    return {}


async def _object_key(review: Review) -> str:
    async with review.sessions() as db:
        key = await db.scalar(select(result_model.Evidence.object_key))
    assert key is not None
    return key


async def _object_missing(review: Review, _app: FastAPI, _patch: pytest.MonkeyPatch) -> dict[str, Any]:
    await asyncio.to_thread(review.client.delete_object, Bucket=settings.S3_BUCKET, Key=await _object_key(review))
    return {}


async def _object_differs(review: Review, data: bytes) -> dict[str, Any]:
    key = await _object_key(review)
    await asyncio.to_thread(review.client.put_object, Bucket=settings.S3_BUCKET, Key=key, Body=data)
    return {}


async def _other_hash(review: Review, _app: FastAPI, _patch: pytest.MonkeyPatch) -> dict[str, Any]:
    return await _object_differs(review, b'[test] LOG\n')


async def _shorter(review: Review, _app: FastAPI, _patch: pytest.MonkeyPatch) -> dict[str, Any]:
    return await _object_differs(review, b'[test]')


async def _longer(review: Review, _app: FastAPI, _patch: pytest.MonkeyPatch) -> dict[str, Any]:
    return await _object_differs(review, b'[test] log\n' * 2)


_BROKEN: dict[str, list[Broken]] = {
    'not_review_assignment': [_not_review],
    'review_attempt_ended': [_attempt_ended],
    'requester_access_lost': [_access_lost],
    'source_attempt_differs': [_source_differs],
    'ref_not_in_job_spec': [_ref_not_approved],
    'index_past_end': [_past_end],
    'temp_full': [_temp_full],
    'storage_failed': [_storage_down],
    'object_missing_or_differs': [_object_missing, _other_hash, _shorter, _longer],
}


@pytest.mark.parametrize(
    ('broken', 'error'),
    [
        pytest.param(broken, check['error'], id=f'{check["when"]}-{broken.__name__}')  # ty: ignore[missing-attribute]
        for check in _CHECKS
        for broken in _BROKEN[check['when']]
    ],
)
async def test_each_contract_refusal(
    review: Review,
    reads: EvidenceReads,
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    broken: Broken,
    error: str,
) -> None:
    await review.store('E1', b'[test] log\n')
    changes = await broken(review, app, monkeypatch)
    answer = await send_control(review.person, 'artifacts.read', review.body() | changes)
    assert answer['error'] == {'code': error, 'retryable': error == 'unavailable'}, answer
    assert await review.sent() == []
    assert _left(app.state.evidence_reads) == []


@pytest.mark.parametrize(
    'named',
    [
        {'task_id': str(uuid4())},
        {'task_id': 'unknown'},
        {'attempt_id': str(uuid4())},
        {'dispatch_gen': 2},
        {'dispatch_gen': 2**40},
    ],
    ids=['other-task', 'malformed-task', 'other-attempt', 'other-assignment', 'huge-assignment'],
)
async def test_a_name_that_is_not_this_pcs_open_assignment_is_stale(
    review: Review, reads: EvidenceReads, named: dict[str, Any]
) -> None:
    await review.store('E1', b'[test] log\n')
    assert (await review.read(**named))['error']['code'] == 'stale_dispatch'


async def test_another_person_cannot_tell_the_assignment_from_an_unknown_one(
    review: Review, reads: EvidenceReads, project: UUID, isolated_db: Factory
) -> None:
    await review.store('E1', b'[test] log\n')
    other, _ = await other_member(review.person, project, isolated_db)
    refused = [
        await send_control(other, 'artifacts.read', review.body()),
        await send_control(other, 'artifacts.read', review.body(task_id=str(uuid4()))),
    ]
    assert [answer['error'] for answer in refused] == [{'code': 'stale_dispatch', 'retryable': False}] * 2


@pytest.mark.parametrize('lost', ['closed', 'earlier_pc', 'unapproved_run', 'session', 'capability', 'replaced'])
async def test_a_connection_or_assignment_that_ended_reads_nothing(
    review: Review, reads: EvidenceReads, project: UUID, administrator: UUID, lost: str
) -> None:
    await review.store('E1', b'[test] log\n')
    assert (await review.read())['ok'] is True
    expected = 'stale_dispatch'
    async with review.sessions.begin() as db:
        offered = update(dispatch_model.Assignment).where(dispatch_model.Assignment.job_id == review.job)
        if lost == 'closed':
            await db.execute(offered.values(closed_at=review.person.clock[0], closed_by='result'))
        elif lost == 'earlier_pc':
            await db.execute(offered.values(generation=review.person.generation - 1))
        elif lost == 'unapproved_run':
            # The reference is approved but this run never registered it.
            job = await db.get_one(run_model.Job, review.job)
            assert job.spec is not None
            job.spec = job.spec | {'evidence_refs': ['E1', 'E9']}
    if lost == 'session':
        review.person.session_id = 'earlier'
        expected = 'stale_session'
    elif lost == 'capability':
        await review.person.hello(capabilities=['exec'])
        expected = 'capability_missing'
    elif lost == 'replaced':
        await (await replace_pc(review.person, project, administrator))()
        expected = 'stale_epoch'
    elif lost == 'unapproved_run':
        expected = 'evidence_unavailable'
    answer = await review.read('E9' if lost == 'unapproved_run' else 'E1')
    assert (answer.get('error') or answer)['code'] == expected, answer


async def test_reading_a_ten_mebibyte_file_does_not_hold_it_in_memory(review: Review, reads: EvidenceReads) -> None:
    size = 10 * 1024 * 1024
    data = hashlib.shake_256(b'[test]').digest(size)
    await review.store('E1', data)
    expected = hashlib.sha256(data).digest()
    del data
    # Load the S3 and request machinery first so that it is not counted.
    assert (await review.read())['ok'] is True
    reads.reset()
    gc.collect()
    received = hashlib.sha256()
    tracemalloc.start()
    try:
        before, _ = tracemalloc.get_traced_memory()
        for index in range(size // _PIECE):
            received.update(base64.b64decode((await review.read(index=index))['body']['data_base64']))
            # The in-process client leaves reference cycles whose timing would otherwise decide the peak.
            gc.collect()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert received.digest() == expected
    print(f'peak added memory: {(peak - before) / 1024 / 1024:.2f} MiB')
    assert peak - before < size // 2
