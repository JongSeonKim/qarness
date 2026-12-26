from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from backend.app.console.service import task_claims
from backend.app.execution.service import evidence_reads
from backend.app.review.service import transfers
from backend.common.daemon_contract import EVIDENCE_CHUNK_BYTES

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from uuid import UUID

    from backend.app.execution.service.launches import Key
    from backend.core.evidence_reads import Original
    from backend.database import AsyncSession

type Refusal = Literal['stale_dispatch', 'invalid_request', 'evidence_unavailable']


@dataclass(frozen=True, slots=True)
class ReadRequest:
    key: Key
    source_attempt: Mapping[str, object]
    evidence_ref: str
    index: int


@dataclass(frozen=True, slots=True)
class Grant:
    review_attempt_id: UUID
    run_id: UUID
    original: Original
    last: bool


async def authorize(
    db: AsyncSession, owner_id: UUID, epoch: int, request: ReadRequest, *, hold_round: bool = False
) -> Grant | Refusal:
    # The contract answers with the first failing check, so keep this order.
    found = await evidence_reads.open_assignment(db, owner_id, epoch, request.key, hold_round=hold_round)
    if found is None:
        return 'stale_dispatch'
    if found.role != 'review':
        return 'invalid_request'
    assert found.review_attempt_id is not None
    if not await transfers.attempt_open(db, found.review_attempt_id):
        return 'evidence_unavailable'
    permitted, projects = await task_claims.requester_access(db, owner_id)
    if not permitted or (projects is not None and found.project_id not in projects):
        return 'evidence_unavailable'
    if request.source_attempt != found.source_attempt or request.evidence_ref not in found.evidence_refs:
        return 'evidence_unavailable'
    original = await evidence_reads.original(db, found.run_id, request.evidence_ref)
    if original is None:
        return 'evidence_unavailable'
    if request.index * EVIDENCE_CHUNK_BYTES >= original.size:
        return 'invalid_request'
    return Grant(
        review_attempt_id=found.review_attempt_id,
        run_id=found.run_id,
        original=original,
        last=(request.index + 1) * EVIDENCE_CHUNK_BYTES >= original.size,
    )


async def record_sent(db: AsyncSession, grant: Grant, *, now: datetime) -> None:
    await transfers.record_sent(db, grant.review_attempt_id, grant.original.key, grant.run_id, sent_at=now)
