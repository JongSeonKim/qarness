from typing import TYPE_CHECKING

from backend.app.catalog.service import definitions, revisions, test_cases
from backend.app.console.schema.catalog import (
    CaseChange,
    CaseInput,
    CaseOutput,
    CatalogItem,
)
from backend.app.console.service import catalog_responses, project_access, write_access
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.user.service.sessions import Principal, SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def list_test_cases(db: AsyncSession, actor: Principal, project_id: UUID) -> list[CatalogItem]:
    await project_access.project_for(db, actor, project_id)
    return [
        CatalogItem(id=item_id, key=key, name=name, revision=revision)
        for item_id, key, name, revision in await test_cases.list_cases(db, project_id)
    ]


async def read_test_case(
    db: AsyncSession, actor: Principal, project_id: UUID, item_id: UUID, rev: int | None = None
) -> CaseOutput:
    await project_access.project_for(db, actor, project_id)
    return catalog_responses.case_output(await test_cases.read_case(db, project_id, item_id, revision=rev))


async def create_test_case(
    identity: SessionIdentity, sessions: SessionFactory, project_id: UUID, body: CaseInput
) -> CaseOutput:
    async with request_transaction(sessions) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.qa.write')
        await project_access.project_for(db, actor, project_id, lock=True)
        try:
            result = await test_cases.create_case(
                db, project_id, definitions.case_content(body), actor_id=actor.account.id
            )
        except test_cases.ToolReferenceMissingError:
            raise ContractFailureError('NOT_FOUND') from None
        except ValueError:
            raise ContractFailureError('INVALID_PAYLOAD') from None
        return catalog_responses.case_output(result)


async def edit_test_case(
    identity: SessionIdentity,
    sessions: SessionFactory,
    project_id: UUID,
    item_id: UUID,
    body: CaseChange,
) -> CaseOutput:
    async with request_transaction(sessions) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.qa.write')
        await project_access.project_for(db, actor, project_id, lock=True)
        try:
            result = await test_cases.update_case(
                db,
                project_id,
                item_id,
                definitions.case_content(body),
                expected_revision=body.expected_revision,
                actor_id=actor.account.id,
            )
        except test_cases.ToolReferenceMissingError:
            raise ContractFailureError('NOT_FOUND') from None
        except ValueError:
            raise ContractFailureError('INVALID_PAYLOAD') from None
        except revisions.StaleRevisionError:
            raise ContractFailureError('STALE_REVISION') from None
        return catalog_responses.case_output(result)
