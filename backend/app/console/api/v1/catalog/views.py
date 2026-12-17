from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from backend.app.catalog.service import assets, projects
from backend.app.console.api.v1.accounts.contract import AccountRoute, account_errors
from backend.app.console.api.v1.accounts.security import (
    principal_for,
    request_id,
    require_account_header,
    require_origin,
)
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
    TargetView,
    ToolChange,
    ToolInput,
    ToolOutput,
    UserAccess,
)
from backend.app.console.service import catalog
from backend.app.system.service import audit, installation
from backend.app.user.service import accounts, sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import CurrentReadSession, CurrentSessionFactory, request_transaction

if TYPE_CHECKING:
    from backend.database import AsyncSession

router = APIRouter(route_class=AccountRoute)
_read_errors = account_errors(401, 403, 404, 409, 422, 503)


async def _writer(request: Request, db: AsyncSession, permission: str, *, admin: bool = False) -> sessions.Principal:
    actor = await principal_for(request, db, lock=True)
    require_account_header(request, actor.account.id)
    await catalog.require_permission(db, actor, permission, admin=admin)
    return actor


async def _reader(request: Request, db: AsyncSession, project_id: UUID) -> None:
    actor = await principal_for(request, db)
    await catalog.require_permission(db, actor, 'console.qa.read')
    await catalog.project_for(db, actor, project_id)


@router.get('/projects', responses=_read_errors)
async def list_console_projects(request: Request, db: CurrentReadSession) -> list[ProjectView]:
    actor = await principal_for(request, db)
    await catalog.require_permission(db, actor, 'console.qa.read')
    return [
        ProjectView.model_validate(project, from_attributes=True)
        for project in await projects.list_projects(db, await catalog.project_scope(db, actor))
    ]


@router.get('/admin/projects', responses=_read_errors)
async def list_console_managed_projects(request: Request, db: CurrentReadSession) -> list[ProjectView]:
    actor = await principal_for(request, db)
    await catalog.require_permission(db, actor, 'console.project.manage', admin=True)
    return [
        ProjectView.model_validate(project, from_attributes=True) for project in await projects.list_projects(db, None)
    ]


@router.get('/projects/{project_id}', responses=_read_errors)
async def read_console_project(request: Request, project_id: UUID, db: CurrentReadSession) -> ProjectDetail:
    actor = await principal_for(request, db)
    await catalog.require_permission(db, actor, 'console.qa.read')
    return await catalog.project_view(db, actor, project_id)


@router.post('/projects', status_code=201, dependencies=[Depends(require_origin)], responses=_read_errors)
async def create_console_project(request: Request, body: CreateProject, sessions: CurrentSessionFactory) -> ProjectView:
    async with request_transaction(sessions) as db:
        actor = await _writer(request, db, 'console.project.manage', admin=True)
        try:
            project = await projects.create_project(db, key=body.key, name=body.name)
        except projects.ProjectKeyTakenError:
            raise ContractFailureError('PROJECT_KEY_TAKEN') from None
        audit.record_project_event(
            db,
            event=audit.AuditEvent.PROJECT_CREATED,
            project_id=project.id,
            actor_id=actor.account.id,
            request_id=request_id(),
        )
        return ProjectView(id=project.id, name=project.name, key=project.project_key, tc_count=0)


@router.post('/projects/{project_id}', dependencies=[Depends(require_origin)], responses=_read_errors)
async def rename_console_project(
    request: Request, project_id: UUID, body: ProjectName, sessions: CurrentSessionFactory
) -> ProjectDetail:
    async with request_transaction(sessions) as db:
        actor = await _writer(request, db, 'console.project.manage', admin=True)
        project = await catalog.project_for(db, actor, project_id, lock=True)
        if projects.rename_project(project, name=body.name):
            audit.record_project_event(
                db,
                event=audit.AuditEvent.PROJECT_UPDATED,
                project_id=project.id,
                actor_id=actor.account.id,
                request_id=request_id(),
            )
        # The request session disables autoflush. Read the locked entity for its new name.
        return await catalog.project_view(db, actor, project_id)


@router.post('/projects/{project_id}/sut-targets', dependencies=[Depends(require_origin)], responses=_read_errors)
async def replace_console_sut_targets(
    request: Request, project_id: UUID, body: TargetListChange, sessions: CurrentSessionFactory
) -> TargetList:
    async with request_transaction(sessions) as db:
        actor = await _writer(request, db, 'console.project.manage', admin=True)
        project = await catalog.project_for(db, actor, project_id, lock=True)
        previous = project.sut_targets_version
        try:
            version = await projects.save_targets(
                db,
                project,
                expected_version=body.expected_version,
                targets=[
                    projects.Target(item.name, item.url, item.kind, item.test_account_ref) for item in body.targets
                ],
            )
        except projects.StaleRevisionError:
            raise ContractFailureError('STALE_REVISION') from None
        if version != previous:
            audit.record_project_event(
                db,
                event=audit.AuditEvent.PROJECT_UPDATED,
                project_id=project.id,
                actor_id=actor.account.id,
                request_id=request_id(),
            )
        return TargetList(
            version=version,
            targets=sorted(
                [TargetView.model_validate(item.model_dump(by_alias=True)) for item in body.targets],
                key=lambda item: item.name,
            ),
        )


@router.get('/permissions', responses=_read_errors)
async def read_console_user_access(request: Request, db: CurrentReadSession) -> list[UserAccess]:
    actor = await principal_for(request, db)
    await catalog.require_permission(db, actor, 'console.user.manage', admin=True)
    return await catalog.users_access(db)


@router.put(
    '/users/{account_id}/projects', status_code=204, dependencies=[Depends(require_origin)], responses=_read_errors
)
async def write_console_user_access(
    request: Request, account_id: UUID, body: ProjectAssignments, session_factory: CurrentSessionFactory
) -> None:
    async with request_transaction(session_factory) as db:
        actor = await principal_for(request, db)
        require_account_header(request, actor.account.id)
        await accounts.lock_accounts(db, [actor.account.id, account_id])
        actor = await principal_for(request, db)
        await catalog.require_permission(db, actor, 'console.user.manage', admin=True)
        await catalog.update_assignments(
            db,
            actor_id=actor.account.id,
            target_id=account_id,
            project_ids=body.project_ids,
            request_id=request_id(),
        )


@router.put('/users/{account_id}/role', status_code=204, dependencies=[Depends(require_origin)], responses=_read_errors)
async def write_console_user_role(
    request: Request, account_id: UUID, body: ChangeRole, session_factory: CurrentSessionFactory
) -> None:
    async with request_transaction(session_factory) as db:
        actor = await principal_for(request, db)
        require_account_header(request, actor.account.id)
        if await installation.read_installation(db, lock=True) is None:
            raise ContractFailureError('UNAVAILABLE')
        locked = await accounts.lock_accounts(db, [actor.account.id, account_id])
        actor = await principal_for(request, db)
        await catalog.require_permission(db, actor, 'console.user.manage', admin=True)
        target = locked.get(account_id)
        if target is None or not await accounts.is_web_account(db, account_id):
            raise ContractFailureError('NOT_FOUND')
        try:
            changed = await accounts.change_human_role(db, target, body.role)
        except accounts.LastAdminRequiredError:
            raise ContractFailureError('LAST_ADMIN_REQUIRED') from None
        if changed:
            audit.record_account_event(
                db,
                event='role_changed',
                source='s13',
                actor_id=actor.account.id,
                subject_id=target.id,
                request_id=request_id(),
            )


@router.get('/projects/{project_id}/test-cases', responses=_read_errors)
async def list_console_test_cases(request: Request, project_id: UUID, db: CurrentReadSession) -> list[CatalogItem]:
    await _reader(request, db, project_id)
    return [
        CatalogItem(id=item_id, key=key, name=name, revision=revision)
        for item_id, key, name, revision in await assets.list_cases(db, project_id)
    ]


@router.get('/projects/{project_id}/test-cases/{item_id}', responses=_read_errors)
async def read_console_test_case(
    request: Request, project_id: UUID, item_id: UUID, db: CurrentReadSession
) -> CaseOutput:
    await _reader(request, db, project_id)
    return catalog.case_output(await assets.read_case(db, project_id, item_id))


@router.post(
    '/projects/{project_id}/test-cases', status_code=201, dependencies=[Depends(require_origin)], responses=_read_errors
)
async def create_console_test_case(
    request: Request, project_id: UUID, body: CaseInput, sessions: CurrentSessionFactory
) -> CaseOutput:
    async with request_transaction(sessions) as db:
        actor = await _writer(request, db, 'console.qa.write')
        project = await catalog.project_for(db, actor, project_id, lock=True)
        try:
            result = await assets.create_case(db, project, catalog.case_content(body), actor_id=actor.account.id)
        except assets.ToolReferenceMissingError:
            raise ContractFailureError('NOT_FOUND') from None
        except ValueError:
            raise ContractFailureError('INVALID_PAYLOAD') from None
        return catalog.case_output(result)


@router.put(
    '/projects/{project_id}/test-cases/{item_id}', dependencies=[Depends(require_origin)], responses=_read_errors
)
async def edit_console_test_case(
    request: Request, project_id: UUID, item_id: UUID, body: CaseChange, sessions: CurrentSessionFactory
) -> CaseOutput:
    async with request_transaction(sessions) as db:
        actor = await _writer(request, db, 'console.qa.write')
        await catalog.project_for(db, actor, project_id, lock=True)
        try:
            result = await assets.update_case(
                db,
                project_id,
                item_id,
                catalog.case_content(body),
                expected_revision=body.expected_revision,
                actor_id=actor.account.id,
            )
        except assets.ToolReferenceMissingError:
            raise ContractFailureError('NOT_FOUND') from None
        except ValueError:
            raise ContractFailureError('INVALID_PAYLOAD') from None
        except assets.StaleRevisionError:
            raise ContractFailureError('STALE_REVISION') from None
        return catalog.case_output(result)


@router.get('/projects/{project_id}/tools', responses=_read_errors)
async def list_console_tools(request: Request, project_id: UUID, db: CurrentReadSession) -> list[ToolOutput]:
    await _reader(request, db, project_id)
    return [catalog.tool_output(tool) for tool in await assets.list_tools(db, project_id)]


@router.get('/projects/{project_id}/tools/{item_id}', responses=_read_errors)
async def read_console_tool(request: Request, project_id: UUID, item_id: UUID, db: CurrentReadSession) -> ToolOutput:
    await _reader(request, db, project_id)
    return catalog.tool_output(await assets.read_tool(db, project_id, item_id))


@router.post(
    '/projects/{project_id}/tools', status_code=201, dependencies=[Depends(require_origin)], responses=_read_errors
)
async def create_console_tool(
    request: Request, project_id: UUID, body: ToolInput, sessions: CurrentSessionFactory
) -> ToolOutput:
    async with request_transaction(sessions) as db:
        actor = await _writer(request, db, 'console.qa.write')
        await catalog.project_for(db, actor, project_id, lock=True)
        try:
            result = await assets.create_tool(db, project_id, catalog.tool_content(body), actor_id=actor.account.id)
        except assets.ToolNameTakenError:
            raise ContractFailureError('TOOL_NAME_TAKEN') from None
        return catalog.tool_output(result)


@router.put('/projects/{project_id}/tools/{item_id}', dependencies=[Depends(require_origin)], responses=_read_errors)
async def edit_console_tool(
    request: Request, project_id: UUID, item_id: UUID, body: ToolChange, sessions: CurrentSessionFactory
) -> ToolOutput:
    async with request_transaction(sessions) as db:
        actor = await _writer(request, db, 'console.qa.write')
        await catalog.project_for(db, actor, project_id, lock=True)
        try:
            result = await assets.update_tool(
                db,
                project_id,
                item_id,
                catalog.tool_content(body),
                expected_revision=body.expected_revision,
                actor_id=actor.account.id,
            )
        except assets.ToolNameTakenError:
            raise ContractFailureError('TOOL_NAME_TAKEN') from None
        except assets.StaleRevisionError:
            raise ContractFailureError('STALE_REVISION') from None
        return catalog.tool_output(result)
