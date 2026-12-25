from typing import Annotated

from fastapi import APIRouter, Depends, Query

from backend.app.console.api.responses import console_errors
from backend.app.console.schema.workload import Workload, WorkloadQuery
from backend.app.console.service import workload
from backend.app.user.security.session import Principal, require_human_credential, requires_read
from backend.core.audit_cursor import CurrentAuditCursorSettings
from backend.database.db import CurrentReadSession

router = APIRouter(dependencies=[Depends(require_human_credential)])


@router.get('/me/workload', responses=console_errors(401, 403, 422, 503), response_model_exclude_unset=True)
async def read_workload(
    actor: Annotated[Principal, Depends(requires_read())],
    db: CurrentReadSession,
    query: Annotated[WorkloadQuery, Query()],
    signing: CurrentAuditCursorSettings,
) -> Workload:
    return await workload.read(db, actor, query, instance_id=signing.instance_id, cursor_key=signing.cursor_key)
