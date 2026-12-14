"""사람 계정의 프로젝트 할당을 관리한다."""

from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import and_

from backend.app.catalog.service import projects
from backend.app.console.api.validation import ConsoleRoute, errors
from backend.app.console.schema.invites import AccountProjectList
from backend.app.user.domain.rbac import PermissionCode
from backend.app.user.security.session import CurrentUser
from backend.app.user.service import project_access
from backend.common.authorization import require_permission
from backend.database.db import Database

router = APIRouter(
    prefix='/api/v1/console/accounts/{account_id}/projects', tags=['콘솔 할당'], route_class=ConsoleRoute
)


@router.get('', responses=errors(401, 403, 404, 409, 422))
async def list_account_projects(request: Request, actor: CurrentUser, account_id: UUID) -> AccountProjectList:
    require_permission(actor, PermissionCode.user_manage)
    db: Database = request.app.state.db
    project_id = projects.project_id_column()
    scope = and_(
        project_access.visible_projects(actor, project_id), project_id.in_(project_access.assigned_projects(account_id))
    )
    async with db.sessions() as session:
        await project_access.require_human_account(session, account_id)
        rows = await projects.list_projects(session, scope)
        return AccountProjectList(project_ids=[row.id for row in rows])


@router.put('/{project_id}', status_code=204, response_class=Response, responses=errors(401, 403, 404, 409, 422))
async def assign_project(request: Request, actor: CurrentUser, account_id: UUID, project_id: UUID) -> Response:
    require_permission(actor, PermissionCode.user_manage)
    db: Database = request.app.state.db
    async with db.sessions.begin() as session:
        await project_access.require_human_account(session, account_id)
        await projects.get_project(
            session, project_id, project_access.visible_projects(actor, projects.project_id_column()), lock='read'
        )
        await project_access.grant_projects(session, account_id, {project_id})
    return Response(status_code=204)


@router.delete('/{project_id}', status_code=204, response_class=Response, responses=errors(401, 403, 404, 409, 422))
async def unassign_project(request: Request, actor: CurrentUser, account_id: UUID, project_id: UUID) -> Response:
    require_permission(actor, PermissionCode.user_manage)
    db: Database = request.app.state.db
    async with db.sessions.begin() as session:
        await project_access.require_human_account(session, account_id)
        await projects.get_project(
            session, project_id, project_access.visible_projects(actor, projects.project_id_column()), lock='read'
        )
        await project_access.revoke_project(session, account_id, project_id)
    return Response(status_code=204)
