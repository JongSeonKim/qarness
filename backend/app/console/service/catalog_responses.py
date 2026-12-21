from typing import TYPE_CHECKING

from backend.app.catalog.service import categories, projects, test_cases, tools
from backend.app.console.schema.catalog import (
    CaseDetail,
    CatalogItem,
    CategoryItem,
    CategoryRef,
    ProjectDetail,
    ProjectMember,
    ReferencedTool,
    StepView,
    TargetList,
    TargetView,
    ToolDetail,
    ToolListItem,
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


async def _saved_by_email(db: AsyncSession, account_id: UUID) -> str:
    return await accounts.account_email(db, account_id)


def _category_refs(refs: tuple[categories.CategoryRef, ...]) -> list[CategoryRef]:
    return [CategoryRef(id=ref.id, name=ref.name) for ref in refs]


def category_item(item: categories.CategoryCount) -> CategoryItem:
    return CategoryItem(id=item.id, name=item.name, tc_count=item.tc_count)


async def case_detail(db: AsyncSession, view: test_cases.CaseView | None) -> CaseDetail:
    if view is None:
        raise ContractFailureError('NOT_FOUND')
    content = view.content
    return CaseDetail(
        category_ids=list(content.category_ids),
        categories=_category_refs(view.categories),
        id=view.id,
        key=view.key,
        saved_by_email=await _saved_by_email(db, view.created_by),
        saved_at=view.created_at,
        name=content.name,
        revision=view.revision,
        outline_markdown=content.outline_markdown,
        exclusive_run=content.exclusive_run,
        tool_ids=list(content.tool_ids),
        steps=[StepView.model_validate(step, from_attributes=True) for step in content.steps],
    )


def case_list_item(item: test_cases.CaseListItem) -> CatalogItem:
    return CatalogItem(
        category_ids=[category.id for category in item.categories],
        categories=_category_refs(item.categories),
        id=item.id,
        key=item.key,
        name=item.name,
        revision=item.revision,
        tools=[ReferencedTool(id=tool.id, name=tool.name) for tool in item.tools],
        updated_at=item.updated_at,
    )


async def tool_detail(db: AsyncSession, view: tools.ToolView | None) -> ToolDetail:
    if view is None:
        raise ContractFailureError('NOT_FOUND')
    content = view.content
    return ToolDetail(
        id=view.id,
        key=view.key,
        name=content.name,
        revision=view.revision,
        saved_by_email=await _saved_by_email(db, view.created_by),
        saved_at=view.created_at,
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
