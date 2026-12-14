"""프로젝트 수명과 SUT 목록. 조회와 잠금은 호출자가 넘긴 SQL 범위 안에서 수행한다."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from backend.app.catalog.model.project import Project, SutTarget
from backend.common.authorization import require_project_found
from backend.common.errors import RequestError
from backend.common.model import utc_now

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy import SQLColumnExpression, Select
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.sql.elements import ColumnElement

type ProjectScope = ColumnElement[bool]


@dataclass(frozen=True, slots=True)
class SutTargetData:
    name: str
    url: str
    test_account_ref: str | None


def _active(scope: ProjectScope) -> Select[Project]:
    return select(Project).where(Project.retired_at.is_(None), scope)


async def list_projects(session: AsyncSession, scope: ProjectScope) -> list[Project]:
    return list((await session.scalars(_active(scope).order_by(Project.name, Project.id))).all())


async def get_project(
    session: AsyncSession, project_id: UUID, scope: ProjectScope, *, lock: Literal['read', 'write'] | None = None
) -> Project:
    query = _active(scope).where(Project.id == project_id)
    if lock is not None:
        query = query.with_for_update(read=lock == 'read')
    return require_project_found(await session.scalar(query))


async def lock_active_project_ids(session: AsyncSession, ids: set[UUID], scope: ProjectScope) -> set[UUID]:
    if not ids:
        return set()
    query = (
        _active(scope)
        .with_only_columns(Project.id)
        .where(Project.id.in_(ids))
        .order_by(Project.id)
        .with_for_update(read=True)
    )
    return set(await session.scalars(query))


async def create_project(session: AsyncSession, project_key: str, name: str) -> Project:
    project = await session.scalar(
        insert(Project)
        .values(project_key=project_key, name=name)
        .on_conflict_do_nothing(index_elements=[Project.project_key])
        .returning(Project)
    )
    if project is None:
        raise RequestError(409, 'PROJECT_KEY_TAKEN', '이미 사용 중이거나 폐기된 프로젝트 키입니다.')
    return project


async def rename_project(session: AsyncSession, project_id: UUID, name: str, scope: ProjectScope) -> Project:
    project = await get_project(session, project_id, scope, lock='write')
    project.name = name
    return project


async def retire_project(session: AsyncSession, project_id: UUID, scope: ProjectScope) -> None:
    project = await get_project(session, project_id, scope, lock='write')
    project.retired_at = utc_now()


async def _sut_targets(session: AsyncSession, project_id: UUID) -> list[SutTargetData]:
    rows = await session.scalars(select(SutTarget).where(SutTarget.project_id == project_id).order_by(SutTarget.name))
    return [SutTargetData(row.name, row.url, row.test_account_ref) for row in rows]


async def read_sut_targets(
    session: AsyncSession, project_id: UUID, scope: ProjectScope
) -> tuple[int, list[SutTargetData]]:
    # 목록과 버전은 같은 프로젝트 잠금 아래에서 읽는다.
    project = await get_project(session, project_id, scope, lock='read')
    return project.sut_targets_version, await _sut_targets(session, project_id)


async def replace_sut_targets(
    session: AsyncSession, project_id: UUID, scope: ProjectScope, expected_version: int, targets: list[SutTargetData]
) -> tuple[int, list[SutTargetData]]:
    project = await get_project(session, project_id, scope, lock='write')
    if project.sut_targets_version != expected_version:
        raise RequestError(409, 'SUT_TARGET_LIST_CHANGED', '테스트 대상 목록이 바뀌었습니다. 다시 불러오세요.')
    current = await _sut_targets(session, project_id)
    if set(current) != set(targets):
        await session.execute(delete(SutTarget).where(SutTarget.project_id == project_id))
        session.add_all([
            SutTarget(project_id=project_id, name=target.name, url=target.url, test_account_ref=target.test_account_ref)
            for target in targets
        ])
        project.sut_targets_version += 1
        await session.flush()
        current = await _sut_targets(session, project_id)
    return project.sut_targets_version, current


def project_id_column() -> SQLColumnExpression[UUID]:
    return Project.id
