from itertools import starmap
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from backend.app.catalog.domain.projects import ProjectKeyTakenError, ProjectSummary
from backend.app.catalog.model import Project, ProjectDeletion, SutTarget, TestCase
from backend.database.errors import is_unique_violation

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.catalog.domain.projects import Target
    from backend.database import AsyncSession


async def lock_active_project_ids(db: AsyncSession, project_ids: list[UUID]) -> set[UUID]:
    return set(
        await db.scalars(
            select(Project.id)
            .where(Project.id.in_(project_ids), Project.retired_at.is_(None))
            .order_by(Project.id)
            .with_for_update(read=True)
        )
    )


async def list_active_project_summaries(db: AsyncSession, project_ids: list[UUID]) -> list[tuple[UUID, str, str]]:
    return [
        (project_id, key, name)
        for project_id, key, name in await db.execute(
            select(Project.id, Project.project_key, Project.name)
            .where(Project.id.in_(project_ids), Project.retired_at.is_(None))
            .order_by(Project.name, Project.id)
        )
    ]


async def project_names(db: AsyncSession, project_ids: list[UUID]) -> dict[UUID, str]:
    if not project_ids:
        return {}
    rows = await db.execute(select(Project.id, Project.name).where(Project.id.in_(project_ids)))
    return dict(rows.all())


async def active_ids(db: AsyncSession, scope: list[UUID] | None) -> list[UUID]:
    query = select(Project.id).where(Project.retired_at.is_(None))
    if scope is not None:
        query = query.where(Project.id.in_(scope))
    return list(await db.scalars(query))


async def list_projects(db: AsyncSession, scope: list[UUID] | None) -> list[ProjectSummary]:
    tc_count = select(func.count()).where(TestCase.project_id == Project.id).correlate(Project).scalar_subquery()
    query = select(Project.id, Project.project_key, Project.name, tc_count).where(Project.retired_at.is_(None))
    if scope is not None:
        query = query.where(Project.id.in_(scope))
    return list(starmap(ProjectSummary, await db.execute(query.order_by(Project.name, Project.id))))


async def list_project_target_urls(db: AsyncSession, project_ids: list[UUID]) -> dict[UUID, dict[str, str]]:
    rows = await db.execute(
        select(SutTarget.project_id, SutTarget.name, SutTarget.url)
        .where(SutTarget.project_id.in_(project_ids))
        .order_by(SutTarget.project_id, SutTarget.name)
    )
    urls: dict[UUID, dict[str, str]] = {}
    for project_id, name, url in rows:
        urls.setdefault(project_id, {})[name] = url
    return urls


async def page_projects(
    db: AsyncSession, scope: list[UUID] | None, after: UUID | None, limit: int
) -> list[tuple[UUID, str, str]]:
    query = select(Project.id, Project.project_key, Project.name).where(Project.retired_at.is_(None))
    if scope is not None:
        query = query.where(Project.id.in_(scope))
    if after is not None:
        query = query.where(Project.id > after)
    return [(id_, key, name) for id_, key, name in await db.execute(query.order_by(Project.id).limit(limit))]


async def count_project_cases(db: AsyncSession, project_id: UUID) -> int:
    result = await db.execute(select(func.count()).select_from(TestCase).where(TestCase.project_id == project_id))
    return result.scalar_one()


async def read_project(db: AsyncSession, project_id: UUID, scope: list[UUID] | None, *, lock: bool) -> Project | None:
    query = select(Project).where(Project.id == project_id, Project.retired_at.is_(None))
    if scope is not None:
        query = query.where(Project.id.in_(scope))
    return await db.scalar(query.with_for_update() if lock else query)


async def insert_project(db: AsyncSession, project: Project) -> None:
    # Prefix reservations span two tables, so a unique index on projects alone cannot protect this check.
    await db.execute(select(func.pg_advisory_xact_lock(0x7161726E657373)))
    if await db.scalar(select(ProjectDeletion.project_id).where(ProjectDeletion.project_key == project.project_key)):
        raise ProjectKeyTakenError
    db.add(project)
    try:
        await db.flush()
    except IntegrityError as exc:
        if not is_unique_violation(exc):
            raise
        raise ProjectKeyTakenError from None


async def list_targets(db: AsyncSession, project_id: UUID) -> list[SutTarget]:
    return list(await db.scalars(select(SutTarget).where(SutTarget.project_id == project_id).order_by(SutTarget.name)))


async def replace_targets(db: AsyncSession, project: Project, targets: list[Target]) -> None:
    current = await list_targets(db, project.id)
    desired = [
        (
            target.name,
            target.url,
            target.kind,
            target.test_account_version,
            target.test_account_ref.removeprefix('secret://') if target.test_account_ref is not None else None,
        )
        for target in targets
    ]
    if [(row.name, row.url, row.kind, row.test_account_ref, row.test_account_name) for row in current] == desired:
        return
    await db.execute(delete(SutTarget).where(SutTarget.project_id == project.id))
    db.add_all(
        SutTarget(
            project_id=project.id,
            name=name,
            url=url,
            kind=kind,
            test_account_ref=version,
            test_account_name=alias,
        )
        for name, url, kind, version, alias in desired
    )
    project.sut_targets_version += 1
    await db.flush()


async def rename_project(db: AsyncSession, project_id: UUID, name: str) -> bool:
    changed = await db.scalar(
        update(Project).where(Project.id == project_id, Project.name != name).values(name=name).returning(Project.id)
    )
    return changed is not None


async def issue_case_key(db: AsyncSession, project_id: UUID) -> str:
    prefix, number = (
        await db.execute(
            update(Project)
            .where(Project.id == project_id)
            .values(last_tc_no=Project.last_tc_no + 1)
            .returning(Project.project_key, Project.last_tc_no)
        )
    ).one()
    return f'{prefix}-{number:03}'
