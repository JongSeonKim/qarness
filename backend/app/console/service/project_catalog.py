from typing import TYPE_CHECKING

from backend.app.catalog.service import assets, projects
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
from backend.app.console.service import catalog
from backend.app.system.service import audit, instance
from backend.app.user import security
from backend.app.user.service import accounts
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from uuid import UUID

    from backend.app.user.service.sessions import Principal
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def _writer(
    credentials: security.SessionCredentials, db: AsyncSession, permission: str, *, admin: bool = False
) -> Principal:
    actor = await security.principal_for(credentials, db, lock=True)
    security.require_tab_user(credentials, actor.account.id)
    await security.require_permission(db, actor, permission, admin=admin)
    return actor


async def _qa_reader(
    db: AsyncSession, credentials: security.SessionCredentials, project_id: UUID | None = None
) -> Principal:
    actor = await security.principal_for(credentials, db)
    await security.require_permission(db, actor, 'console.qa.read')
    if project_id is not None:
        await catalog.project_for(db, actor, project_id)
    return actor


async def list_projects(db: AsyncSession, actor: Principal) -> list[ProjectView]:
    return [
        ProjectView.model_validate(project, from_attributes=True)
        for project in await projects.list_projects(db, await catalog.project_scope(db, actor))
    ]


async def list_managed_projects(db: AsyncSession) -> list[ProjectView]:
    return [
        ProjectView.model_validate(project, from_attributes=True) for project in await projects.list_projects(db, None)
    ]


async def read_project(db: AsyncSession, credentials: security.SessionCredentials, project_id: UUID) -> ProjectDetail:
    actor = await _qa_reader(db, credentials)
    return await catalog.project_view(db, actor, project_id)


async def create_project(
    credentials: security.SessionCredentials, sessions: SessionFactory, body: CreateProject, event_id: UUID
) -> ProjectView:
    async with request_transaction(sessions) as db:
        actor = await _writer(credentials, db, 'console.project.manage', admin=True)
        try:
            project = await projects.create_project(db, key=body.key, name=body.name)
        except projects.ProjectKeyTakenError:
            raise ContractFailureError('PROJECT_KEY_TAKEN') from None
        audit.record_project_event(
            db,
            event=audit.AuditEvent.PROJECT_CREATED,
            project_id=project.id,
            actor_id=actor.account.id,
            request_id=event_id,
        )
        return ProjectView(id=project.id, name=project.name, key=project.key, tc_count=0)


async def rename_project(
    credentials: security.SessionCredentials,
    sessions: SessionFactory,
    project_id: UUID,
    body: ProjectName,
    event_id: UUID,
) -> ProjectDetail:
    async with request_transaction(sessions) as db:
        actor = await _writer(credentials, db, 'console.project.manage', admin=True)
        project = await catalog.project_for(db, actor, project_id, lock=True)
        if await projects.rename_project(db, project.id, name=body.name):
            audit.record_project_event(
                db,
                event=audit.AuditEvent.PROJECT_UPDATED,
                project_id=project.id,
                actor_id=actor.account.id,
                request_id=event_id,
            )
        return await catalog.project_view(db, actor, project_id)


async def replace_sut_targets(
    credentials: security.SessionCredentials,
    sessions: SessionFactory,
    project_id: UUID,
    body: TargetListChange,
    resolve_secret: Callable[[UUID, projects.Target], Awaitable[UUID]],
    event_id: UUID,
) -> TargetList:
    async with request_transaction(sessions) as db:
        actor = await _writer(credentials, db, 'console.project.manage', admin=True)
        project = await catalog.project_for(db, actor, project_id, lock=True)
        previous = project.sut_targets_version
        try:
            version = await projects.save_targets(
                db,
                project.id,
                resolve_secret=resolve_secret,
                expected_version=body.expected_version,
                targets=[
                    projects.Target(item.name, item.url, item.kind, item.test_account_ref) for item in body.targets
                ],
            )
        except projects.StaleRevisionError:
            raise ContractFailureError('STALE_REVISION') from None
        except projects.InvalidSutReferenceError:
            raise ContractFailureError('INVALID_PAYLOAD') from None
        if version != previous:
            audit.record_project_event(
                db,
                event=audit.AuditEvent.PROJECT_UPDATED,
                project_id=project.id,
                actor_id=actor.account.id,
                request_id=event_id,
            )
        return await catalog.target_list(db, project_id, version)


async def read_user_access(db: AsyncSession) -> list[UserAccess]:
    return await catalog.users_access(db)


async def write_user_access(
    credentials: security.SessionCredentials,
    sessions: SessionFactory,
    account_id: UUID,
    body: ProjectAssignments,
    event_id: UUID,
) -> None:
    async with request_transaction(sessions) as db:
        actor = await security.principal_for(credentials, db)
        security.require_tab_user(credentials, actor.account.id)
        await accounts.lock_accounts(db, [actor.account.id, account_id])
        actor = await security.principal_for(credentials, db)
        await security.require_permission(db, actor, 'console.user.manage', admin=True)
        await catalog.update_assignments(
            db,
            actor_id=actor.account.id,
            target_id=account_id,
            project_ids=body.project_ids,
            request_id=event_id,
        )


async def write_user_role(
    credentials: security.SessionCredentials,
    sessions: SessionFactory,
    account_id: UUID,
    body: ChangeRole,
    event_id: UUID,
) -> None:
    async with request_transaction(sessions) as db:
        actor = await security.principal_for(credentials, db)
        security.require_tab_user(credentials, actor.account.id)
        if await instance.read_instance_id(db, lock=True) is None:
            raise ContractFailureError('UNAVAILABLE')
        locked = await accounts.lock_accounts(db, [actor.account.id, account_id])
        actor = await security.principal_for(credentials, db)
        await security.require_permission(db, actor, 'console.user.manage', admin=True)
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
                request_id=event_id,
            )


async def list_test_cases(
    db: AsyncSession, credentials: security.SessionCredentials, project_id: UUID
) -> list[CatalogItem]:
    await _qa_reader(db, credentials, project_id)
    return [
        CatalogItem(id=item_id, key=key, name=name, revision=revision)
        for item_id, key, name, revision in await assets.list_cases(db, project_id)
    ]


async def read_test_case(
    db: AsyncSession, credentials: security.SessionCredentials, project_id: UUID, item_id: UUID
) -> CaseOutput:
    await _qa_reader(db, credentials, project_id)
    return catalog.case_output(await assets.read_case(db, project_id, item_id))


async def create_test_case(
    credentials: security.SessionCredentials, sessions: SessionFactory, project_id: UUID, body: CaseInput
) -> CaseOutput:
    async with request_transaction(sessions) as db:
        actor = await _writer(credentials, db, 'console.qa.write')
        await catalog.project_for(db, actor, project_id, lock=True)
        try:
            result = await assets.create_case(db, project_id, catalog.case_content(body), actor_id=actor.account.id)
        except assets.ToolReferenceMissingError:
            raise ContractFailureError('NOT_FOUND') from None
        except ValueError:
            raise ContractFailureError('INVALID_PAYLOAD') from None
        return catalog.case_output(result)


async def edit_test_case(
    credentials: security.SessionCredentials,
    sessions: SessionFactory,
    project_id: UUID,
    item_id: UUID,
    body: CaseChange,
) -> CaseOutput:
    async with request_transaction(sessions) as db:
        actor = await _writer(credentials, db, 'console.qa.write')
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


async def list_tools(db: AsyncSession, credentials: security.SessionCredentials, project_id: UUID) -> list[ToolOutput]:
    await _qa_reader(db, credentials, project_id)
    return [catalog.tool_output(tool) for tool in await assets.list_tools(db, project_id)]


async def read_tool(
    db: AsyncSession, credentials: security.SessionCredentials, project_id: UUID, item_id: UUID
) -> ToolOutput:
    await _qa_reader(db, credentials, project_id)
    return catalog.tool_output(await assets.read_tool(db, project_id, item_id))


async def create_tool(
    credentials: security.SessionCredentials, sessions: SessionFactory, project_id: UUID, body: ToolInput
) -> ToolOutput:
    async with request_transaction(sessions) as db:
        actor = await _writer(credentials, db, 'console.qa.write')
        await catalog.project_for(db, actor, project_id, lock=True)
        try:
            result = await assets.create_tool(db, project_id, catalog.tool_content(body), actor_id=actor.account.id)
        except assets.ToolNameTakenError:
            raise ContractFailureError('TOOL_NAME_TAKEN') from None
        return catalog.tool_output(result)


async def edit_tool(
    credentials: security.SessionCredentials,
    sessions: SessionFactory,
    project_id: UUID,
    item_id: UUID,
    body: ToolChange,
) -> ToolOutput:
    async with request_transaction(sessions) as db:
        actor = await _writer(credentials, db, 'console.qa.write')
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
