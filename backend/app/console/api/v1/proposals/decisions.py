from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from backend.app.console.api.authorized_writes import ProposalDecisionWrite
from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.proposals import DecisionResult, Proposal, ProposalList, ProposalQuery
from backend.app.console.service import proposals
from backend.app.user.security.session import (
    Principal,
    RequireOrigin,
    authorize_project_read,
    authorize_qa_read,
    require_human_credential,
)
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


async def _read_proposal(request: Request, db: CurrentReadSession, proposal_id: UUID) -> Principal:
    # Validate the path ID before either authorization check.
    require_human_credential(request)
    return await authorize_qa_read(request, db)


async def _read_project_proposals(request: Request, db: CurrentReadSession, project_id: UUID) -> Principal:
    require_human_credential(request)
    return await authorize_project_read(request, db, project_id)


ProposalReader = Annotated[Principal, Depends(_read_proposal)]
ProjectProposalsReader = Annotated[Principal, Depends(_read_project_proposals)]


@router.get('/projects/{project_id}/proposals', responses=CATALOG_ERRORS, response_model_exclude_unset=True)
async def list_console_proposals(
    actor: ProjectProposalsReader, db: CurrentReadSession, project_id: UUID, query: Annotated[ProposalQuery, Query()]
) -> ProposalList:
    return await proposals.list_proposals(db, actor, project_id, query)


@router.get('/proposals/{proposal_id}', responses=CATALOG_ERRORS, response_model_exclude_unset=True)
async def read_console_proposal(actor: ProposalReader, db: CurrentReadSession, proposal_id: UUID) -> Proposal:
    return await proposals.read_proposal(db, actor, proposal_id)


@router.post('/proposals/{proposal_id}/decision', dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def decide_console_proposal(
    proposal_id: UUID, command: ProposalDecisionWrite, factory: CurrentSessionFactory, request_id: RequestId
) -> DecisionResult:
    return await proposals.decide_proposal(
        command.actor.identity,
        factory,
        proposal_id,
        command.body.proposal,
        command.body.key,
        request_id,
        now=datetime.now(UTC),
    )
