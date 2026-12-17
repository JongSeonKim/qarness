from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.catalog.crud import projects
from backend.app.catalog.crud.projects import list_projects as list_projects
from backend.app.catalog.crud.projects import list_targets as list_targets
from backend.app.catalog.crud.projects import read_project as read_project
from backend.app.catalog.domain.projects import PROJECT_KEY_PATTERN as PROJECT_KEY_PATTERN
from backend.app.catalog.domain.projects import ProjectKeyTakenError as ProjectKeyTakenError
from backend.app.catalog.domain.projects import StaleRevisionError
from backend.app.catalog.domain.projects import SutKind as SutKind
from backend.app.catalog.domain.projects import Target as Target
from backend.app.catalog.model import Project

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def active_projects_exist(db: AsyncSession, project_ids: list[UUID]) -> bool:
    return not project_ids or await projects.lock_active_project_ids(db, project_ids) == set(project_ids)


async def active_project_summaries(db: AsyncSession, project_ids: list[UUID]) -> list[tuple[UUID, str, str]]:
    return await projects.list_active_project_summaries(db, project_ids) if project_ids else []


async def create_project(db: AsyncSession, *, key: str, name: str) -> Project:
    project = Project(id=uuid4(), project_key=key, name=name)
    await projects.insert_project(db, project)
    return project


def rename_project(project: Project, *, name: str) -> bool:
    if project.name == name:
        return False
    project.name = name
    return True


async def save_targets(db: AsyncSession, project: Project, *, expected_version: int, targets: list[Target]) -> int:
    if expected_version != project.sut_targets_version:
        raise StaleRevisionError
    await projects.replace_targets(db, project, sorted(targets, key=lambda target: target.name))
    return project.sut_targets_version
