from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from backend.app.console.api.responses import console_errors
from backend.app.console.schema.inbox import InboxChange, InboxItem, InboxQuery, InboxView
from backend.app.console.service import inbox
from backend.app.user.security.session import (
    Principal,
    RequireOrigin,
    require_human_credential,
    requires,
    requires_read,
)
from backend.core.audit_cursor import CurrentAuditCursorSettings
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter(dependencies=[Depends(require_human_credential)])


@router.get(
    '/projects/{project_id}/inbox',
    responses=console_errors(401, 403, 404, 422, 503),
    response_model_exclude_unset=True,
)
async def read_inbox(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))],
    db: CurrentReadSession,
    project_id: UUID,
    query: Annotated[InboxQuery, Query()],
    signing: CurrentAuditCursorSettings,
) -> InboxView:
    return await inbox.read(
        db, actor, project_id, query, instance_id=signing.instance_id, cursor_key=signing.cursor_key
    )


@router.patch(
    '/projects/{project_id}/inbox/{item_id}',
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 404, 409, 422, 503),
    response_model_exclude_unset=True,
)
async def change_inbox_item(
    actor: Annotated[Principal, Depends(requires('console.qa.read'))],
    project_id: UUID,
    item_id: UUID,
    body: InboxChange,
    factory: CurrentSessionFactory,
) -> InboxItem:
    return await inbox.change(factory, actor.identity, project_id, item_id, body)
