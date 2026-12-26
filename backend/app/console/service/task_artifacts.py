# Create the initial review with the verdict before signaling. No business locks may follow stream heads.

from typing import TYPE_CHECKING

from backend.app.console.service import task_claims
from backend.app.execution.service import artifacts
from backend.app.execution.service.artifacts import (  # ruff:ignore[typing-only-first-party-import]
    FileOutcome,
    FinishPlan,
    Outcome,
)
from backend.app.review.service import initial as initial_reviews

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from mypy_boto3_s3 import S3Client

    from backend.app.execution.service.launches import Key as Key
    from backend.core.evidence_uploads import EvidenceUploads
    from backend.database import AsyncSession


async def _signal(db: AsyncSession, owner_id: UUID, outcome: Outcome, now: datetime) -> Outcome:
    if (judged := outcome.judged) is not None:
        await initial_reviews.ensure_initial_review(
            db, judged.run_id, judged.case_id, judged.round_id, judged.requester_id, judged.seal_hash, now=now
        )
    await task_claims.signal(db, owner_id, outcome.changes, now)
    return outcome


async def begin(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    artifact_id: str,
    upload_id: str,
    size_bytes: int,
    uploads: EvidenceUploads,
    now: datetime,
) -> Outcome:
    return await artifacts.begin(
        db,
        owner_id,
        epoch,
        key,
        artifact_id=artifact_id,
        upload_id=upload_id,
        size_bytes=size_bytes,
        uploads=uploads,
        now=now,
    )


async def chunk(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    artifact_id: str,
    upload_id: str,
    index: int,
    data: bytes,
    uploads: EvidenceUploads,
    now: datetime,
) -> Outcome:
    return await artifacts.chunk(
        db,
        owner_id,
        epoch,
        key,
        artifact_id=artifact_id,
        upload_id=upload_id,
        index=index,
        data=data,
        uploads=uploads,
        now=now,
    )


async def status(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    artifact_id: str,
    uploads: EvidenceUploads,
) -> Outcome:
    return await artifacts.status(db, owner_id, epoch, key, artifact_id=artifact_id, uploads=uploads)


async def fail(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    artifact_id: str,
    reason: str,
    uploads: EvidenceUploads,
    now: datetime,
) -> Outcome:
    outcome = await artifacts.fail(
        db, owner_id, epoch, key, artifact_id=artifact_id, reason=reason, uploads=uploads, now=now
    )
    return await _signal(db, owner_id, outcome, now)


async def finish_precheck(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    artifact_id: str,
    upload_id: str,
    uploads: EvidenceUploads,
    now: datetime,
) -> FinishPlan | Outcome:
    return await artifacts.finish_precheck(
        db, owner_id, epoch, key, artifact_id=artifact_id, upload_id=upload_id, uploads=uploads, now=now
    )


async def finish_file(
    plan: FinishPlan,
    *,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
    now: datetime,
) -> FileOutcome | Outcome:
    return await artifacts.finish_file(plan, uploads=uploads, upload_client=upload_client, bucket=bucket, now=now)


async def finish_register(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    plan: FinishPlan,
    file: FileOutcome,
    *,
    now: datetime,
) -> Outcome:
    outcome = await artifacts.finish_register(db, owner_id, epoch, plan, file, now=now)
    return await _signal(db, owner_id, outcome, now)


async def finish_lookup(db: AsyncSession, plan: FinishPlan, file: FileOutcome) -> Outcome:
    return await artifacts.finish_lookup(db, plan, file)
