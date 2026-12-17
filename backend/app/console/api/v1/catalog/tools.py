from typing import Annotated
from uuid import UUID

from fastapi import APIRouter

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import ToolChange, ToolInput, ToolOutput
from backend.app.console.service import project_catalog
from backend.app.user.security import AuthorizedWrite, CatalogWriter, ProjectItemReader, ProjectReader, RequireOrigin
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()
NewTool = Annotated[AuthorizedWrite[ToolInput], CatalogWriter(ToolInput, 'project_id')]
ToolEdit = Annotated[AuthorizedWrite[ToolChange], CatalogWriter(ToolChange, 'project_id', 'item_id')]


@router.get('/projects/{project_id}/tools', responses=CATALOG_ERRORS)
async def list_console_tools(actor: ProjectReader, db: CurrentReadSession, project_id: UUID) -> list[ToolOutput]:
    return await project_catalog.list_tools(db, actor, project_id)


@router.get('/projects/{project_id}/tools/{item_id}', responses=CATALOG_ERRORS)
async def read_console_tool(
    actor: ProjectItemReader, db: CurrentReadSession, project_id: UUID, item_id: UUID
) -> ToolOutput:
    return await project_catalog.read_tool(db, actor, project_id, item_id)


@router.post('/projects/{project_id}/tools', status_code=201, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def create_console_tool(command: NewTool, sessions: CurrentSessionFactory, project_id: UUID) -> ToolOutput:
    return await project_catalog.create_tool(command.actor.identity, sessions, project_id, command.body)


@router.put('/projects/{project_id}/tools/{item_id}', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def edit_console_tool(
    command: ToolEdit, sessions: CurrentSessionFactory, project_id: UUID, item_id: UUID
) -> ToolOutput:
    return await project_catalog.edit_tool(command.actor.identity, sessions, project_id, item_id, command.body)
