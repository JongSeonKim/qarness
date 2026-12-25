from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

type Entity = Literal['tc', 'tool']
type SubmitterKind = Literal['author_agent', 'review_agent']
type Operation = Literal['create', 'update']
type State = Literal['pending', 'approved', 'rejected']


@dataclass(frozen=True, slots=True)
class Applied:
    id: UUID
    key: str
    revision: int


@dataclass(frozen=True, slots=True)
class RenamedCase:
    project_id: UUID
    tc_id: UUID


@dataclass(frozen=True, slots=True)
class DecisionReceipt:
    proposal_id: UUID
    state: Literal['approved', 'rejected']
    decided_by: UUID
    decided_at: datetime
    rejection_reason: str | None
    applied: Applied | None


@dataclass(frozen=True, slots=True)
class ProposalSummary:
    proposal_id: UUID
    proposal_key: str
    project_id: UUID
    submitter_kind: SubmitterKind
    origin_round_id: UUID | None
    entity: Entity
    operation: Operation
    target_id: UUID | None
    target_key: str | None
    base_revision: int | None
    name: str
    reason: str
    submitted_at: datetime
    state: State
    can_decide: bool


@dataclass(frozen=True, slots=True)
class ProposalDetails:
    summary: ProposalSummary
    decision: DecisionReceipt | None
    base: dict[str, object] | None
    current: dict[str, object] | None
    replacement: dict[str, object]
