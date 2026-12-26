from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from backend.app.console.api.responses import CATALOG_ERRORS, catalog_edit_errors
from backend.app.console.schema.catalog import ToolChange, ToolDetail, ToolInput, ToolListItem
from backend.app.console.service import tools
from backend.app.user.security.session import Principal, RequireOrigin, requires, requires_read
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/projects/{project_id}/tools', responses=CATALOG_ERRORS)
async def list_console_tools(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))], db: CurrentReadSession, project_id: UUID
) -> list[ToolListItem]:
    return await tools.list_tools(db, actor, project_id)


@router.get('/projects/{project_id}/tools/{item_id}', responses=CATALOG_ERRORS)
async def read_console_tool(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))],
    db: CurrentReadSession,
    project_id: UUID,
    item_id: UUID,
    rev: Annotated[int | None, Query(ge=1)] = None,
) -> ToolDetail:
    return await tools.read_tool(db, actor, project_id, item_id, rev)


@router.post('/projects/{project_id}/tools', status_code=201, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def create_console_tool(
    actor: Annotated[Principal, Depends(requires('console.qa.write'))],
    project_id: UUID,
    body: ToolInput,
    sessions: CurrentSessionFactory,
) -> ToolDetail:
    return await tools.create_tool(actor.identity, sessions, project_id, body)


@router.put(
    '/projects/{project_id}/tools/{item_id}',
    dependencies=[RequireOrigin],
    responses=catalog_edit_errors('TOOL_NAME_TAKEN'),
)
async def edit_console_tool(
    actor: Annotated[Principal, Depends(requires('console.qa.write'))],
    project_id: UUID,
    item_id: UUID,
    body: ToolChange,
    sessions: CurrentSessionFactory,
) -> ToolDetail:
    return await tools.edit_tool(actor.identity, sessions, project_id, item_id, body)
