from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from backend.app.catalog.service import projects as catalog_projects
from backend.app.catalog.service import revisions
from backend.app.console.schema.catalog import (
    CreateProject,
    ManagedProject,
    ProjectDetail,
    ProjectName,
    ProjectView,
    TargetList,
    TargetListChange,
)
from backend.app.console.service import catalog_responses, project_access, workload, write_access
from backend.app.system.service import audit
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from uuid import UUID

    from backend.app.user.service.sessions import Principal, SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def list_projects(db: AsyncSession, actor: Principal) -> list[ProjectView]:
    return await _project_views(db, await user_sessions.project_scope(db, actor))


async def list_managed_projects(db: AsyncSession) -> list[ManagedProject]:
    return [
        ManagedProject.model_validate(project, from_attributes=True)
        for project in await catalog_projects.list_managed_projects(db)
    ]


async def _project_views(db: AsyncSession, scope: list[UUID] | None) -> list[ProjectView]:
    return [
        ProjectView.model_validate(project, from_attributes=True)
        for project in await catalog_projects.list_projects(db, scope)
    ]


async def read_project(db: AsyncSession, actor: Principal, project_id: UUID) -> ProjectDetail:
    project = await project_access.project_for(db, actor, project_id)
    return await catalog_responses.project_detail(db, actor, project)


async def create_project(
    identity: SessionIdentity, sessions: SessionFactory, body: CreateProject, event_id: UUID
) -> ProjectView:
    async with request_transaction(sessions) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.project.manage', admin=True)
        try:
            project = await catalog_projects.create_project(db, key=body.key, name=body.name)
        except catalog_projects.ProjectKeyTakenError:
            raise ContractFailureError('PROJECT_KEY_TAKEN') from None
        audit.record_project_event(
            db,
            event=audit.AuditEvent.PROJECT_CREATED,
            project_id=project.id,
            project_name=project.name,
            actor_id=actor.account.id,
            actor_role=actor.role,
            request_id=event_id,
        )
        return ProjectView(id=project.id, name=project.name, key=project.key, tc_count=0)


async def rename_project(
    identity: SessionIdentity,
    sessions: SessionFactory,
    project_id: UUID,
    body: ProjectName,
    event_id: UUID,
) -> ProjectDetail:
    async with request_transaction(sessions) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.project.manage', admin=True)
        project = await project_access.project_for(db, actor, project_id, lock=True)
        renamed = await catalog_projects.rename_project(db, project.id, name=body.name)
        if renamed:
            project = replace(project, name=body.name)
            audit.record_project_event(
                db,
                event=audit.AuditEvent.PROJECT_UPDATED,
                project_id=project.id,
                project_name=project.name,
                actor_id=actor.account.id,
                actor_role=actor.role,
                request_id=event_id,
            )
        detail = await catalog_responses.project_detail(db, actor, project)
        if renamed:
            await workload.signal_label(db, project.id, now=datetime.now(UTC))
        return detail


async def replace_sut_targets(
    identity: SessionIdentity,
    sessions: SessionFactory,
    project_id: UUID,
    body: TargetListChange,
    resolve_secret: Callable[[UUID, catalog_projects.Target], Awaitable[UUID]],
    event_id: UUID,
) -> TargetList:
    async with request_transaction(sessions) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.project.manage', admin=True)
        project = await project_access.project_for(db, actor, project_id, lock=True)
        previous = project.sut_targets_version
        try:
            version = await catalog_projects.save_targets(
                db,
                project.id,
                resolve_secret=resolve_secret,
                expected_version=body.expected_version,
                targets=[
                    catalog_projects.Target(item.name, item.url, item.kind, item.test_account_ref)
                    for item in body.targets
                ],
            )
        except revisions.StaleRevisionError:
            raise ContractFailureError('STALE_REVISION') from None
        except catalog_projects.InvalidSutReferenceError:
            raise ContractFailureError('INVALID_PAYLOAD') from None
        if version != previous:
            audit.record_project_event(
                db,
                event=audit.AuditEvent.PROJECT_UPDATED,
                project_id=project.id,
                project_name=project.name,
                actor_id=actor.account.id,
                actor_role=actor.role,
                request_id=event_id,
            )
        return await catalog_responses.target_list(db, project_id, version)
