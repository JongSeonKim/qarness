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


class Snapshot(Base):
    __tablename__ = 'snapshot'
    __table_args__ = (CheckConstraint('octet_length(digest) = 32', name='ck_snapshot_digest'),)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    case_id: Mapped[UUID] = mapped_column(ForeignKey('round_case.id'), unique=True)
    tc_revision: Mapped[int]
    case_key: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    overview: Mapped[str] = mapped_column(Text)
    steps: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    tools: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    exclusive_run: Mapped[bool]
    digest: Mapped[bytes] = mapped_column(LargeBinary)


class Run(Base):
    __tablename__ = 'run'
    __table_args__ = (
        UniqueConstraint('case_id', 'attempt'),
        UniqueConstraint('id', 'case_id', name='uq_run_case'),
        CheckConstraint('attempt > 0 AND version > 0', name='ck_run_numbers'),
        CheckConstraint("run_tag ~ '^[a-z0-9]{8}$'", name='ck_run_tag'),
        CheckConstraint("status IN ('waiting','running','recorded','aborted')", name='ck_run_status'),
        CheckConstraint("verdict IN ('PASS','FAIL','BLOCKED','INCONCLUSIVE')", name='ck_run_verdict'),
        Index('uq_run_open', 'case_id', unique=True, postgresql_where=text("status IN ('waiting','running')")),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    case_id: Mapped[UUID] = mapped_column(ForeignKey('round_case.id'))
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey('snapshot.id'))
    attempt: Mapped[int]
    run_tag: Mapped[str] = mapped_column(Text, unique=True)
    requester_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    status: Mapped[str] = mapped_column(Text)
    version: Mapped[int]
    verdict: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Closure(Base):
    __tablename__ = 'closure'
    __table_args__ = (
        CheckConstraint(
            "cause IN ('start_rejected','not_permitted','grant_lost','config_mismatch','spawn_failed',"
            "'login_required','model_mismatch','timeout','output_invalid','outcome_unknown','worker_error',"
            "'human_stop','waiting_cancelled','device_replaced','cleanup')",
            name='ck_closure_cause',
        ),
        CheckConstraint('preserved_count >= 0', name='ck_closure_preserved_count'),
        CheckConstraint(
            "(cause = 'cleanup') = (preserved_count IS NOT NULL) AND (cause = 'cleanup' OR retry_open_at IS NULL)",
            name='ck_closure_cleanup',
        ),
    )
    run_id: Mapped[UUID] = mapped_column(ForeignKey('run.id'), primary_key=True)
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey('account.id'))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cause: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    preserved_count: Mapped[int | None]
    retry_open_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Stop(Base):
    __tablename__ = 'stop'
    __table_args__ = (CheckConstraint("reason ~ '[^[:space:]]'", name='ck_stop_reason'),)
    run_id: Mapped[UUID] = mapped_column(ForeignKey('run.id'), primary_key=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    reason: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunStep(Base):
    __tablename__ = 'run_step'
    run_id: Mapped[UUID] = mapped_column(ForeignKey('run.id'), primary_key=True)
    step_id: Mapped[str] = mapped_column(Text, primary_key=True)
    result: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    criteria_version: Mapped[int]


class RunProfile(Base):
    __tablename__ = 'run_profile'
    __table_args__ = (
        CheckConstraint("role IN ('tc','review')", name='ck_run_profile_role'),
        CheckConstraint("role <> 'tc' OR snapshot IS NOT NULL", name='ck_run_profile_tc'),
    )
    run_id: Mapped[UUID] = mapped_column(ForeignKey('run.id'), primary_key=True)
    role: Mapped[str] = mapped_column(Text, primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    snapshot: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))


class Job(Base):
    __tablename__ = 'job'
    __table_args__ = (
        ForeignKeyConstraint(['review_attempt_id', 'run_id'], ['review_attempt.id', 'review_attempt.run_id']),
        UniqueConstraint('owner_id', 'queue_no'),
        CheckConstraint("role IN ('tc','review')", name='ck_job_role'),
        CheckConstraint("(role = 'review') = (review_attempt_id IS NOT NULL)", name='ck_job_review'),
        CheckConstraint(
            "(spec IS NULL) = (spec_fingerprint IS NULL) AND (role = 'review' OR spec IS NOT NULL)",
            name='ck_job_spec',
        ),
        Index('uq_job_tc', 'run_id', unique=True, postgresql_where=text("role = 'tc'")),
        CheckConstraint("spec_fingerprint ~ '^[0-9a-f]{64}$'", name='ck_job_fingerprint'),
        CheckConstraint(
            "wait_reason IN ('person_limit','exclusive','slot','connection','login','cleanup','not_ready',"
            "'isolation_not_ready','isolation_unknown','profile_required','provider_disabled',"
            "'provider_not_installed','role_unsupported','model_unavailable','effort_unsupported')",
            name='ck_job_wait_reason',
        ),
        Index('ix_job_owner', 'owner_id', 'state', 'queue_no'),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey('run.id'))
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    role: Mapped[str] = mapped_column(Text)
    review_attempt_id: Mapped[UUID | None] = mapped_column(unique=True)
    spec: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    spec_fingerprint: Mapped[str | None] = mapped_column(Text)
    queue_no: Mapped[int]
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(Text)
    wait_reason: Mapped[str | None] = mapped_column(Text)
