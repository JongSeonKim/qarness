from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import CaseChange, CaseDetail, CaseInput, CatalogItem
from backend.app.console.service import test_cases
from backend.app.user.security.session import Principal, RequireOrigin, requires, requires_read
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/projects/{project_id}/test-cases', responses=CATALOG_ERRORS)
async def list_console_test_cases(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))], db: CurrentReadSession, project_id: UUID
) -> list[CatalogItem]:
    return await test_cases.list_test_cases(db, actor, project_id)


@router.get('/projects/{project_id}/test-cases/{item_id}', responses=CATALOG_ERRORS)
async def read_console_test_case(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))],
    db: CurrentReadSession,
    project_id: UUID,
    item_id: UUID,
    rev: Annotated[int | None, Query(ge=1)] = None,
) -> CaseDetail:
    return await test_cases.read_test_case(db, actor, project_id, item_id, rev)


@router.post(
    '/projects/{project_id}/test-cases', status_code=201, dependencies=[RequireOrigin], responses=CATALOG_ERRORS
)
async def create_console_test_case(
    actor: Annotated[Principal, Depends(requires('console.qa.write'))],
    project_id: UUID,
    body: CaseInput,
    sessions: CurrentSessionFactory,
) -> CaseDetail:
    return await test_cases.create_test_case(actor.identity, sessions, project_id, body)


@router.put('/projects/{project_id}/test-cases/{item_id}', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def edit_console_test_case(
    actor: Annotated[Principal, Depends(requires('console.qa.write'))],
    project_id: UUID,
    item_id: UUID,
    body: CaseChange,
    sessions: CurrentSessionFactory,
) -> CaseDetail:
    return await test_cases.edit_test_case(actor.identity, sessions, project_id, item_id, body)
