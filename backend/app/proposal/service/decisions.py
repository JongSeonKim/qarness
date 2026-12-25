from typing import TYPE_CHECKING, cast

from pydantic import ValidationError

from backend.app.catalog.service import categories, definitions, projects, revisions, test_cases, tools
from backend.app.proposal import model as proposal_model
from backend.app.proposal.crud import proposals as proposals_crud
from backend.app.proposal.domain.decisions import Applied, RenamedCase
from backend.app.proposal.domain.decisions import DecisionReceipt as DecisionReceipt
from backend.app.system.service import audit, replay
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def decide(
    db: AsyncSession,
    proposal_id: UUID,
    scope: list[UUID] | None,
    actor_id: UUID,
    actor_role: audit.ActorRole,
    idempotency_key: str,
    rejection_reason: str | None,
    *,
    request_id: UUID,
    now: datetime,
) -> tuple[DecisionReceipt, RenamedCase | None]:
    """Store the decision, and name the TC whose name it changed.

    A rejection, a repeated request and an approval that keeps the name name none.
    """
    proposal = await proposals_crud.find_proposal(db, proposal_id, scope, lock=True)
    project = await projects.read_project(db, proposal.project_id, scope, lock=False) if proposal is not None else None
    if proposal is None or project is None:
        raise ContractFailureError('NOT_FOUND')
    if proposal.submitter_kind != 'author_agent':
        raise ContractFailureError('FORBIDDEN')

    operation = f'POST /proposals/{proposal_id}/decision'
    request = replay.Request.proposal(
        actor_id,
        operation,
        idempotency_key,
        {'decision': 'approve'} if rejection_reason is None else {'decision': 'reject', 'reason': rejection_reason},
    )
    previous = await replay.find_proposal(db, request)
    if previous is not None:
        decision = await proposals_crud.find_decision(db, previous)
        if decision is None:
            raise ContractFailureError('UNAVAILABLE')
        return receipt(decision), None
    if proposal.state != 'pending':
        raise ContractFailureError('ALREADY_DECIDED')

    applied = None
    renamed = None
    if rejection_reason is None:
        project = await projects.read_project(db, proposal.project_id, scope, lock=True)
        if project is None:
            raise ContractFailureError('NOT_FOUND')
        # The project lock keeps every other edit of the TC out, so both names are those this approval sees.
        target = proposal.target_id if proposal.entity == 'tc' else None
        named = await test_cases.case_names(db, {target}) if target else {}
        applied = await _apply(db, proposal, actor_id)
        if target and named != await test_cases.case_names(db, {target}):
            renamed = RenamedCase(proposal.project_id, target)
    decision = proposal_model.ProposalDecision(
        proposal_id=proposal_id,
        actor_id=actor_id,
        decided_at=now,
        rejection_reason=rejection_reason,
        applied_id=applied.id if applied else None,
        applied_key=applied.key if applied else None,
        applied_revision=applied.revision if applied else None,
    )
    proposals_crud.store_decision(db, proposal, decision)
    replay.save(db, request, proposal_id=proposal_id)
    audit.record_proposal_decision(
        db,
        approved=applied is not None,
        actor_id=actor_id,
        actor_role=actor_role,
        project_id=proposal.project_id,
        project_name=project.name,
        proposal_id=proposal_id,
        request_id=request_id,
        decided_at=now,
    )
    return receipt(decision), renamed


def receipt(decision: proposal_model.ProposalDecision) -> DecisionReceipt:
    applied = (
        Applied(decision.applied_id, decision.applied_key, decision.applied_revision)
        if decision.applied_id is not None
        and decision.applied_key is not None
        and decision.applied_revision is not None
        else None
    )
    return DecisionReceipt(
        decision.proposal_id,
        'approved' if applied else 'rejected',
        decision.actor_id,
        decision.decided_at,
        decision.rejection_reason,
        applied,
    )


async def _apply(db: AsyncSession, proposal: proposal_model.Proposal, actor_id: UUID) -> Applied:
    try:
        if proposal.entity == 'tc':
            item = await _apply_case(db, proposal, actor_id)
        else:
            item = await _apply_tool(db, proposal, actor_id)
    except revisions.StaleRevisionError:
        raise ContractFailureError('STALE_REVISION') from None
    except tools.ToolNameTakenError:
        raise ContractFailureError('TOOL_NAME_TAKEN') from None
    except test_cases.ToolReferenceMissingError, categories.CategoryNotFoundError:
        raise ContractFailureError('NOT_FOUND') from None
    except categories.CategoryDeletedError:
        raise ContractFailureError('CATEGORY_DELETED') from None
    except ValidationError, ValueError:
        raise ContractFailureError('INVALID_PAYLOAD') from None

    if item is None:
        raise ContractFailureError('NOT_FOUND')
    return Applied(item.id, item.key, item.revision)


async def _apply_case(
    db: AsyncSession, proposal: proposal_model.Proposal, actor_id: UUID
) -> test_cases.CaseView | None:
    content = definitions.parse_stored_case_replacement(proposal.replacement, new=proposal.operation == 'create')
    if proposal.target_id is None:
        return await test_cases.create_case(db, proposal.project_id, content, actor_id=actor_id)
    return await test_cases.update_case(
        db,
        proposal.project_id,
        proposal.target_id,
        content,
        expected_revision=cast('int', proposal.base_revision),
        actor_id=actor_id,
    )


async def _apply_tool(db: AsyncSession, proposal: proposal_model.Proposal, actor_id: UUID) -> tools.ToolView | None:
    content, _ = definitions.parse_tool_replacement(proposal.replacement)
    if proposal.target_id is None:
        return await tools.create_tool(db, proposal.project_id, content, actor_id=actor_id)
    return await tools.update_tool(
        db,
        proposal.project_id,
        proposal.target_id,
        content,
        expected_revision=cast('int', proposal.base_revision),
        actor_id=actor_id,
    )
