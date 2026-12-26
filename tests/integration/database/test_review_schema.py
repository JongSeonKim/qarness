from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, update
from sqlalchemy.exc import IntegrityError

from backend.app.catalog.service import projects, test_cases
from backend.app.execution.model.results import Evidence
from backend.app.execution.model.runs import Job, RunStep
from backend.app.proposal.model import Proposal
from backend.app.review.model.attempts import ReviewAttempt, ReviewEvidence
from backend.core.path_conf import PROJECT_ROOT
from tests.support.database import engine_for
from tests.support.stored_reviews import store_review

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


async def test_review_constraints(isolated_db: async_sessionmaker[AsyncSession], administrator: UUID) -> None:
    now = datetime.now(UTC)
    async with isolated_db.begin() as db:
        project = await projects.create_project(db, key='QA', name='QA')
        tc = await test_cases.create_case(
            db,
            project.id,
            test_cases.CaseContent('Check evidence', '', False, (test_cases.Step('Open', 'Open the page.'),), ()),
            actor_id=administrator,
        )
        first = await store_review(db, project.id, tc.id, administrator)
        second = await store_review(db, project.id, tc.id, administrator)
        db.add(RunStep(run_id=first.run_id, step_id='1', criteria_version=1))
        await db.flush()
        evidence = Evidence(
            id=uuid4(),
            run_id=first.run_id,
            step_id='1',
            artifact_id='A1',
            object_key='fixture/evidence',
            bytes=1,
            sha256=b'0' * 32,
            registered_at=now,
        )
        db.add(evidence)
        await db.flush()
        transfer = ReviewEvidence(review_attempt_id=first.id, evidence_id=evidence.id, run_id=first.run_id, sent_at=now)
        proposal = Proposal(
            id=uuid4(),
            project_id=project.id,
            proposal_key='P-1',
            author_id=administrator,
            submitter_kind='review_agent',
            origin_round_id=first.round_id,
            review_attempt_id=first.id,
            entity='tc',
            operation='update',
            target_id=tc.id,
            target_key=tc.key,
            base_revision=1,
            replacement={},
            reason='Fixture update',
            submitted_at=now,
            state='pending',
        )
        open_review = ReviewAttempt(
            id=uuid4(),
            run_id=first.run_id,
            case_id=first.case_id,
            round_id=first.round_id,
            requester_id=administrator,
            no=2,
            seal_hash=first.seal_hash,
            state='waiting',
            created_at=now,
        )
        job = Job(
            id=uuid4(),
            run_id=first.run_id,
            owner_id=administrator,
            role='tc',
            spec={},
            spec_fingerprint='0' * 64,
            queue_no=1,
            queued_at=now,
            state='queued',
        )
        db.add_all([transfer, proposal, open_review, job])

    cases = (
        (
            update(ReviewEvidence)
            .where(ReviewEvidence.review_attempt_id == first.id)
            .values(review_attempt_id=second.id, run_id=second.run_id),
            'review_evidence_evidence_id_run_id_fkey',
        ),
        (
            update(Proposal).where(Proposal.id == proposal.id).values(origin_round_id=second.round_id),
            'fk_proposal_review_round',
        ),
        (
            update(ReviewAttempt).where(ReviewAttempt.id == first.id).values(state='running', ended_at=None),
            'uq_review_attempt_open',
        ),
        (update(Job).where(Job.id == job.id).values(spec=None, spec_fingerprint=None), 'ck_job_spec'),
    )
    for statement, constraint in cases:
        with pytest.raises(IntegrityError, match=constraint):
            async with isolated_db.begin() as db:
                await db.execute(statement)


async def test_baseline_upgrades_again_after_downgrade(empty_db: str) -> None:
    def cycle(connection: Connection) -> None:
        config = Config(toml_file=PROJECT_ROOT / 'pyproject.toml', attributes={'connection': connection})
        command.upgrade(config, 'head')
        command.downgrade(config, 'base')
        assert set(inspect(connection).get_table_names()) <= {'alembic_version'}
        command.upgrade(config, 'head')
        assert MigrationContext.configure(connection).get_current_heads() == ('0001',)
        assert inspect(connection).has_table('review_attempt')

    engine = engine_for(empty_db)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(cycle)
    finally:
        await engine.dispose()
