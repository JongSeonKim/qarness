from typing import TYPE_CHECKING

from backend.app.catalog.service import assets, projects
from backend.app.console.schema.catalog import (
    CaseOutput,
    ProjectDetail,
    ProjectMember,
    StepView,
    TargetList,
    TargetView,
    ToolOutput,
    UserAccess,
)
from backend.app.system.service import audit
from backend.app.user.service import accounts, sessions
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema.catalog import CaseFields, ToolInput
    from backend.database import AsyncSession


async def project_scope(db: AsyncSession, actor: sessions.Principal) -> list[UUID] | None:
    return None if actor.role == 'admin' else await sessions.assigned_projects(db, actor.account.id)


async def require_permission(db: AsyncSession, actor: sessions.Principal, code: str, *, admin: bool = False) -> None:
    if (admin and actor.role != 'admin') or code not in await sessions.effective_permissions(db, actor):
        raise ContractFailureError('FORBIDDEN')


async def project_for(
    db: AsyncSession, actor: sessions.Principal, project_id: UUID, *, lock: bool = False
) -> projects.ProjectRecord:
    project = await projects.read_project(db, project_id, await project_scope(db, actor), lock=lock)
    if project is None:
        raise ContractFailureError('NOT_FOUND')
    return project


async def project_view(db: AsyncSession, actor: sessions.Principal, project_id: UUID) -> ProjectDetail:
    project = await project_for(db, actor, project_id)
    details = await projects.list_projects(db, [project.id])
    manage = actor.role == 'admin' and 'console.project.manage' in await sessions.effective_permissions(db, actor)
    targets = await target_list(db, project.id, project.sut_targets_version) if manage else None
    members = await accounts.project_members(db, project.id) if manage else []
    return ProjectDetail(
        id=project.id,
        name=project.name,
        key=project.key,
        tc_count=details[0].tc_count,
        default_sut_urls={item.name: item.url for item in targets.targets} or None if targets else None,
        sut_targets=targets,
        accounts=[
            ProjectMember.model_validate({'id': member.id, 'email': member.email_norm, 'status': member.status})
            for member in members
            if member.email_norm is not None
        ],
    )


async def target_list(db: AsyncSession, project_id: UUID, version: int) -> TargetList:
    targets = await projects.list_targets(db, project_id)
    return TargetList(
        version=version, targets=[TargetView.model_validate(target, from_attributes=True) for target in targets]
    )


async def users_access(db: AsyncSession) -> list[UserAccess]:
    memberships = await accounts.all_project_assignments(db)
    return [
        UserAccess(
            id=account.id,
            email=account.email_norm,
            role='admin' if role == 'admin' else 'user',
            project_ids=memberships.get(account.id, []),
        )
        for account, role in await accounts.list_humans(db)
        if account.email_norm is not None
    ]


async def update_assignments(
    db: AsyncSession,
    *,
    actor_id: UUID,
    target_id: UUID,
    project_ids: list[UUID],
    request_id: UUID,
) -> None:
    if not await accounts.is_web_account(db, target_id) or not await projects.active_projects_exist(db, project_ids):
        raise ContractFailureError('NOT_FOUND')
    changed = await accounts.replace_project_assignments(db, target_id, set(project_ids))
    audit.record_project_assignments(
        db, request_id=request_id, actor_id=actor_id, subject_id=target_id, project_ids=sorted(changed)
    )


def case_content(body: CaseFields) -> assets.CaseContent:
    return assets.CaseContent(
        body.name,
        body.outline_markdown,
        body.exclusive_run,
        tuple(assets.Step(step.title, step.body_markdown, step.step_no) for step in body.steps),
        tuple(sorted(body.tool_ids)),
    )


def tool_content(body: ToolInput) -> assets.ToolContent:
    return assets.ToolContent(body.name, body.purpose, body.requires_browser_session, body.body_markdown)


def case_output(view: assets.CaseView | None) -> CaseOutput:
    if view is None:
        raise ContractFailureError('NOT_FOUND')
    content = view.content
    return CaseOutput(
        id=view.id,
        key=view.key,
        name=content.name,
        revision=view.revision,
        outline_markdown=content.outline_markdown,
        exclusive_run=content.exclusive_run,
        tool_ids=list(content.tool_ids),
        steps=[StepView.model_validate(step, from_attributes=True) for step in content.steps],
    )


def tool_output(view: assets.ToolView | None) -> ToolOutput:
    if view is None:
        raise ContractFailureError('NOT_FOUND')
    content = view.content
    return ToolOutput(
        id=view.id,
        key=view.key,
        name=content.name,
        revision=view.revision,
        purpose=content.purpose,
        requires_browser_session=content.requires_browser_session,
        body_markdown=content.body_markdown,
    )
