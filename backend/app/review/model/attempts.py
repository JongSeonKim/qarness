from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class ReviewAttempt(Base):
    __tablename__ = 'review_attempt'
    __table_args__ = (
        UniqueConstraint('run_id', 'no'),
        UniqueConstraint('id', 'run_id'),
        UniqueConstraint('id', 'round_id'),
        ForeignKeyConstraint(['run_id', 'case_id'], ['run.id', 'run.case_id']),
        ForeignKeyConstraint(['case_id', 'round_id'], ['round_case.id', 'round_case.round_id']),
        CheckConstraint('no > 0', name='ck_review_attempt_no'),
        CheckConstraint("state IN ('waiting','running','completed','failed','ended')", name='ck_review_attempt_state'),
        CheckConstraint(
            "(end_reason IS NOT NULL) = (state IN ('failed','ended')) "
            "AND (ended_at IS NOT NULL) = (state IN ('completed','failed','ended'))",
            name='ck_review_attempt_end',
        ),
        CheckConstraint(
            "CASE state WHEN 'ended' THEN end_reason IN ('review_held','round_finalized','device_replaced') "
            "WHEN 'failed' THEN end_reason IN ("
            "'start_rejected','not_permitted','grant_lost','config_mismatch','spawn_failed','login_required',"
            "'model_mismatch','timeout','output_invalid','evidence_unread','outcome_unknown','worker_error') "
            'ELSE end_reason IS NULL END',
            name='ck_review_attempt_reason',
        ),
        Index('uq_review_attempt_open', 'run_id', unique=True, postgresql_where=text("state IN ('waiting','running')")),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID]
    case_id: Mapped[UUID]
    round_id: Mapped[UUID]
    no: Mapped[int]
    requester_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    seal_hash: Mapped[bytes] = mapped_column(LargeBinary)
    state: Mapped[str] = mapped_column(Text)
    end_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewProfile(Base):
    __tablename__ = 'review_profile'

    review_attempt_id: Mapped[UUID] = mapped_column(ForeignKey('review_attempt.id'), primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    snapshot: Mapped[dict[str, object]] = mapped_column(JSONB)
    bound_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReviewResult(Base):
    __tablename__ = 'review_result'
    __table_args__ = (
        CheckConstraint(
            "result IN ('confirmed','insufficient_evidence','verdict_mismatch','missing_procedure')",
            name='ck_review_result',
        ),
        CheckConstraint("summary ~ '[^[:space:]]'", name='ck_review_result_summary'),
        CheckConstraint("jsonb_typeof(steps) = 'array'", name='ck_review_result_steps'),
        CheckConstraint("jsonb_typeof(proposal_outcomes) = 'array'", name='ck_review_result_outcomes'),
        CheckConstraint(
            '(suggested_cause IS NULL) = (cause_rationale IS NULL) '
            "AND (suggested_cause IS NULL OR suggested_cause IN ('tc_defect','tool_env','agent_run')) "
            "AND (cause_rationale IS NULL OR cause_rationale ~ '[^[:space:]]')",
            name='ck_review_result_cause',
        ),
    )

    review_attempt_id: Mapped[UUID] = mapped_column(ForeignKey('review_attempt.id'), primary_key=True)
    result: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    steps: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    suggested_cause: Mapped[str | None] = mapped_column(Text)
    cause_rationale: Mapped[str | None] = mapped_column(Text)
    proposal_outcomes: Mapped[list[dict[str, object]]] = mapped_column(JSONB)


class ReviewEvidence(Base):
    __tablename__ = 'review_evidence'
    __table_args__ = (
        ForeignKeyConstraint(['review_attempt_id', 'run_id'], ['review_attempt.id', 'review_attempt.run_id']),
        ForeignKeyConstraint(['evidence_id', 'run_id'], ['evidence.id', 'evidence.run_id']),
        CheckConstraint("read_source IN ('provider_event','tool_result')", name='ck_review_evidence_source'),
    )

    review_attempt_id: Mapped[UUID] = mapped_column(primary_key=True)
    evidence_id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID]
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    read_source: Mapped[str | None] = mapped_column(Text)
