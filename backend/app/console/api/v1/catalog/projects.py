from typing import Annotated
from uuid import UUID

from fastapi import APIRouter

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import (
    CreateProject,
    ProjectDetail,
    ProjectName,
    ProjectView,
    TargetList,
    TargetListChange,
)
from backend.app.console.service import project_catalog
from backend.app.user.security import (
    AuthorizedWrite,
    ProjectManager,
    ProjectManagerWriter,
    ProjectReader,
    QAReader,
    RequireOrigin,
)
from backend.common.http import RequestId
from backend.core.sut_secrets import CurrentSutResolver
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()
NewProject = Annotated[AuthorizedWrite[CreateProject], ProjectManagerWriter(CreateProject)]
ProjectRename = Annotated[AuthorizedWrite[ProjectName], ProjectManagerWriter(ProjectName, 'project_id')]
SutTargetsWrite = Annotated[AuthorizedWrite[TargetListChange], ProjectManagerWriter(TargetListChange, 'project_id')]


@router.get('/projects', responses=CATALOG_ERRORS)
async def list_console_projects(actor: QAReader, db: CurrentReadSession) -> list[ProjectView]:
    return await project_catalog.list_projects(db, actor)


@router.get('/admin/projects', responses=CATALOG_ERRORS)
async def list_console_managed_projects(actor: ProjectManager, db: CurrentReadSession) -> list[ProjectView]:
    return await project_catalog.list_managed_projects(db)


@router.get('/projects/{project_id}', responses=CATALOG_ERRORS)
async def read_console_project(actor: ProjectReader, db: CurrentReadSession, project_id: UUID) -> ProjectDetail:
    return await project_catalog.read_project(db, actor, project_id)


@router.post('/projects', status_code=201, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def create_console_project(
    command: NewProject, sessions: CurrentSessionFactory, event_id: RequestId
) -> ProjectView:
    return await project_catalog.create_project(command.actor.identity, sessions, command.body, event_id)


@router.post('/projects/{project_id}', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def rename_console_project(
    command: ProjectRename,
    sessions: CurrentSessionFactory,
    project_id: UUID,
    event_id: RequestId,
) -> ProjectDetail:
    return await project_catalog.rename_project(command.actor.identity, sessions, project_id, command.body, event_id)


@router.post('/projects/{project_id}/sut-targets', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def replace_console_sut_targets(
    command: SutTargetsWrite,
    sessions: CurrentSessionFactory,
    project_id: UUID,
    resolve_secret: CurrentSutResolver,
    event_id: RequestId,
) -> TargetList:
    return await project_catalog.replace_sut_targets(
        command.actor.identity, sessions, project_id, command.body, resolve_secret, event_id
    )
