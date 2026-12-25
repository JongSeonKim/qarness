from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from backend.app.console.api.authorized_writes import (
    AddCasesWrite,
    CancelRunWrite,
    ChooseProfileWrite,
    CleanUpRunWrite,
    ReplaceAssigneesWrite,
    RequestRunsWrite,
    RoundWrite,
    StopRunWrite,
)
from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.rounds import (
    BatchResult,
    CasesAdded,
    ChosenProfile,
    Cleanup,
    ExecutionView,
    RequestResult,
    RoundAssignees,
    RoundCreated,
    RoundOptions,
    RoundQuery,
    StopView,
    WaitingCancelled,
)
from backend.app.console.service import evidence_download, rounds, run_actions, run_requests
from backend.app.user.security.session import (
    CurrentActor,
    ReadActor,
    RequireOrigin,
    require_human_credential,
)
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory
from backend.middleware.concurrency_limit_middleware import ExternalIoRoute

router = APIRouter(dependencies=[Depends(require_human_credential)], responses=CATALOG_ERRORS)


def _operation(request: Request, **ids: UUID | str) -> str:
    """The method and path a request key is bound to, with the IDs in one spelling however the request wrote them."""
    return f'{request.method} {request.app.url_path_for(request.scope["route"].name, **ids)}'


@router.get('/projects/{project_id}/round-options')
async def round_options(actor: CurrentActor, db: CurrentReadSession, project_id: UUID) -> RoundOptions:
    return await rounds.options(db, actor, project_id)


@router.get('/projects/{project_id}/execution-view', response_model_exclude_unset=True)
async def execution_view(
    actor: CurrentActor,
    db: CurrentReadSession,
    project_id: UUID,
    query: Annotated[RoundQuery, Query()],
) -> ExecutionView:
    return await rounds.view(db, actor, project_id, query)


@router.get(
    '/runs/{run_id}/evidence/{evidence_id}',
    dependencies=[Depends(ExternalIoRoute())],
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
    request: Request,
    actor: ReadActor,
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
    return Response(
        content=file.content,
        media_type=file.content_type,
        headers={
            'Content-Disposition': f'attachment; filename="{file.name}"',
            'X-Content-Type-Options': 'nosniff',
            'Cache-Control': 'private, no-store',
        },
    )


@router.get('/me/requests/{key}', response_model_exclude_unset=True)
async def request_result(actor: CurrentActor, db: CurrentReadSession, key: str) -> RequestResult:
    return await rounds.request_result(db, actor, key)


@router.post(
    '/projects/{project_id}/rounds',
    dependencies=[RequireOrigin],
    status_code=201,
    response_model_exclude_unset=True,
)
async def create_round(
    request: Request,
    project_id: UUID,
    command: RoundWrite,
    factory: CurrentSessionFactory,
    request_id: RequestId,
) -> RoundCreated:
    body, key = command.body
    return await rounds.create(
        factory,
        command.actor.identity,
        project_id,
        body,
        key,
        request_id,
        operation=_operation(request, project_id=project_id),
        now=datetime.now(UTC),
    )


@router.post('/rounds/{round_id}/cases', dependencies=[RequireOrigin])
async def add_cases(
    request: Request, round_id: UUID, command: AddCasesWrite, factory: CurrentSessionFactory, request_id: RequestId
) -> CasesAdded:
    body, key = command.body
    result = await rounds.modify(
        factory,
        command.actor.identity,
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
    request: Request,
    round_id: UUID,
    command: ReplaceAssigneesWrite,
    factory: CurrentSessionFactory,
    request_id: RequestId,
) -> RoundAssignees:
    body, key = command.body
    result = await rounds.modify(
        factory,
        command.actor.identity,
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
    request: Request,
    round_id: UUID,
    role: Literal['tc', 'review'],
    command: ChooseProfileWrite,
    factory: CurrentSessionFactory,
) -> ChosenProfile:
    body, key = command.body
    return await rounds.choose_profile(
        factory,
        command.actor.identity,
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
    request: Request,
    response: Response,
    round_id: UUID,
    command: RequestRunsWrite,
    factory: CurrentSessionFactory,
) -> BatchResult:
    body, key = command.body
    result = await run_requests.submit(
        factory,
        command.actor.identity,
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
    request: Request,
    run_id: UUID,
    command: CancelRunWrite,
    factory: CurrentSessionFactory,
) -> WaitingCancelled:
    body, key = command.body
    return await run_actions.cancel(
        factory,
        command.actor.identity,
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
    request: Request,
    run_id: UUID,
    command: StopRunWrite,
    factory: CurrentSessionFactory,
) -> StopView:
    body, key = command.body
    return await run_actions.stop(
        factory,
        command.actor.identity,
        run_id,
        body,
        key,
        operation=_operation(request, run_id=run_id),
        notify=request.app.state.control_connections.notify_cancel,
    )


@router.post('/runs/{run_id}/cleanup', dependencies=[RequireOrigin])
async def clean_up_run(
    request: Request,
    run_id: UUID,
    command: CleanUpRunWrite,
    factory: CurrentSessionFactory,
) -> Cleanup:
    body, key = command.body
    return await run_actions.clean_up(
        factory,
        command.actor.identity,
        run_id,
        body,
        key,
        operation=_operation(request, run_id=run_id),
        wake=request.app.state.control_connections.wake,
    )
