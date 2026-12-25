from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.proposals import DecisionResult, Proposal, ProposalDecision, ProposalList, ProposalQuery
from backend.app.console.service import proposals
from backend.app.user.security.session import (
    Principal,
    RequireOrigin,
    require_human_credential,
    requires,
    requires_read,
)
from backend.common.http import IdempotencyKey, RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get(
    '/projects/{project_id}/proposals',
    dependencies=[Depends(require_human_credential)],
    responses=CATALOG_ERRORS,
    response_model_exclude_unset=True,
)
async def list_console_proposals(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))],
    db: CurrentReadSession,
    project_id: UUID,
    query: Annotated[ProposalQuery, Query()],
) -> ProposalList:
    return await proposals.list_proposals(db, actor, project_id, query)


@router.get(
    '/proposals/{proposal_id}',
    dependencies=[Depends(require_human_credential)],
    responses=CATALOG_ERRORS,
    response_model_exclude_unset=True,
)
async def read_console_proposal(
    actor: Annotated[Principal, Depends(requires_read('console.qa.read'))], db: CurrentReadSession, proposal_id: UUID
) -> Proposal:
    return await proposals.read_proposal(db, actor, proposal_id)


@router.post(
    '/proposals/{proposal_id}/decision',
    dependencies=[RequireOrigin, Depends(require_human_credential)],
    responses=CATALOG_ERRORS,
)
async def decide_console_proposal(
    actor: Annotated[Principal, Depends(requires('console.qa.write'))],
    proposal_id: UUID,
    body: ProposalDecision,
    key: IdempotencyKey,
    factory: CurrentSessionFactory,
    request_id: RequestId,
) -> DecisionResult:
    return await proposals.decide_proposal(
        actor.identity,
        factory,
        proposal_id,
        body,
        key,
        request_id,
        now=datetime.now(UTC),
    )
