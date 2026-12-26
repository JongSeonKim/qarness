from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from backend.app.execution.crud import artifacts as artifacts_crud
from backend.app.execution.crud import rounds as rounds_crud
from backend.core.evidence_reads import Original

if TYPE_CHECKING:
    from collections.abc import Mapping
    from uuid import UUID

    from backend.app.execution.service.launches import Key
    from backend.database import AsyncSession

_LAST_ASSIGNMENT_NO = 2**31 - 1


@dataclass(frozen=True, slots=True)
class OpenAssignment:
    role: str
    run_id: UUID
    review_attempt_id: UUID | None
    project_id: UUID
    source_attempt: Mapping[str, object] | None
    evidence_refs: frozenset[str]


async def open_assignment(
    db: AsyncSession, owner_id: UUID, epoch: int, key: Key, *, hold_round: bool
) -> OpenAssignment | None:
    if key.assignment_no > _LAST_ASSIGNMENT_NO:
        return None
    named = (owner_id, epoch, key.job_id, key.attempt_id, key.assignment_no)
    found = await artifacts_crud.open_assignment(db, *named)
    if found is not None and hold_round:
        # Keep finalization from closing the assignment before the caller commits, then read it again.
        await rounds_crud.lock_round(db, found.project_id, found.round_id, read=True)
        found = await artifacts_crud.open_assignment(db, *named)
    if found is None:
        return None
    spec = found.spec or {}
    return OpenAssignment(
        role=found.role,
        run_id=found.run_id,
        review_attempt_id=found.review_attempt_id,
        project_id=found.project_id,
        source_attempt=cast('Mapping[str, object] | None', spec.get('source_attempt')),
        evidence_refs=frozenset(cast('list[str]', spec.get('evidence_refs', []))),
    )


async def original(db: AsyncSession, run_id: UUID, artifact_id: str) -> Original | None:
    row = await artifacts_crud.registered_evidence(db, run_id, artifact_id)
    return None if row is None else Original(row.id, row.object_key, row.bytes, row.sha256)
