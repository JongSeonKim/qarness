from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import select

from backend.app.execution.model.rounds import RoundCase
from backend.app.execution.model.runs import Run, Snapshot
from backend.app.execution.service import rounds
from backend.app.review.model.attempts import ReviewAttempt

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


async def store_review(db: AsyncSession, project_id: UUID, tc_id: UUID, owner_id: UUID) -> ReviewAttempt:
    now = datetime.now(UTC)
    round_id, _ = await rounds.create(
        db,
        project_id,
        actor=owner_id,
        name=None,
        urls={'web': 'https://qa.example.org'},
        version='v1',
        refs={},
        users=[owner_id],
        cases=[tc_id],
        now=now,
    )
    case_id = await db.scalar(select(RoundCase.id).where(RoundCase.round_id == round_id))
    assert case_id is not None
    snapshot = Snapshot(
        id=uuid4(),
        case_id=case_id,
        tc_revision=1,
        case_key='QA-001',
        title='Fixture case',
        overview='',
        steps=[],
        tools=[],
        exclusive_run=False,
        digest=b'0' * 32,
    )
    db.add(snapshot)
    await db.flush()
    run_id = uuid4()
    run = Run(
        id=run_id,
        case_id=case_id,
        snapshot_id=snapshot.id,
        attempt=1,
        run_tag=run_id.hex[:8],
        requester_id=owner_id,
        status='recorded',
        version=1,
        verdict='PASS',
        ended_at=now,
    )
    db.add(run)
    await db.flush()
    return await store_review_attempt(db, run, round_id, now=now, state='completed')


async def store_review_attempt(
    db: AsyncSession, run: Run, round_id: UUID, *, now: datetime, state: str
) -> ReviewAttempt:
    review = ReviewAttempt(
        id=uuid4(),
        run_id=run.id,
        case_id=run.case_id,
        round_id=round_id,
        no=1,
        requester_id=run.requester_id,
        seal_hash=b'0' * 32,
        state=state,
        created_at=now,
        ended_at=now if state == 'completed' else None,
    )
    db.add(review)
    await db.flush()
    return review
