import asyncio

from contextlib import suppress
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.rounds import (
    AddCases,
    Batch,
    BatchResult,
    CancelWaiting,
    CasesAdded,
    ChooseProfile,
    ChosenProfile,
    Cleanup,
    ExecutionView,
    Reason,
    ReplaceAssignees,
    RequestResult,
    RoundAssignees,
    RoundCreate,
    RoundCreated,
    RoundOptions,
    RoundQuery,
    StopView,
    WaitingCancelled,
)
from backend.app.console.service import evidence_download, rounds, run_actions, run_requests
from backend.app.user.security.session import (
    Principal,
    RequireOrigin,
    require_human_credential,
    requires,
    requires_read,
)
from backend.common.http import IdempotencyKey, RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory
from backend.middleware.concurrency_limit_middleware import ExternalIoRoute

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.types import Message, Send

_CHUNK_SEND_TIMEOUT_SECONDS = 30

router = APIRouter(dependencies=[Depends(require_human_credential)], responses=CATALOG_ERRORS)


def _operation(request: Request, **ids: UUID | str) -> str:
    # Use canonical IDs so alternate URL spellings share the same replay key.
    return f'{request.method} {request.app.url_path_for(request.scope["route"].name, **ids)}'


@router.get('/projects/{project_id}/round-options')
async def round_options(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))], db: CurrentReadSession, project_id: UUID
) -> RoundOptions:
    return await rounds.options(db, actor, project_id)


@router.get('/projects/{project_id}/execution-view', response_model_exclude_unset=True)
async def execution_view(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))],
    db: CurrentReadSession,
    project_id: UUID,
    query: Annotated[RoundQuery, Query()],
) -> ExecutionView:
    return await rounds.view(db, actor, project_id, query)


async def _download_slot(request: Request) -> AsyncIterator[None]:
    # Queue before authorization so it stays fresh. Hold the slot through the last send to bound buffered downloads.
    async with request.app.state.evidence_download_slots:
        yield


async def _verified_chunks(content: bytes) -> AsyncIterator[bytes]:
    # Give the transport a chance to apply backpressure before buffering the whole file.
    view = memoryview(content)
    chunk_size = 64 * 1024
    for start in range(0, len(view), chunk_size):
        # Copy each chunk so a stalled transport cannot keep the entire original alive after timeout.
        yield bytes(view[start : start + chunk_size])
        # ASGI send can return immediately. Let the loop process disconnects and drain writes.
        await asyncio.sleep(0)


class _EvidenceResponse(StreamingResponse):
    async def stream_response(self, send: Send) -> None:
        async def send_chunk(message: Message) -> None:
            if message['type'] == 'http.response.body':
                # Time out each send separately so slow clients can finish while they keep making progress.
                async with asyncio.timeout(_CHUNK_SEND_TIMEOUT_SECONDS):
                    await send(message)
            else:
                await send(message)

        # Uvicorn requests a close on an incomplete response, but buffered writes can outlive it.
        with suppress(TimeoutError):
            await super().stream_response(send_chunk)


@router.get(
    '/runs/{run_id}/evidence/{evidence_id}',
    dependencies=[Depends(ExternalIoRoute()), Depends(_download_slot)],
    response_class=Response,
    responses={
        200: {
            'description': '원본 증거 파일',
            'content': {
                'image/png': {'schema': {'type': 'string', 'format': 'binary'}},
                'text/plain; charset=utf-8': {'schema': {'type': 'string', 'format': 'binary'}},
            },
            'headers': {
                'Content-Disposition': {'schema': {'type': 'string'}},
                'X-Content-Type-Options': {'schema': {'type': 'string'}},
                'Cache-Control': {'schema': {'type': 'string'}},
            },
        }
    },
)
async def read_evidence(
    actor: Annotated[Principal, Depends(requires('console.qa.read'))],
    request: Request,
    factory: CurrentSessionFactory,
    run_id: UUID,
    evidence_id: UUID,
) -> Response:
    file = await evidence_download.read(
        factory,
        actor,
        run_id,
        evidence_id,
        storage_client=request.app.state.evidence_upload_client,
        bucket=request.app.state.evidence_bucket,
    )
    return _EvidenceResponse(
        content=_verified_chunks(file.content),
        media_type=file.content_type,
        headers={
            'Content-Length': str(len(file.content)),
            'Content-Disposition': f'attachment; filename="{file.name}"',
            'X-Content-Type-Options': 'nosniff',
            'Cache-Control': 'private, no-store',
        },
    )


@router.get('/me/requests/{key}', response_model_exclude_unset=True)
async def request_result(
    actor: Annotated[Principal, Depends(requires_read())], db: CurrentReadSession, key: str
) -> RequestResult:
    return await rounds.request_result(db, actor, key)


@router.post(
    '/projects/{project_id}/rounds',
    dependencies=[RequireOrigin],
    status_code=201,
    response_model_exclude_unset=True,
)
async def create_round(
    actor: Annotated[Principal, Depends(requires('console.qa.read', 'console.qa.write'))],
    request: Request,
    project_id: UUID,
    body: RoundCreate,
    key: IdempotencyKey,
    factory: CurrentSessionFactory,
    request_id: RequestId,
) -> RoundCreated:
    return await rounds.create(
        factory,
        actor.identity,
        project_id,
        body,
        key,
        request_id,
        operation=_operation(request, project_id=project_id),
        now=datetime.now(UTC),
    )


@router.post('/rounds/{round_id}/cases', dependencies=[RequireOrigin])
async def add_cases(
    actor: Annotated[Principal, Depends(requires('console.qa.read', 'console.qa.write'))],
    request: Request,
    round_id: UUID,
    body: AddCases,
    key: IdempotencyKey,
    factory: CurrentSessionFactory,
    request_id: RequestId,
) -> CasesAdded:
    result = await rounds.modify(
        factory,
        actor.identity,
        round_id,
        body,
        key,
        request_id,
        operation=_operation(request, round_id=round_id),
    )
    assert isinstance(result, CasesAdded)
    return result


@router.put('/rounds/{round_id}/assignees', dependencies=[RequireOrigin])
async def replace_assignees(
    actor: Annotated[Principal, Depends(requires('console.qa.read', 'console.qa.write'))],
    request: Request,
    round_id: UUID,
    body: ReplaceAssignees,
    key: IdempotencyKey,
    factory: CurrentSessionFactory,
    request_id: RequestId,
) -> RoundAssignees:
    result = await rounds.modify(
        factory,
        actor.identity,
        round_id,
        body,
        key,
        request_id,
        operation=_operation(request, round_id=round_id),
    )
    assert isinstance(result, RoundAssignees)
    return result


@router.put('/rounds/{round_id}/my-profiles/{role}', dependencies=[RequireOrigin])
async def choose_my_profile(
    actor: Annotated[Principal, Depends(requires('console.qa.read', 'console.qa.write'))],
    request: Request,
    round_id: UUID,
    role: Literal['tc', 'review'],
    body: ChooseProfile,
    key: IdempotencyKey,
    factory: CurrentSessionFactory,
) -> ChosenProfile:
    return await rounds.choose_profile(
        factory,
        actor.identity,
        round_id,
        role,
        body,
        key,
        operation=_operation(request, round_id=round_id, role=role),
    )


@router.post(
    '/rounds/{round_id}/runs',
    dependencies=[RequireOrigin],
    response_model_exclude_unset=True,
    responses={202: {'model': BatchResult, 'description': 'Accepted or pending items'}},
)
async def request_runs(
    actor: Annotated[Principal, Depends(requires('console.qa.read', 'console.qa.write'))],
    request: Request,
    response: Response,
    round_id: UUID,
    body: Batch,
    key: IdempotencyKey,
    factory: CurrentSessionFactory,
) -> BatchResult:
    result = await run_requests.submit(
        factory,
        actor.identity,
        round_id,
        body,
        key,
        operation=_operation(request, round_id=round_id),
        wake=request.app.state.control_connections.wake,
    )
    if any(item.state != 'rejected' for item in result.items):
        response.status_code = 202
    return result


@router.post('/runs/{run_id}/cancel', dependencies=[RequireOrigin], response_model_exclude_unset=True)
async def cancel_run(
    actor: Annotated[Principal, Depends(requires('console.qa.read', 'console.qa.write'))],
    request: Request,
    run_id: UUID,
    body: CancelWaiting,
    key: IdempotencyKey,
    factory: CurrentSessionFactory,
) -> WaitingCancelled:
    return await run_actions.cancel(
        factory,
        actor.identity,
        run_id,
        body,
        key,
        operation=_operation(request, run_id=run_id),
        notify=request.app.state.control_connections.notify_cancel,
        wake=request.app.state.control_connections.wake,
    )


@router.post(
    '/runs/{run_id}/stop',
    dependencies=[RequireOrigin],
    status_code=202,
    response_model_exclude_unset=True,
)
async def stop_run(
    actor: Annotated[Principal, Depends(requires('console.qa.read', 'console.qa.write'))],
    request: Request,
    run_id: UUID,
    body: Reason,
    key: IdempotencyKey,
    factory: CurrentSessionFactory,
) -> StopView:
    return await run_actions.stop(
        factory,
        actor.identity,
        run_id,
        body,
        key,
        operation=_operation(request, run_id=run_id),
        notify=request.app.state.control_connections.notify_cancel,
    )


@router.post('/runs/{run_id}/cleanup', dependencies=[RequireOrigin])
async def clean_up_run(
    actor: Annotated[Principal, Depends(requires('console.qa.read', 'console.qa.write'))],
    request: Request,
    run_id: UUID,
    body: Reason,
    key: IdempotencyKey,
    factory: CurrentSessionFactory,
) -> Cleanup:
    return await run_actions.clean_up(
        factory,
        actor.identity,
        run_id,
        body,
        key,
        operation=_operation(request, run_id=run_id),
        wake=request.app.state.control_connections.wake,
    )
