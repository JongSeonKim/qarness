from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from backend.app.console.api.authorized_writes import CreateToolWrite, EditToolWrite
from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import ToolListItem, ToolOutput
from backend.app.console.service import tools
from backend.app.user.security.session import ProjectItemReader, ProjectReader, RequireOrigin
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/projects/{project_id}/tools', responses=CATALOG_ERRORS)
async def list_console_tools(actor: ProjectReader, db: CurrentReadSession, project_id: UUID) -> list[ToolListItem]:
    return await tools.list_tools(db, actor, project_id)


@router.get('/projects/{project_id}/tools/{item_id}', responses=CATALOG_ERRORS)
async def read_console_tool(
    actor: ProjectItemReader,
    db: CurrentReadSession,
    project_id: UUID,
    item_id: UUID,
    rev: Annotated[int | None, Query(ge=1)] = None,
) -> ToolOutput:
    return await tools.read_tool(db, actor, project_id, item_id, rev)


@router.post('/projects/{project_id}/tools', status_code=201, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def create_console_tool(
    command: CreateToolWrite, sessions: CurrentSessionFactory, project_id: UUID
) -> ToolOutput:
    return await tools.create_tool(command.actor.identity, sessions, project_id, command.body)


@router.put('/projects/{project_id}/tools/{item_id}', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def edit_console_tool(
    command: EditToolWrite, sessions: CurrentSessionFactory, project_id: UUID, item_id: UUID
) -> ToolOutput:
    return await tools.edit_tool(command.actor.identity, sessions, project_id, item_id, command.body)
