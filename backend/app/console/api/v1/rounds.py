from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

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
