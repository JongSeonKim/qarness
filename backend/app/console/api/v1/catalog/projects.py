from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import (
    CreateProject,
    ManagedProject,
    ProjectDetail,
    ProjectName,
    ProjectView,
    TargetList,
    TargetListChange,
)
from backend.app.console.service import projects
from backend.app.user.security.session import Principal, RequireOrigin, requires, requires_read
from backend.common.http import RequestId
from backend.core.sut_secrets import CurrentSutResolver
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/projects', responses=CATALOG_ERRORS)
async def list_console_projects(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))], db: CurrentReadSession
) -> list[ProjectView]:
    return await projects.list_projects(db, actor)


@router.get('/admin/projects', responses=CATALOG_ERRORS)
async def list_console_managed_projects(
    actor: Annotated[Principal, Depends(requires_read('console.project.manage', admin=True))], db: CurrentReadSession
) -> list[ManagedProject]:
    return await projects.list_managed_projects(db)


@router.get('/projects/{project_id}', responses=CATALOG_ERRORS)
async def read_console_project(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))], db: CurrentReadSession, project_id: UUID
) -> ProjectDetail:
    return await projects.read_project(db, actor, project_id)


@router.post('/projects', status_code=201, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def create_console_project(
    actor: Annotated[Principal, Depends(requires('console.project.manage', admin=True))],
    body: CreateProject,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> ProjectView:
    return await projects.create_project(actor.identity, sessions, body, event_id)


@router.post('/projects/{project_id}', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def rename_console_project(
    actor: Annotated[Principal, Depends(requires('console.project.manage', admin=True))],
    project_id: UUID,
    body: ProjectName,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> ProjectDetail:
    return await projects.rename_project(actor.identity, sessions, project_id, body, event_id)


@router.post('/projects/{project_id}/sut-targets', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def replace_console_sut_targets(
    actor: Annotated[Principal, Depends(requires('console.project.manage', admin=True))],
    project_id: UUID,
    body: TargetListChange,
    sessions: CurrentSessionFactory,
    resolve_secret: CurrentSutResolver,
    event_id: RequestId,
) -> TargetList:
    return await projects.replace_sut_targets(actor.identity, sessions, project_id, body, resolve_secret, event_id)
