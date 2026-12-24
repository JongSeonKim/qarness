from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from backend.app.console.api.authorized_writes import AddCasesWrite, ReplaceAssigneesWrite, RoundWrite
from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.rounds import (
    CasesAdded,
    ExecutionView,
    RequestResult,
    RoundAssignees,
    RoundCreated,
    RoundOptions,
    RoundQuery,
)
from backend.app.console.service import rounds
from backend.app.user.security.session import (
    CurrentActor,
    RequireOrigin,
    require_human_credential,
)
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter(dependencies=[Depends(require_human_credential)], responses=CATALOG_ERRORS)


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
        operation=f'POST {request.url.path}',
        now=datetime.now(UTC),
    )


@router.post('/rounds/{round_id}/cases', dependencies=[RequireOrigin])
async def add_cases(
    request: Request, round_id: UUID, command: AddCasesWrite, factory: CurrentSessionFactory, request_id: RequestId
) -> CasesAdded:
    body, key = command.body
    result = await rounds.modify(
        factory, command.actor.identity, round_id, body, key, request_id, operation=f'POST {request.url.path}'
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
        factory, command.actor.identity, round_id, body, key, request_id, operation=f'PUT {request.url.path}'
    )
    assert isinstance(result, RoundAssignees)
    return result
