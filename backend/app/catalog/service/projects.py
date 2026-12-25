from typing import TYPE_CHECKING, cast
from uuid import uuid4

from backend.app.catalog import model as catalog_model
from backend.app.catalog.crud import projects as projects_crud
from backend.app.catalog.domain.projects import PROJECT_KEY_PATTERN as PROJECT_KEY_PATTERN
from backend.app.catalog.domain.projects import InvalidSutReferenceError as InvalidSutReferenceError
from backend.app.catalog.domain.projects import ManagedProjectSummary, ProjectRecord, ProjectSummary
from backend.app.catalog.domain.projects import ProjectKeyTakenError as ProjectKeyTakenError
from backend.app.catalog.domain.projects import Target as Target
from backend.app.catalog.service import revisions

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from uuid import UUID

    from backend.app.catalog.domain.projects import SutKind
    from backend.database import AsyncSession


async def active_projects_exist(db: AsyncSession, project_ids: list[UUID]) -> bool:
    return not project_ids or await projects_crud.lock_active_project_ids(db, project_ids) == set(project_ids)


async def active_project_summaries(db: AsyncSession, project_ids: list[UUID]) -> list[tuple[UUID, str, str]]:
    return await projects_crud.list_active_project_summaries(db, project_ids) if project_ids else []


async def project_names(db: AsyncSession, project_ids: list[UUID]) -> dict[UUID, str]:
    return await projects_crud.project_names(db, project_ids)


async def active_ids(db: AsyncSession, scope: list[UUID] | None) -> list[UUID]:
    """The projects in ``scope`` that are still in use; no scope means every one."""
    return await projects_crud.active_ids(db, scope)


async def list_projects(db: AsyncSession, scope: list[UUID] | None) -> list[ProjectSummary]:
    return await projects_crud.list_projects(db, scope)


async def list_managed_projects(db: AsyncSession) -> list[ManagedProjectSummary]:
    projects_list = await projects_crud.list_projects(db, None)
    urls = await projects_crud.list_project_target_urls(db, [project.id for project in projects_list])
    return [
        ManagedProjectSummary(
            project.id,
            project.key,
            project.name,
            project.tc_count,
            urls.get(project.id) or None,
        )
        for project in projects_list
    ]


async def count_project_cases(db: AsyncSession, project_id: UUID) -> int:
    return await projects_crud.count_project_cases(db, project_id)


async def read_project(
    db: AsyncSession, project_id: UUID, scope: list[UUID] | None, *, lock: bool
) -> ProjectRecord | None:
    row = await projects_crud.read_project(db, project_id, scope, lock=lock)
    return ProjectRecord(row.id, row.project_key, row.name, row.sut_targets_version) if row is not None else None


async def list_targets(db: AsyncSession, project_id: UUID) -> list[Target]:
    return [
        Target(
            row.name,
            row.url,
            cast('SutKind', row.kind),
            f'secret://{row.test_account_name}' if row.test_account_name is not None else None,
            row.test_account_ref,
        )
        for row in await projects_crud.list_targets(db, project_id)
    ]


async def create_project(db: AsyncSession, *, key: str, name: str) -> ProjectRecord:
    project = catalog_model.Project(id=uuid4(), project_key=key, name=name)
    await projects_crud.insert_project(db, project)
    return ProjectRecord(project.id, key, name, project.sut_targets_version)


async def rename_project(db: AsyncSession, project_id: UUID, *, name: str) -> bool:
    return await projects_crud.rename_project(db, project_id, name)


async def save_targets(
    db: AsyncSession,
    project_id: UUID,
    *,
    expected_version: int,
    targets: list[Target],
    resolve_secret: Callable[[UUID, Target], Awaitable[UUID]],
) -> int:
    project = await projects_crud.read_project(db, project_id, None, lock=True)
    assert project is not None  # The entry point holds the project lock after checking scope.
    if expected_version != project.sut_targets_version:
        raise revisions.StaleRevisionError
    confirmed = [
        Target(item.name, item.url, item.kind, item.test_account_ref, await resolve_secret(project_id, item))
        if item.test_account_ref is not None
        else item
        for item in sorted(targets, key=lambda target: target.name)
    ]
    await projects_crud.replace_targets(db, project, confirmed)
    return project.sut_targets_version


async def page_projects(
    db: AsyncSession, scope: list[UUID] | None, after: UUID | None, limit: int
) -> list[tuple[UUID, str, str]]:
    return await projects_crud.page_projects(db, scope, after, limit)
