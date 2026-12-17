from typing import Annotated
from uuid import UUID

from fastapi import APIRouter

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import CaseChange, CaseInput, CaseOutput, CatalogItem
from backend.app.console.service import project_catalog
from backend.app.user.security import AuthorizedWrite, CatalogWriter, ProjectItemReader, ProjectReader, RequireOrigin
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()
NewCase = Annotated[AuthorizedWrite[CaseInput], CatalogWriter(CaseInput, 'project_id')]
CaseEdit = Annotated[AuthorizedWrite[CaseChange], CatalogWriter(CaseChange, 'project_id', 'item_id')]


@router.get('/projects/{project_id}/test-cases', responses=CATALOG_ERRORS)
async def list_console_test_cases(actor: ProjectReader, db: CurrentReadSession, project_id: UUID) -> list[CatalogItem]:
    return await project_catalog.list_test_cases(db, actor, project_id)


@router.get('/projects/{project_id}/test-cases/{item_id}', responses=CATALOG_ERRORS)
async def read_console_test_case(
    actor: ProjectItemReader, db: CurrentReadSession, project_id: UUID, item_id: UUID
) -> CaseOutput:
    return await project_catalog.read_test_case(db, actor, project_id, item_id)


@router.post(
    '/projects/{project_id}/test-cases', status_code=201, dependencies=[RequireOrigin], responses=CATALOG_ERRORS
)
async def create_console_test_case(command: NewCase, sessions: CurrentSessionFactory, project_id: UUID) -> CaseOutput:
    return await project_catalog.create_test_case(command.actor.identity, sessions, project_id, command.body)


@router.put('/projects/{project_id}/test-cases/{item_id}', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def edit_console_test_case(
    command: CaseEdit, sessions: CurrentSessionFactory, project_id: UUID, item_id: UUID
) -> CaseOutput:
    return await project_catalog.edit_test_case(command.actor.identity, sessions, project_id, item_id, command.body)
