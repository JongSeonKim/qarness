from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.catalog.crud import categories as categories_crud
from backend.app.catalog.crud import test_cases as test_cases_crud
from backend.app.catalog.domain.categories import CategoryCount as CategoryCount
from backend.app.catalog.domain.categories import CategoryDeletedError as CategoryDeletedError
from backend.app.catalog.domain.categories import CategoryNameTakenError as CategoryNameTakenError
from backend.app.catalog.domain.categories import CategoryNotFoundError as CategoryNotFoundError
from backend.app.catalog.domain.categories import CategoryRef as CategoryRef
from backend.app.catalog.domain.categories import category_name_key
from backend.app.catalog.service import revisions

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.catalog.domain.categories import StoredCategory
    from backend.database import AsyncSession


async def list_categories(db: AsyncSession, project_id: UUID) -> list[CategoryCount]:
    return await categories_crud.list_active(db, project_id)


async def page_categories(db: AsyncSession, project_id: UUID, after: UUID | None, limit: int) -> list[CategoryRef]:
    return await categories_crud.page_active(db, project_id, after, limit)


async def require_active(db: AsyncSession, project_id: UUID, ids: tuple[UUID, ...]) -> tuple[CategoryRef, ...]:
    """Name the categories a TC selects, checking every ID's project before any deletion."""
    if not ids:
        return ()
    found = await categories_crud.find(db, project_id, ids)
    if {item.id for item in found} != set(ids):
        raise CategoryNotFoundError
    if any(item.deleted for item in found):
        raise CategoryDeletedError
    return tuple(CategoryRef(item.id, item.name) for item in found)


async def _require_current(db: AsyncSession, project_id: UUID, category_id: UUID) -> StoredCategory:
    found = await categories_crud.find(db, project_id, (category_id,))
    if not found:
        raise CategoryNotFoundError
    if found[0].deleted:
        raise CategoryDeletedError
    return found[0]


async def create_category(db: AsyncSession, project_id: UUID, name: str) -> CategoryCount:
    """Register a cleaned name while the caller holds the project lock."""
    key = category_name_key(name)
    if await categories_crud.active_name_owner(db, project_id, key) is not None:
        raise CategoryNameTakenError
    category_id = uuid4()
    await categories_crud.insert(db, project_id, category_id, name, key)
    return CategoryCount(category_id, name, 0)


async def rename_category(
    db: AsyncSession, project_id: UUID, category_id: UUID, *, name: str, expected_name: str
) -> tuple[CategoryCount, str | None]:
    """Rename under the project lock, returning the previous name when the displayed name changed."""
    current = await _require_current(db, project_id, category_id)
    if current.name != expected_name:
        raise revisions.StaleRevisionError
    previous = None
    if name != current.name:
        key = category_name_key(name)
        if await categories_crud.active_name_owner(db, project_id, key) not in (None, category_id):
            raise CategoryNameTakenError
        await categories_crud.rename(db, project_id, category_id, name, key)
        previous = current.name
    count = await categories_crud.usage_count(db, project_id, category_id)
    return CategoryCount(category_id, name, count), previous


async def delete_category(
    db: AsyncSession,
    project_id: UUID,
    category_id: UUID,
    *,
    expected_name: str,
    expected_tc_count: int,
    actor_id: UUID,
) -> int:
    """Save one new revision without this category for every TC that uses it, then retire it.

    The caller holds the project lock, which every TC and category write takes.
    """
    current = await _require_current(db, project_id, category_id)
    if current.name != expected_name:
        raise revisions.StaleRevisionError
    count = await categories_crud.usage_count(db, project_id, category_id)
    if count != expected_tc_count:
        raise revisions.StaleRevisionError
    if count:
        saved, advanced = await test_cases_crud.save_heads_without_category(db, project_id, category_id, actor_id)
        if (saved, advanced) != (count, count) or await categories_crud.usage_count(db, project_id, category_id):
            raise RuntimeError('Category removal did not reach every current TC')
    await categories_crud.mark_deleted(db, project_id, category_id, datetime.now(UTC))
    return count
