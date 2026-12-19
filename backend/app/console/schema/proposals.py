from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, Field, StringConstraints, model_validator

from backend.app.console.schema.accounts import EmailOutput
from backend.app.console.schema.catalog import CaseOutput, ToolOutput
from backend.app.console.schema.timestamps import UtcOutput
from backend.common.schema import WireModel, WireOutput

Entity = Literal['tc', 'tool']
SubmitterKind = Literal['author_agent', 'review_agent']
Nonblank = Annotated[str, StringConstraints(pattern=r'\S')]
Revision = Annotated[int, Field(ge=1)]


def _no_nul(value: str) -> str:
    if '\x00' in value:
        raise ValueError('NUL is not allowed')
    return value


RejectionReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000), AfterValidator(_no_nul)
]


class ApproveProposal(WireModel):
    decision: Literal['approve']


class RejectProposal(WireModel):
    decision: Literal['reject']
    reason: RejectionReason


type ProposalDecision = Annotated[ApproveProposal | RejectProposal, Field(discriminator='decision')]


class ProposalQuery(WireModel):
    tab: Literal['pending', 'decided'] = 'pending'
    entity: Entity | None = None
    submitter_kind: SubmitterKind | None = None
    target_id: UUID | None = None


class AppliedRevision(WireOutput):
    id: UUID
    key: Nonblank
    revision: Revision


def _validate_result(state: str, reason: str | None, applied: AppliedRevision | None) -> None:
    if state == 'approved' and reason is None and applied is not None:
        return
    if state == 'rejected' and reason is not None and applied is None:
        return
    raise ValueError('The result must match the decision')


class DecisionResult(WireOutput):
    proposal_id: UUID
    state: Literal['approved', 'rejected']
    decided_by: UUID
    decided_at: UtcOutput
    rejection_reason: RejectionReason | None
    applied: AppliedRevision | None

    @model_validator(mode='after')
    def validate_result(self) -> DecisionResult:
        _validate_result(self.state, self.rejection_reason, self.applied)
        return self


class ProposalSummary(WireOutput):
    proposal_id: UUID
    proposal_key: Annotated[str, StringConstraints(pattern=r'^P-[1-9][0-9]*$')]
    project_id: UUID
    submitter_kind: SubmitterKind
    origin_round_id: UUID | None
    entity: Entity
    operation: Literal['create', 'update']
    target_id: UUID | None
    target_key: Nonblank | None
    base_revision: Revision | None
    name: Nonblank
    reason: Nonblank
    submitted_at: UtcOutput
    state: Literal['pending', 'approved', 'rejected']
    can_decide: bool
    decided_by: UUID | None = None
    decided_at: UtcOutput | None = None
    rejection_reason: RejectionReason | None = None
    applied: AppliedRevision | None = None
    decided_by_email: EmailOutput | None = None

    @model_validator(mode='after')
    def validate_summary(self) -> ProposalSummary:
        if (self.submitter_kind == 'review_agent') != (self.origin_round_id is not None):
            raise ValueError('Invalid originating round')
        targets = (self.target_id, self.target_key, self.base_revision)
        if not all((item is not None) == (self.operation == 'update') for item in targets):
            raise ValueError('Invalid proposal target')
        decision_fields = {'decided_by', 'decided_at', 'rejection_reason', 'applied', 'decided_by_email'}
        if self.state == 'pending':
            if self.model_fields_set & decision_fields:
                raise ValueError('A pending proposal has no decision')
        else:
            if (
                self.can_decide
                or not decision_fields <= self.model_fields_set
                or not self.decided_by
                or not self.decided_at
                or not self.decided_by_email
            ):
                raise ValueError('A decided proposal requires a completed decision')
            _validate_result(self.state, self.rejection_reason, self.applied)
        return self


class Proposal(ProposalSummary):
    base: CaseOutput | ToolOutput | None
    current: CaseOutput | ToolOutput | None
    replacement: dict[str, object]

    @model_validator(mode='after')
    def validate_comparison(self) -> Proposal:
        if not all((snapshot is not None) == (self.operation == 'update') for snapshot in (self.base, self.current)):
            raise ValueError('Invalid comparison')
        name = self.replacement.get('name')
        if not isinstance(name, str) or not name.strip():
            raise ValueError('The replacement must supply a name')
        return self


class ProposalList(WireOutput):
    items: list[ProposalSummary]
