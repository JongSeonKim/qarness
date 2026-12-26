import asyncio
import base64

from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from backend.app.execution.model import results as result_model
from tests.support.console_execution import send_control
from tests.support.evidence_files import sample_png
from tests.support.execution_reports import output_body, ran_report, step_body, task_key

if TYPE_CHECKING:
    import pytest

    from sqlalchemy.ext.asyncio import AsyncSession

    from tests.support.daemon_person import Person

PNG = sample_png()
TEXT = b'[test] complete\n'


def observe_waiters(slots: asyncio.Semaphore, monkeypatch: pytest.MonkeyPatch) -> asyncio.Queue[None]:
    """Signal each request that reaches a full gate without changing how it waits."""
    waiting: asyncio.Queue[None] = asyncio.Queue()
    acquire = slots.acquire

    async def observed() -> bool:
        if slots.locked():
            waiting.put_nowait(None)
        return await acquire()

    monkeypatch.setattr(slots, 'acquire', observed)
    return waiting


def declared_files(given: dict[str, Any]) -> list[str]:
    return [artifact for step in given['job_spec']['input']['steps'] for artifact in step['artifact_ids']]


def file_data(given: dict[str, Any], artifact_id: str) -> bytes:
    paths = {item['artifact_id']: item['path'] for item in given['job_spec']['artifacts']}
    return PNG if paths[artifact_id].rsplit('.', 1)[-1] == 'png' else TEXT


def key_body(given: dict[str, Any], artifact_id: str, **changes: object) -> dict[str, Any]:
    return task_key(given) | {'artifact_id': artifact_id} | changes


async def begin_upload(
    person: Person,
    given: dict[str, Any],
    artifact_id: str,
    data: bytes,
    *,
    upload_id: str = 'UP1',
) -> dict[str, Any]:
    return await send_control(
        person,
        'artifacts.begin',
        key_body(given, artifact_id, upload_id=upload_id, size_bytes=len(data)),
    )


async def chunk_upload(
    person: Person,
    given: dict[str, Any],
    artifact_id: str,
    chunk: bytes,
    index: int,
    *,
    upload_id: str = 'UP1',
) -> dict[str, Any]:
    return await send_control(
        person,
        'artifacts.chunk',
        key_body(
            given,
            artifact_id,
            upload_id=upload_id,
            index=index,
            data_base64=base64.b64encode(chunk).decode('ascii'),
        ),
    )


async def finish_upload(
    person: Person,
    given: dict[str, Any],
    artifact_id: str,
    *,
    upload_id: str = 'UP1',
    request_id: str | None = None,
) -> dict[str, Any]:
    return await send_control(
        person,
        'artifacts.finish',
        key_body(given, artifact_id, upload_id=upload_id),
        request_id=request_id,
    )


async def status_upload(person: Person, given: dict[str, Any], artifact_id: str) -> dict[str, Any]:
    return await send_control(person, 'artifacts.status', key_body(given, artifact_id))


async def fail_upload(
    person: Person, given: dict[str, Any], artifact_id: str, *, reason: str = 'not_created'
) -> dict[str, Any]:
    return await send_control(person, 'artifacts.fail', key_body(given, artifact_id, reason=reason))


async def put_chunks(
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
        response = await chunk_upload(person, given, artifact_id, chunk, start + index, upload_id=upload_id)
        assert response['ok'] is True, response


async def upload_file(
    person: Person,
    given: dict[str, Any],
    artifact_id: str,
    data: bytes,
    *,
    upload_id: str = 'UP1',
    stop: int | None = None,
) -> dict[str, Any]:
    begun = await begin_upload(person, given, artifact_id, data, upload_id=upload_id)
    assert begun['ok'] is True, begun
    await put_chunks(person, given, artifact_id, data, upload_id=upload_id, stop=stop)
    return await finish_upload(person, given, artifact_id, upload_id=upload_id)


async def evidence_rows(db: AsyncSession) -> list[dict[str, Any]]:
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


def result_with(given: dict[str, Any], artifacts: list[str], **changes: Any) -> dict[str, Any]:
    steps = []
    for spec_step in given['job_spec']['input']['steps']:
        ids = [item for item in artifacts if item in spec_step['artifact_ids']]
        steps.append(step_body(spec_step['step_id'], artifact_ids=ids))
    return ran_report(given, output=output_body(*steps), **changes)
