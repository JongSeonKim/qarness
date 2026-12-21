from itertools import starmap
from typing import TYPE_CHECKING

from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError

from backend.app.catalog.domain.categories import CategoryCount, CategoryNameTakenError, CategoryRef, StoredCategory
from backend.app.catalog.model import TcCategory, TestCase, TestCaseCategory
from backend.database.errors import is_unique_violation

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy.sql.elements import ColumnElement

    from backend.database import AsyncSession


def _on_head() -> ColumnElement[bool]:
    return and_(
        TestCase.project_id == TestCaseCategory.project_id,
        TestCase.id == TestCaseCategory.tc_id,
        TestCase.head_revision == TestCaseCategory.revision,
    )


async def list_active(db: AsyncSession, project_id: UUID) -> list[CategoryCount]:
    """Read the active categories and their current usage in one statement."""
    usage = (
        select(TestCaseCategory.category_id, func.count().label('tc_count'))
        .join(TestCase, _on_head())
        .where(TestCaseCategory.project_id == project_id)
        .group_by(TestCaseCategory.category_id)
        .subquery()
    )
    rows = await db.execute(
        select(TcCategory.id, TcCategory.name, func.coalesce(usage.c.tc_count, 0))
        .outerjoin(usage, usage.c.category_id == TcCategory.id)
        .where(TcCategory.project_id == project_id, TcCategory.deleted_at.is_(None))
        .order_by(TcCategory.name, TcCategory.id)
    )
    return list(starmap(CategoryCount, rows))


async def page_active(db: AsyncSession, project_id: UUID, after: UUID | None, limit: int) -> list[CategoryRef]:
    query = select(TcCategory.id, TcCategory.name).where(
        TcCategory.project_id == project_id, TcCategory.deleted_at.is_(None)
    )
    if after is not None:
        query = query.where(TcCategory.id > after)
    rows = await db.execute(query.order_by(TcCategory.id).limit(limit))
    return list(starmap(CategoryRef, rows))


async def find(db: AsyncSession, project_id: UUID, ids: tuple[UUID, ...]) -> list[StoredCategory]:
    """Read the project's categories among ``ids``, deleted ones included, ordered by ID."""
    rows = await db.execute(
        select(TcCategory.id, TcCategory.name, TcCategory.deleted_at.is_not(None))
        .where(TcCategory.project_id == project_id, TcCategory.id.in_(ids))
        .order_by(TcCategory.id)
    )
    return list(starmap(StoredCategory, rows))


async def active_name_owner(db: AsyncSession, project_id: UUID, name_key: str) -> UUID | None:
    return await db.scalar(
        select(TcCategory.id).where(
            TcCategory.project_id == project_id, TcCategory.name_key == name_key, TcCategory.deleted_at.is_(None)
        )
    )


async def usage_count(db: AsyncSession, project_id: UUID, category_id: UUID) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(TestCaseCategory)
        .join(TestCase, _on_head())
        .where(TestCaseCategory.project_id == project_id, TestCaseCategory.category_id == category_id)
    )
    return result.scalar_one()


async def _flush_name(db: AsyncSession) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        if not is_unique_violation(exc):
            raise
        raise CategoryNameTakenError from None


async def insert(db: AsyncSession, project_id: UUID, category_id: UUID, name: str, name_key: str) -> None:
    db.add(TcCategory(id=category_id, project_id=project_id, name=name, name_key=name_key))
    await _flush_name(db)


async def rename(db: AsyncSession, project_id: UUID, category_id: UUID, name: str, name_key: str) -> None:
    category = await _entity(db, project_id, category_id)
    category.name = name
    category.name_key = name_key
    await _flush_name(db)


async def mark_deleted(db: AsyncSession, project_id: UUID, category_id: UUID, now: datetime) -> None:
    category = await _entity(db, project_id, category_id)
    category.deleted_at = now
    await db.flush()


async def _entity(db: AsyncSession, project_id: UUID, category_id: UUID) -> TcCategory:
    result = await db.execute(
        select(TcCategory).where(TcCategory.project_id == project_id, TcCategory.id == category_id)
    )
    return result.scalar_one()
