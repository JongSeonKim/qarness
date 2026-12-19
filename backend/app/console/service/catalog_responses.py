from typing import TYPE_CHECKING

from backend.app.catalog.service import projects, test_cases, tools
from backend.app.console.schema.catalog import (
    CaseOutput,
    CatalogItem,
    ProjectDetail,
    ProjectMember,
    ReferencedTool,
    StepView,
    TargetList,
    TargetView,
    ToolListItem,
    ToolOutput,
)
from backend.app.user.service import accounts, sessions
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.catalog.service.projects import ProjectRecord
    from backend.database import AsyncSession


async def project_detail(db: AsyncSession, actor: sessions.Principal, project: ProjectRecord) -> ProjectDetail:
    tc_count = await projects.count_project_cases(db, project.id)
    manage = actor.role == 'admin' and 'console.project.manage' in await sessions.effective_permissions(db, actor)
    targets = await target_list(db, project.id, project.sut_targets_version) if manage else None
    members = await accounts.project_members(db, project.id) if manage else []
    return ProjectDetail(
        id=project.id,
        name=project.name,
        key=project.key,
        tc_count=tc_count,
        default_sut_urls={item.name: item.url for item in targets.targets} if targets and targets.targets else None,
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


def case_output(view: test_cases.CaseView | None) -> CaseOutput:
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


def case_list_item(item: test_cases.CaseListItem) -> CatalogItem:
    return CatalogItem(
        id=item.id,
        key=item.key,
        name=item.name,
        revision=item.revision,
        tools=[ReferencedTool(id=tool.id, name=tool.name) for tool in item.tools],
        updated_at=item.updated_at,
    )


def tool_output(view: tools.ToolView | None) -> ToolOutput:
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


def tool_list_item(item: tools.ToolListItem) -> ToolListItem:
    view = item.view
    content = view.content
    return ToolListItem(
        id=view.id,
        key=view.key,
        name=content.name,
        revision=view.revision,
        purpose=content.purpose,
        requires_browser_session=content.requires_browser_session,
        body_markdown=content.body_markdown,
        used_by_tc_count=item.used_by_tc_count,
    )
