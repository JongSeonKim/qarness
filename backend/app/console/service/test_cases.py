from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from backend.app.catalog.service import categories, definitions, revisions, test_cases
from backend.app.console.service import catalog_responses, project_access, workload, write_access
from backend.app.proposal.service import queries
from backend.app.system.service import replay
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from backend.app.console.schema.catalog import (
        CaseChange,
        CaseDetail,
        CaseInput,
        CatalogItem,
    )
    from backend.app.user.service.sessions import Principal, SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def list_test_cases(db: AsyncSession, actor: Principal, project_id: UUID) -> list[CatalogItem]:
    await project_access.project_for(db, actor, project_id)
    return [catalog_responses.case_list_item(item) for item in await test_cases.list_cases(db, project_id)]


async def read_test_case(
    db: AsyncSession, actor: Principal, project_id: UUID, item_id: UUID, rev: int | None = None
) -> CaseDetail:
    await project_access.project_for(db, actor, project_id)
    return await catalog_responses.case_detail(db, await test_cases.read_case(db, project_id, item_id, revision=rev))


async def create_test_case(
    identity: SessionIdentity,
    sessions: SessionFactory,
    project_id: UUID,
    body: CaseInput,
    *,
    operation: str,
    key: str,
) -> CaseDetail:
    # Replay revision 1 because the TC may have been edited since creation.
    async with request_transaction(sessions) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.qa.write')
        await project_access.project_for(db, actor, project_id, lock=True)
        # Omitted fields hash as their defaults, so leaving one out does not make another request.
        sent = replay.settings_request(actor.account.id, operation, key, body.model_dump(mode='json', by_alias=True))
        if (first := await replay.find_settings(db, sent)) is not None:
            created = await test_cases.read_case(db, project_id, UUID(str(first['caseId'])), revision=1)
            return await catalog_responses.case_detail(db, created)
        try:
            result = await test_cases.create_case(
                db, project_id, definitions.case_content(body), actor_id=actor.account.id
            )
        except test_cases.ToolReferenceMissingError, categories.CategoryNotFoundError:
            raise ContractFailureError('NOT_FOUND') from None
        except categories.CategoryDeletedError:
            raise ContractFailureError('CATEGORY_DELETED') from None
        except ValueError:
            raise ContractFailureError('INVALID_PAYLOAD') from None
        replay.save(db, sent, result={'caseId': str(result.id)})
        return await catalog_responses.case_detail(db, result)


async def edit_test_case(
    identity: SessionIdentity,
    sessions: SessionFactory,
    project_id: UUID,
    item_id: UUID,
    body: CaseChange,
) -> CaseDetail:
    async with request_transaction(sessions) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.qa.write')
        await project_access.project_for(db, actor, project_id, lock=True)
        labels = await test_cases.case_labels(db, project_id, {item_id})
        if not labels:
            raise ContractFailureError('NOT_FOUND')
        if await queries.has_pending(db, project_id, 'tc', item_id):
            raise ContractFailureError('PROPOSAL_PENDING')
        [(_, _, previous_name)] = labels
        try:
            result = await test_cases.update_case(
                db,
                project_id,
                item_id,
                definitions.case_content(body),
                expected_revision=body.expected_revision,
                keep_categories='category_ids' not in body.model_fields_set,
                actor_id=actor.account.id,
            )
        except test_cases.ToolReferenceMissingError, categories.CategoryNotFoundError:
            raise ContractFailureError('NOT_FOUND') from None
        except categories.CategoryDeletedError:
            raise ContractFailureError('CATEGORY_DELETED') from None
        except ValueError:
            raise ContractFailureError('INVALID_PAYLOAD') from None
        except revisions.StaleRevisionError:
            raise ContractFailureError('STALE_REVISION') from None
        detail = await catalog_responses.case_detail(db, result)
        if previous_name != detail.name:
            await workload.signal_label(db, project_id, tc_id=item_id, now=datetime.now(UTC))
        return detail
