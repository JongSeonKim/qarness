from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from backend.app.console.api.authorized_writes import RoundWrite
from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.rounds import ExecutionView, RoundCreated, RoundOptions, RoundQuery
from backend.app.console.service import rounds
from backend.app.user.security.session import (
    CurrentActor,
    RequireOrigin,
    require_human_credential,
)
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

if TYPE_CHECKING:
    from backend.common.response.openapi import OpenAPIResponses

_WRITE_HEADER = 'X-QA-Can-Create-Round'
_READ_RESPONSES: OpenAPIResponses = {200: {'headers': {_WRITE_HEADER: {'schema': {'type': 'boolean'}}}}}
router = APIRouter(dependencies=[Depends(require_human_credential)], responses=CATALOG_ERRORS)


@router.get('/projects/{project_id}/round-options', responses=_READ_RESPONSES)
async def round_options(
    response: Response, actor: CurrentActor, db: CurrentReadSession, project_id: UUID
) -> RoundOptions:
    result, writable = await rounds.options(db, actor, project_id)
    response.headers[_WRITE_HEADER] = str(writable).lower()
    return result


@router.get('/projects/{project_id}/execution-view', responses=_READ_RESPONSES, response_model_exclude_unset=True)
async def execution_view(
    response: Response,
    actor: CurrentActor,
    db: CurrentReadSession,
    project_id: UUID,
    query: Annotated[RoundQuery, Query()],
) -> ExecutionView:
    result, writable = await rounds.view(db, actor, project_id, query)
    response.headers[_WRITE_HEADER] = str(writable).lower()
    return result


@router.get('/me/requests/{key}')
async def request_result(actor: CurrentActor, db: CurrentReadSession, key: str) -> RoundCreated:
    return await rounds.request_result(db, actor, key)


@router.post('/projects/{project_id}/rounds', dependencies=[RequireOrigin], status_code=201)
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
