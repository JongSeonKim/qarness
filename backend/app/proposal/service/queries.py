from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from backend.app.catalog.service import definitions, projects, test_cases, tools
from backend.app.proposal.crud import proposals as proposals_crud
from backend.app.proposal.domain.decisions import ProposalDetails as ProposalDetails
from backend.app.proposal.domain.decisions import ProposalSummary as ProposalSummary
from backend.app.proposal.service import decisions
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.proposal import model as proposal_model
    from backend.app.proposal.domain.decisions import Entity, Operation, State, SubmitterKind
    from backend.database import AsyncSession


@dataclass(frozen=True, slots=True)
class CaseTarget:
    project_id: UUID
    tc_id: UUID


async def pending_case_target(db: AsyncSession, proposal_id: UUID) -> CaseTarget | None:
    """The TC a pending proposal would change. Nothing is checked, so it is not to be shown to anyone."""
    found = await proposals_crud.pending_case_target(db, proposal_id)
    return None if found is None else CaseTarget(*found)


def _summary(proposal: proposal_model.Proposal, *, can_write: bool) -> ProposalSummary:
    return ProposalSummary(
        proposal.id,
        proposal.proposal_key,
        proposal.project_id,
        cast('SubmitterKind', proposal.submitter_kind),
        proposal.origin_round_id,
        cast('Entity', proposal.entity),
        cast('Operation', proposal.operation),
        proposal.target_id,
        proposal.target_key,
        proposal.base_revision,
        cast('str', proposal.replacement['name']),
        proposal.reason,
        proposal.submitted_at,
        cast('State', proposal.state),
        can_write and proposal.state == 'pending' and proposal.submitter_kind == 'author_agent',
    )


async def list_proposals(
    db: AsyncSession,
    project_id: UUID,
    *,
    can_write: bool,
    decided: bool,
    entity: str | None,
    submitter_kind: str | None,
    target_id: UUID | None,
) -> list[tuple[ProposalSummary, decisions.DecisionReceipt | None]]:
    rows = await proposals_crud.list_proposals(
        db, project_id, decided=decided, entity=entity, submitter_kind=submitter_kind, target_id=target_id
    )
    return [
        (_summary(row, can_write=can_write), decisions.receipt(decision) if decision else None)
        for row, decision in rows
    ]


async def read_proposal(
    db: AsyncSession, proposal_id: UUID, scope: list[UUID] | None, *, can_write: bool
) -> ProposalDetails:
    proposal = await proposals_crud.find_proposal(db, proposal_id, scope, lock=False)
    if proposal is None or await projects.read_project(db, proposal.project_id, scope, lock=False) is None:
        raise ContractFailureError('NOT_FOUND')
    decision = await proposals_crud.find_decision(db, proposal_id) if proposal.state != 'pending' else None
    base = current = None
    if proposal.target_id is not None:
        base = await _snapshot(db, proposal, proposal.target_id, proposal.base_revision)
        current = await _snapshot(db, proposal, proposal.target_id, None)
    return ProposalDetails(
        _summary(proposal, can_write=can_write),
        decisions.receipt(decision) if decision else None,
        base,
        current,
        proposal.replacement,
    )


async def _snapshot(
    db: AsyncSession, proposal: proposal_model.Proposal, target_id: UUID, revision: int | None
) -> dict[str, object]:
    if proposal.entity == 'tc':
        case = await test_cases.read_case(db, proposal.project_id, target_id, revision=revision)
        if case is not None:
            return {'id': case.id, 'key': case.key, 'revision': case.revision} | definitions.case_body(case)
    else:
        tool = await tools.read_tool(db, proposal.project_id, target_id, revision=revision)
        if tool is not None:
            return {'id': tool.id, 'key': tool.key, 'revision': tool.revision} | definitions.tool_body(tool)
    raise ContractFailureError('NOT_FOUND')
