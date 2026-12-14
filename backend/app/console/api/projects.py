"""프로젝트와 SUT 목록의 콘솔 API."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from backend.app.catalog.service import projects
from backend.app.console.api.validation import ConsoleRoute, errors
from backend.app.console.schema.projects import (
    ProjectCreate,
    ProjectList,
    ProjectRename,
    ProjectView,
    SutTargetList,
    SutTargetReplace,
    SutTargetView,
)
from backend.app.user.domain.rbac import PermissionCode
from backend.app.user.security.session import CurrentUser
from backend.app.user.service.project_access import visible_projects
from backend.common.authorization import require_permission
from backend.database.db import Database

router = APIRouter(prefix='/api/v1/console/projects', tags=['콘솔 프로젝트'], route_class=ConsoleRoute)


@router.get('', responses=errors(401, 403, 409))
async def list_projects(request: Request, actor: CurrentUser) -> ProjectList:
    require_permission(actor, PermissionCode.qa_read)
    db: Database = request.app.state.db
    async with db.sessions() as session:
        rows = await projects.list_projects(session, visible_projects(actor, projects.project_id_column()))
        items = [ProjectView.model_validate(row) for row in rows]
    can_create = PermissionCode.project_manage in actor.permissions
    return ProjectList(
        items=items, show_create_project=not items and can_create, show_request_invite=not items and not can_create
    )


@router.post('', status_code=201, responses=errors(401, 403, 409, 422))
async def create_project(request: Request, actor: CurrentUser, data: ProjectCreate) -> ProjectView:
    require_permission(actor, PermissionCode.project_manage)
    db: Database = request.app.state.db
    async with db.sessions.begin() as session:
        project = await projects.create_project(session, data.project_key, data.name)
        return ProjectView.model_validate(project)


@router.get('/{project_id}', responses=errors(401, 403, 404, 409, 422))
async def get_project(request: Request, actor: CurrentUser, project_id: UUID) -> ProjectView:
    require_permission(actor, PermissionCode.qa_read)
    db: Database = request.app.state.db
    async with db.sessions() as session:
        project = await projects.get_project(session, project_id, visible_projects(actor, projects.project_id_column()))
        return ProjectView.model_validate(project)


@router.patch('/{project_id}', responses=errors(401, 403, 404, 409, 422))
async def rename_project(request: Request, actor: CurrentUser, project_id: UUID, data: ProjectRename) -> ProjectView:
    require_permission(actor, PermissionCode.project_manage)
    db: Database = request.app.state.db
    async with db.sessions.begin() as session:
        project = await projects.rename_project(
            session, project_id, data.name, visible_projects(actor, projects.project_id_column())
        )
        return ProjectView.model_validate(project)


@router.delete('/{project_id}', status_code=204, response_class=Response, responses=errors(401, 403, 404, 409, 422))
async def retire_project(request: Request, actor: CurrentUser, project_id: UUID) -> Response:
    require_permission(actor, PermissionCode.project_manage)
    db: Database = request.app.state.db
    async with db.sessions.begin() as session:
        await projects.retire_project(session, project_id, visible_projects(actor, projects.project_id_column()))
    return Response(status_code=204)


@router.get('/{project_id}/sut-targets', responses=errors(401, 403, 404, 409, 422))
async def list_sut_targets(request: Request, actor: CurrentUser, project_id: UUID) -> SutTargetList:
    require_permission(actor, PermissionCode.qa_read)
    db: Database = request.app.state.db
    async with db.sessions() as session:
        version, targets = await projects.read_sut_targets(
            session, project_id, visible_projects(actor, projects.project_id_column())
        )
    return SutTargetList(version=version, targets=[SutTargetView.model_validate(target) for target in targets])


@router.put('/{project_id}/sut-targets', responses=errors(401, 403, 404, 409, 422))
async def replace_sut_targets(
    request: Request, actor: CurrentUser, project_id: UUID, data: SutTargetReplace
) -> SutTargetList:
    require_permission(actor, PermissionCode.project_manage)
    db: Database = request.app.state.db
    async with db.sessions.begin() as session:
        version, targets = await projects.replace_sut_targets(
            session,
            project_id,
            visible_projects(actor, projects.project_id_column()),
            data.expected_version,
            [projects.SutTargetData(target.name, target.url, target.test_account_ref) for target in data.targets],
        )
    return SutTargetList(version=version, targets=[SutTargetView.model_validate(target) for target in targets])
