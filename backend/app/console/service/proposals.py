from dataclasses import asdict
from typing import TYPE_CHECKING

from backend.app.catalog.service import test_cases
from backend.app.console.schema.proposals import DecisionResult, Proposal, ProposalList, ProposalSummary
from backend.app.console.service import project_access, workload, write_access
from backend.app.proposal.service import decisions, queries
from backend.app.user.service import accounts, sessions
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.app.console.schema.proposals import ProposalDecision, ProposalQuery
    from backend.app.user.service.sessions import Principal, SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


def _summary(
    values: queries.ProposalSummary, receipt: decisions.DecisionReceipt | None, email: str | None = None
) -> dict[str, object]:
    if receipt is None:
        return asdict(values)
    assert email is not None
    return asdict(values) | asdict(receipt) | {'decided_by_email': email}


async def _decider_emails(db: AsyncSession, receipts: list[decisions.DecisionReceipt]) -> dict[UUID, str]:
    ids = list(dict.fromkeys(receipt.decided_by for receipt in receipts))
    if not ids:
        return {}
    return await accounts.account_emails(db, ids)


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
    emails = await _decider_emails(db, [decision for _, decision in rows if decision is not None])
    return ProposalList(
        items=[
            ProposalSummary.model_validate(
                _summary(values, decision, emails[decision.decided_by] if decision is not None else None)
            )
            for values, decision in rows
        ]
    )


async def read_proposal(db: AsyncSession, actor: Principal, proposal_id: UUID) -> Proposal:
    scope = await sessions.project_scope(db, actor)
    row = await queries.read_proposal(
        db, proposal_id, scope, can_write='console.qa.write' in await sessions.effective_permissions(db, actor)
    )
    emails = await _decider_emails(db, [row.decision] if row.decision is not None else [])
    return Proposal.model_validate(
        _summary(
            row.summary,
            row.decision,
            emails[row.decision.decided_by] if row.decision is not None else None,
        )
        | {'base': row.base, 'current': row.current, 'replacement': row.replacement}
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
        # Only an approval of a pending change to an existing TC can rename it.
        target = await queries.pending_case_target(db, proposal_id)
        named = await test_cases.case_names(db, {target.tc_id}) if target else {}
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
        if target and named != await test_cases.case_names(db, {target.tc_id}):
            # What was decided is written before the stream heads are taken.
            await db.flush()
            await workload.signal_label(db, target.project_id, tc_id=target.tc_id, now=now)
        return DecisionResult.model_validate(asdict(result))
