from dataclasses import asdict
from typing import TYPE_CHECKING

from backend.app.console.schema.proposals import DecisionResult, Proposal, ProposalList, ProposalSummary
from backend.app.console.service import project_access, write_access
from backend.app.proposal.service import decisions, queries
from backend.app.user.service import sessions
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.app.console.schema.proposals import ProposalDecision, ProposalQuery
    from backend.app.user.service.sessions import Principal, SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


def _summary(values: queries.ProposalSummary, receipt: decisions.DecisionReceipt | None) -> dict[str, object]:
    return asdict(values) | (asdict(receipt) if receipt else {})


async def list_proposals(db: AsyncSession, actor: Principal, project_id: UUID, query: ProposalQuery) -> ProposalList:
    await project_access.project_for(db, actor, project_id)
    rows = await queries.list_proposals(
        db,
        project_id,
        can_write='console.qa.write' in await sessions.effective_permissions(db, actor),
        decided=query.tab == 'decided',
        entity=query.entity,
        submitter_kind=query.submitter_kind,
        target_id=query.target_id,
    )
    return ProposalList(items=[ProposalSummary.model_validate(_summary(values, decision)) for values, decision in rows])


async def read_proposal(db: AsyncSession, actor: Principal, proposal_id: UUID) -> Proposal:
    scope = await sessions.project_scope(db, actor)
    row = await queries.read_proposal(
        db, proposal_id, scope, can_write='console.qa.write' in await sessions.effective_permissions(db, actor)
    )
    return Proposal.model_validate(
        _summary(row.summary, row.decision) | {'base': row.base, 'current': row.current, 'replacement': row.replacement}
    )


async def decide_proposal(
    identity: SessionIdentity,
    factory: SessionFactory,
    proposal_id: UUID,
    body: ProposalDecision,
    key: str,
    request_id: UUID,
    *,
    now: datetime,
) -> DecisionResult:
    async with request_transaction(factory) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.qa.write')
        result = await decisions.decide(
            db,
            proposal_id,
            await sessions.project_scope(db, actor),
            actor.account.id,
            actor.role,
            key,
            body.reason if body.decision == 'reject' else None,
            request_id=request_id,
            now=now,
        )
        return DecisionResult.model_validate(asdict(result))
