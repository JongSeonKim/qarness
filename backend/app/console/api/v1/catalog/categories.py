from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import (
    CategoryCreate,
    CategoryDelete,
    CategoryDeleted,
    CategoryItem,
    CategoryRename,
)
from backend.app.console.service import categories
from backend.app.user.security.session import Principal, RequireOrigin, requires, requires_read
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/projects/{project_id}/tc-categories', responses=CATALOG_ERRORS)
async def list_console_tc_categories(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))], db: CurrentReadSession, project_id: UUID
) -> list[CategoryItem]:
    return await categories.list_categories(db, actor, project_id)


@router.post(
    '/projects/{project_id}/tc-categories', status_code=201, dependencies=[RequireOrigin], responses=CATALOG_ERRORS
)
async def create_console_tc_category(
    actor: Annotated[Principal, Depends(requires('console.project.manage', admin=True))],
    project_id: UUID,
    body: CategoryCreate,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> CategoryItem:
    return await categories.create_category(actor.identity, sessions, project_id, body, event_id)


@router.put('/projects/{project_id}/tc-categories/{item_id}', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def rename_console_tc_category(
    actor: Annotated[Principal, Depends(requires('console.project.manage', admin=True))],
    project_id: UUID,
    item_id: UUID,
    body: CategoryRename,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> CategoryItem:
    return await categories.rename_category(actor.identity, sessions, project_id, item_id, body, event_id)


@router.post(
    '/projects/{project_id}/tc-categories/{item_id}/delete', dependencies=[RequireOrigin], responses=CATALOG_ERRORS
)
async def delete_console_tc_category(
    actor: Annotated[Principal, Depends(requires('console.project.manage', admin=True))],
    project_id: UUID,
    item_id: UUID,
    body: CategoryDelete,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> CategoryDeleted:
    return await categories.delete_category(actor.identity, sessions, project_id, item_id, body, event_id)
