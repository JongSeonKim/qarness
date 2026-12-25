from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from backend.app.console.api.responses import console_errors
from backend.app.console.schema.case_runs import CaseRuns, RunHistory, RunHistoryQuery
from backend.app.console.service import case_runs
from backend.app.user.security.session import Principal, require_human_credential, requires_read
from backend.core.audit_cursor import CurrentAuditCursorSettings
from backend.database.db import CurrentReadSession

router = APIRouter(dependencies=[Depends(require_human_credential)])


@router.get(
    '/projects/{project_id}/case-runs',
    responses=console_errors(401, 403, 404, 422, 503),
    response_model_exclude_unset=True,
)
async def read_case_runs(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))], db: CurrentReadSession, project_id: UUID
) -> CaseRuns:
    return await case_runs.latest(db, actor, project_id)


@router.get(
    '/projects/{project_id}/test-cases/{tc_id}/runs',
    responses=console_errors(401, 403, 404, 422, 503),
    response_model_exclude_unset=True,
)
async def read_run_history(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))],
    db: CurrentReadSession,
    project_id: UUID,
    tc_id: UUID,
    query: Annotated[RunHistoryQuery, Query()],
    signing: CurrentAuditCursorSettings,
) -> RunHistory:
    return await case_runs.read_history(
        db, actor, project_id, tc_id, query, instance_id=signing.instance_id, cursor_key=signing.cursor_key
    )
