from uuid import UUID

from fastapi import APIRouter

from backend.app.console.api.authorized_writes import CreateProjectWrite, RenameProjectWrite, ReplaceSutTargetsWrite
from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import (
    ManagedProject,
    ProjectDetail,
    ProjectView,
    TargetList,
)
from backend.app.console.service import projects
from backend.app.user.security.session import (
    ProjectManager,
    ProjectReader,
    QAReader,
    RequireOrigin,
)
from backend.common.http import RequestId
from backend.core.sut_secrets import CurrentSutResolver
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/projects', responses=CATALOG_ERRORS)
async def list_console_projects(actor: QAReader, db: CurrentReadSession) -> list[ProjectView]:
    return await projects.list_projects(db, actor)


@router.get('/admin/projects', responses=CATALOG_ERRORS)
async def list_console_managed_projects(actor: ProjectManager, db: CurrentReadSession) -> list[ManagedProject]:
    return await projects.list_managed_projects(db)


@router.get('/projects/{project_id}', responses=CATALOG_ERRORS)
async def read_console_project(actor: ProjectReader, db: CurrentReadSession, project_id: UUID) -> ProjectDetail:
    return await projects.read_project(db, actor, project_id)


@router.post('/projects', status_code=201, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def create_console_project(
    command: CreateProjectWrite, sessions: CurrentSessionFactory, event_id: RequestId
) -> ProjectView:
    return await projects.create_project(command.actor.identity, sessions, command.body, event_id)


@router.post('/projects/{project_id}', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def rename_console_project(
    command: RenameProjectWrite,
    sessions: CurrentSessionFactory,
    project_id: UUID,
    event_id: RequestId,
) -> ProjectDetail:
    return await projects.rename_project(command.actor.identity, sessions, project_id, command.body, event_id)


@router.post('/projects/{project_id}/sut-targets', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def replace_console_sut_targets(
    command: ReplaceSutTargetsWrite,
    sessions: CurrentSessionFactory,
    project_id: UUID,
    resolve_secret: CurrentSutResolver,
    event_id: RequestId,
) -> TargetList:
    return await projects.replace_sut_targets(
        command.actor.identity, sessions, project_id, command.body, resolve_secret, event_id
    )
