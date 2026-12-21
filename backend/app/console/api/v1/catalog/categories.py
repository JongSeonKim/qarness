from uuid import UUID

from fastapi import APIRouter

from backend.app.console.api.authorized_writes import CreateCategoryWrite, DeleteCategoryWrite, RenameCategoryWrite
from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import CategoryDeleted, CategoryItem
from backend.app.console.service import categories
from backend.app.user.security.session import ProjectReader, RequireOrigin
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/projects/{project_id}/tc-categories', responses=CATALOG_ERRORS)
async def list_console_tc_categories(
    actor: ProjectReader, db: CurrentReadSession, project_id: UUID
) -> list[CategoryItem]:
    return await categories.list_categories(db, actor, project_id)


@router.post(
    '/projects/{project_id}/tc-categories', status_code=201, dependencies=[RequireOrigin], responses=CATALOG_ERRORS
)
async def create_console_tc_category(
    command: CreateCategoryWrite, sessions: CurrentSessionFactory, project_id: UUID, event_id: RequestId
) -> CategoryItem:
    return await categories.create_category(command.actor.identity, sessions, project_id, command.body, event_id)


@router.put('/projects/{project_id}/tc-categories/{item_id}', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def rename_console_tc_category(
    command: RenameCategoryWrite,
    sessions: CurrentSessionFactory,
    project_id: UUID,
    item_id: UUID,
    event_id: RequestId,
) -> CategoryItem:
    return await categories.rename_category(
        command.actor.identity, sessions, project_id, item_id, command.body, event_id
    )


@router.post(
    '/projects/{project_id}/tc-categories/{item_id}/delete', dependencies=[RequireOrigin], responses=CATALOG_ERRORS
)
async def delete_console_tc_category(
    command: DeleteCategoryWrite,
    sessions: CurrentSessionFactory,
    project_id: UUID,
    item_id: UUID,
    event_id: RequestId,
) -> CategoryDeleted:
    return await categories.delete_category(
        command.actor.identity, sessions, project_id, item_id, command.body, event_id
    )
