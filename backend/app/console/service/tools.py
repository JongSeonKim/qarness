from typing import TYPE_CHECKING

from backend.app.catalog.service import definitions, revisions, tools
from backend.app.console.service import catalog_responses, project_access, write_access
from backend.app.proposal.service import queries
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema.catalog import (
        ToolChange,
        ToolDetail,
        ToolInput,
        ToolListItem,
    )
    from backend.app.user.service.sessions import Principal, SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def list_tools(db: AsyncSession, actor: Principal, project_id: UUID) -> list[ToolListItem]:
    await project_access.project_for(db, actor, project_id)
    return [catalog_responses.tool_list_item(tool) for tool in await tools.list_tools(db, project_id)]


async def read_tool(
    db: AsyncSession, actor: Principal, project_id: UUID, item_id: UUID, rev: int | None = None
) -> ToolDetail:
    await project_access.project_for(db, actor, project_id)
    return await catalog_responses.tool_detail(db, await tools.read_tool(db, project_id, item_id, revision=rev))


async def create_tool(
    identity: SessionIdentity, sessions: SessionFactory, project_id: UUID, body: ToolInput
) -> ToolDetail:
    async with request_transaction(sessions) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.qa.write')
        await project_access.project_for(db, actor, project_id, lock=True)
        try:
            result = await tools.create_tool(db, project_id, definitions.tool_content(body), actor_id=actor.account.id)
        except tools.ToolNameTakenError:
            raise ContractFailureError('TOOL_NAME_TAKEN') from None
        return await catalog_responses.tool_detail(db, result)


async def edit_tool(
    identity: SessionIdentity,
    sessions: SessionFactory,
    project_id: UUID,
    item_id: UUID,
    body: ToolChange,
) -> ToolDetail:
    async with request_transaction(sessions) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.qa.write')
        await project_access.project_for(db, actor, project_id, lock=True)
        if not await tools.tool_exists(db, project_id, item_id):
            raise ContractFailureError('NOT_FOUND')
        if await queries.has_pending(db, project_id, 'tool', item_id):
            raise ContractFailureError('PROPOSAL_PENDING')
        try:
            result = await tools.update_tool(
                db,
                project_id,
                item_id,
                definitions.tool_content(body),
                expected_revision=body.expected_revision,
                actor_id=actor.account.id,
            )
        except tools.ToolNameTakenError:
            raise ContractFailureError('TOOL_NAME_TAKEN') from None
        except revisions.StaleRevisionError:
            raise ContractFailureError('STALE_REVISION') from None
        return await catalog_responses.tool_detail(db, result)
