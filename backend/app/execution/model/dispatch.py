from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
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


class Assignment(Base):
    __tablename__ = 'assignment'
    __table_args__ = (
        CheckConstraint('no > 0 AND generation > 0', name='ck_assignment_numbers'),
        CheckConstraint(
            '(start_decision IS NULL AND start_request_id IS NULL AND start_reason IS NULL) OR '
            "(start_request_id IS NOT NULL AND start_decision = 'granted' AND start_reason IS NULL) OR "
            "(start_request_id IS NOT NULL AND start_decision = 'denied' AND start_reason IS NOT NULL)",
            name='ck_assignment_start',
        ),
        CheckConstraint("closed_by IS NULL OR closed_by IN ('result','server')", name='ck_assignment_closed_by'),
        Index('uq_assignment_open', 'job_id', unique=True, postgresql_where=text('closed_at IS NULL')),
    )
    job_id: Mapped[UUID] = mapped_column(ForeignKey('job.id'), primary_key=True)
    no: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(Text)
    generation: Mapped[int]
    device_name: Mapped[str] = mapped_column(Text)
    os: Mapped[str] = mapped_column(Text)
    arch: Mapped[str] = mapped_column(Text)
    profile_id: Mapped[UUID]
    revision: Mapped[int]
    provider: Mapped[str] = mapped_column(Text)
    requested_model: Mapped[str] = mapped_column(Text)
    reasoning_effort: Mapped[str | None] = mapped_column(Text)
    start_request_id: Mapped[str | None] = mapped_column(Text)
    start_decision: Mapped[str | None] = mapped_column(Text)
    start_reason: Mapped[str | None] = mapped_column(Text)
    # Equal sequence numbers can carry different progress. Only a matching digest is a replay.
    last_seq: Mapped[int | None] = mapped_column(BigInteger)
    last_progress_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    daemon_state: Mapped[str | None] = mapped_column(Text)
    wait_reason: Mapped[str | None] = mapped_column(Text)
    # Keep the result digest after closure so a lost response can be replayed without accepting a new result.
    result_seq: Mapped[int | None] = mapped_column(BigInteger)
    result_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    result: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    result_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[str | None] = mapped_column(Text)


class Occupancy(Base):
    __tablename__ = 'occupancy'
    __table_args__ = (
        ForeignKeyConstraint(['job_id', 'assignment_no'], ['assignment.job_id', 'assignment.no']),
        Index('ix_occupancy_held', 'owner_id', postgresql_where=text('released_at IS NULL')),
    )
    job_id: Mapped[UUID] = mapped_column(primary_key=True)
    assignment_no: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    exclusive: Mapped[bool]
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Launch(Base):
    __tablename__ = 'launch'
    __table_args__ = (
        ForeignKeyConstraint(['job_id', 'assignment_no'], ['assignment.job_id', 'assignment.no']),
        UniqueConstraint('job_id'),
        CheckConstraint("exit_state IS NULL OR exit_state IN ('confirmed','unconfirmed')", name='ck_launch_exit_state'),
        CheckConstraint(
            '(exit_state IS NULL AND exit_confirmed_at IS NULL) OR '
            "(exit_state IS NOT NULL AND exit_state = 'unconfirmed' AND exit_confirmed_at IS NULL) OR "
            "(exit_state IS NOT NULL AND exit_state = 'confirmed' AND exit_confirmed_at IS NOT NULL)",
            name='ck_launch_exit',
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    job_id: Mapped[UUID]
    assignment_no: Mapped[int]
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cli_version: Mapped[str | None] = mapped_column(Text)
    exit_state: Mapped[str | None] = mapped_column(Text)
    exit_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DispatchTurn(Base):
    __tablename__ = 'dispatch_turn'
    __table_args__ = (CheckConstraint("role IN ('tc','review')", name='ck_dispatch_turn_role'),)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'), primary_key=True)
    role: Mapped[str] = mapped_column(Text)
