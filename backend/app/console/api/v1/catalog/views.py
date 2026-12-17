from uuid import UUID

from fastapi import APIRouter

from backend.app.console.api.responses import account_errors
from backend.app.console.schema.catalog import (
    CaseChange,
    CaseInput,
    CaseOutput,
    CatalogItem,
    ChangeRole,
    CreateProject,
    ProjectAssignments,
    ProjectDetail,
    ProjectName,
    ProjectView,
    TargetList,
    TargetListChange,
    ToolChange,
    ToolInput,
    ToolOutput,
    UserAccess,
)
from backend.app.console.service import project_catalog
from backend.app.user.security import (
    CurrentCredentials,
    ProjectManager,
    QAReader,
    RequestId,
    RequireOrigin,
    UserManager,
)
from backend.core.sut_secrets import CurrentSutResolver
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()
_read_errors = account_errors(401, 403, 404, 409, 422, 503)


@router.get('/projects', responses=_read_errors)
async def list_console_projects(actor: QAReader, db: CurrentReadSession) -> list[ProjectView]:
    return await project_catalog.list_projects(db, actor)


@router.get('/admin/projects', responses=_read_errors)
async def list_console_managed_projects(actor: ProjectManager, db: CurrentReadSession) -> list[ProjectView]:
    return await project_catalog.list_managed_projects(db)


@router.get('/projects/{project_id}', responses=_read_errors)
async def read_console_project(
    credentials: CurrentCredentials, db: CurrentReadSession, project_id: UUID
) -> ProjectDetail:
    return await project_catalog.read_project(db, credentials, project_id)


@router.post('/projects', status_code=201, dependencies=[RequireOrigin], responses=_read_errors)
async def create_console_project(
    credentials: CurrentCredentials, sessions: CurrentSessionFactory, body: CreateProject, event_id: RequestId
) -> ProjectView:
    return await project_catalog.create_project(credentials, sessions, body, event_id)


@router.post('/projects/{project_id}', dependencies=[RequireOrigin], responses=_read_errors)
async def rename_console_project(
    credentials: CurrentCredentials,
    sessions: CurrentSessionFactory,
    project_id: UUID,
    body: ProjectName,
    event_id: RequestId,
) -> ProjectDetail:
    return await project_catalog.rename_project(credentials, sessions, project_id, body, event_id)


@router.post('/projects/{project_id}/sut-targets', dependencies=[RequireOrigin], responses=_read_errors)
async def replace_console_sut_targets(
    credentials: CurrentCredentials,
    sessions: CurrentSessionFactory,
    project_id: UUID,
    body: TargetListChange,
    resolve_secret: CurrentSutResolver,
    event_id: RequestId,
) -> TargetList:
    return await project_catalog.replace_sut_targets(credentials, sessions, project_id, body, resolve_secret, event_id)


@router.get('/permissions', responses=_read_errors)
async def read_console_user_access(actor: UserManager, db: CurrentReadSession) -> list[UserAccess]:
    return await project_catalog.read_user_access(db)


@router.put('/users/{account_id}/projects', status_code=204, dependencies=[RequireOrigin], responses=_read_errors)
async def write_console_user_access(
    credentials: CurrentCredentials,
    sessions: CurrentSessionFactory,
    account_id: UUID,
    body: ProjectAssignments,
    event_id: RequestId,
) -> None:
    await project_catalog.write_user_access(credentials, sessions, account_id, body, event_id)


@router.put('/users/{account_id}/role', status_code=204, dependencies=[RequireOrigin], responses=_read_errors)
async def write_console_user_role(
    credentials: CurrentCredentials,
    sessions: CurrentSessionFactory,
    account_id: UUID,
    body: ChangeRole,
    event_id: RequestId,
) -> None:
    await project_catalog.write_user_role(credentials, sessions, account_id, body, event_id)


@router.get('/projects/{project_id}/test-cases', responses=_read_errors)
async def list_console_test_cases(
    credentials: CurrentCredentials, db: CurrentReadSession, project_id: UUID
) -> list[CatalogItem]:
    return await project_catalog.list_test_cases(db, credentials, project_id)


@router.get('/projects/{project_id}/test-cases/{item_id}', responses=_read_errors)
async def read_console_test_case(
    credentials: CurrentCredentials, db: CurrentReadSession, project_id: UUID, item_id: UUID
) -> CaseOutput:
    return await project_catalog.read_test_case(db, credentials, project_id, item_id)


@router.post('/projects/{project_id}/test-cases', status_code=201, dependencies=[RequireOrigin], responses=_read_errors)
async def create_console_test_case(
    credentials: CurrentCredentials, sessions: CurrentSessionFactory, project_id: UUID, body: CaseInput
) -> CaseOutput:
    return await project_catalog.create_test_case(credentials, sessions, project_id, body)


@router.put('/projects/{project_id}/test-cases/{item_id}', dependencies=[RequireOrigin], responses=_read_errors)
async def edit_console_test_case(
    credentials: CurrentCredentials, sessions: CurrentSessionFactory, project_id: UUID, item_id: UUID, body: CaseChange
) -> CaseOutput:
    return await project_catalog.edit_test_case(credentials, sessions, project_id, item_id, body)


@router.get('/projects/{project_id}/tools', responses=_read_errors)
async def list_console_tools(
    credentials: CurrentCredentials, db: CurrentReadSession, project_id: UUID
) -> list[ToolOutput]:
    return await project_catalog.list_tools(db, credentials, project_id)


@router.get('/projects/{project_id}/tools/{item_id}', responses=_read_errors)
async def read_console_tool(
    credentials: CurrentCredentials, db: CurrentReadSession, project_id: UUID, item_id: UUID
) -> ToolOutput:
    return await project_catalog.read_tool(db, credentials, project_id, item_id)


@router.post('/projects/{project_id}/tools', status_code=201, dependencies=[RequireOrigin], responses=_read_errors)
async def create_console_tool(
    credentials: CurrentCredentials, sessions: CurrentSessionFactory, project_id: UUID, body: ToolInput
) -> ToolOutput:
    return await project_catalog.create_tool(credentials, sessions, project_id, body)


@router.put('/projects/{project_id}/tools/{item_id}', dependencies=[RequireOrigin], responses=_read_errors)
async def edit_console_tool(
    credentials: CurrentCredentials, sessions: CurrentSessionFactory, project_id: UUID, item_id: UUID, body: ToolChange
) -> ToolOutput:
    return await project_catalog.edit_tool(credentials, sessions, project_id, item_id, body)
