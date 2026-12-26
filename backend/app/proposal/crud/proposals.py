from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, cast, func, select

from backend.app.proposal.model import Proposal, ProposalDecision

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def lock_attachment_candidates(db: AsyncSession, project_id: UUID) -> None:
    # Finalization must take the shared lock on this key before selecting candidates to exclude concurrent submissions.
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f'proposal-attachments:{project_id}', 0))))


async def next_proposal_key(db: AsyncSession, project_id: UUID) -> str:
    latest = await db.scalar(
        select(func.max(cast(func.substr(Proposal.proposal_key, 3), BigInteger))).where(
            Proposal.project_id == project_id
        )
    )
    return f'P-{(latest or 0) + 1}'


async def insert_submission(db: AsyncSession, proposal: Proposal) -> None:
    db.add(proposal)
    await db.flush()


async def find_proposal(
    db: AsyncSession, proposal_id: UUID, scope: list[UUID] | None, *, lock: bool
) -> Proposal | None:
    query = select(Proposal).where(Proposal.id == proposal_id)
    if scope is not None:
        query = query.where(Proposal.project_id.in_(scope))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(query)


async def has_pending(db: AsyncSession, project_id: UUID, entity: str, target_id: UUID) -> bool:
    # Approval locks the proposal before the project. A row lock here would reverse that order.
    pending = select(Proposal.id).where(
        Proposal.project_id == project_id,
        Proposal.entity == entity,
        Proposal.target_id == target_id,
        Proposal.state == 'pending',
    )
    return bool(await db.scalar(select(pending.exists())))


async def list_proposals(
    db: AsyncSession,
    project_id: UUID,
    *,
    decided: bool,
    entity: str | None,
    submitter_kind: str | None,
    target_id: UUID | None,
) -> list[tuple[Proposal, ProposalDecision | None]]:
    query = select(Proposal, ProposalDecision).outerjoin(ProposalDecision).where(Proposal.project_id == project_id)
    if entity is not None:
        query = query.where(Proposal.entity == entity)
    if submitter_kind is not None:
        query = query.where(Proposal.submitter_kind == submitter_kind)
    if target_id is not None:
        query = query.where(Proposal.target_id == target_id)
    if decided:
        query = query.where(Proposal.state != 'pending').order_by(
            ProposalDecision.decided_at.desc(), Proposal.id.desc()
        )
    else:
        query = query.where(Proposal.state == 'pending').order_by(Proposal.submitted_at, Proposal.id)
    return [(proposal, decision) for proposal, decision in await db.execute(query)]


async def find_decision(db: AsyncSession, proposal_id: UUID) -> ProposalDecision | None:
    return await db.get(ProposalDecision, proposal_id)


def store_decision(db: AsyncSession, proposal: Proposal, decision: ProposalDecision) -> None:
    proposal.state = 'approved' if decision.rejection_reason is None else 'rejected'
    db.add(decision)
