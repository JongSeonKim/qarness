from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class Round(Base):
    __tablename__ = 'qa_round'
    __table_args__ = (
        UniqueConstraint('project_id', 'no'),
        UniqueConstraint('project_id', 'id'),
        CheckConstraint('no > 0 AND version > 0 AND assignee_version > 0', name='ck_round_numbers'),
        CheckConstraint(
            "sut_version ~ '[^[:space:]]' AND jsonb_typeof(sut_urls)='object' AND sut_urls <> '{}'::jsonb",
            name='ck_round_sut',
        ),
        CheckConstraint("status IN ('in_progress','finalized')", name='ck_round_status'),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'))
    no: Mapped[int]
    name: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version: Mapped[int]
    assignee_version: Mapped[int]
    sut_urls: Mapped[dict[str, str]] = mapped_column(JSONB)
    account_snapshot_ref: Mapped[dict[str, str]] = mapped_column(JSONB)
    sut_version: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)


class RoundCase(Base):
    __tablename__ = 'round_case'
    __table_args__ = (
        UniqueConstraint('round_id', 'tc_id'),
        ForeignKeyConstraint(['project_id', 'round_id'], ['qa_round.project_id', 'qa_round.id']),
        ForeignKeyConstraint(['project_id', 'tc_id'], ['tc.project_id', 'tc.id']),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID]
    round_id: Mapped[UUID]
    tc_id: Mapped[UUID]


class RoundAssignee(Base):
    __tablename__ = 'round_assignee'
    __table_args__ = (Index('ix_round_assignee_user', 'user_id', 'round_id'),)
    round_id: Mapped[UUID] = mapped_column(ForeignKey('qa_round.id'), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'), primary_key=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    assigned_by: Mapped[UUID] = mapped_column(ForeignKey('account.id'))


class RoundProfile(Base):
    """A person's own choice for a round; a null reference asks for the built-in default of that role."""

    __tablename__ = 'round_profile'
    __table_args__ = (
        CheckConstraint("role IN ('tc','review')", name='ck_round_profile_role'),
        CheckConstraint('(profile_id IS NULL) = (revision IS NULL) AND revision >= 1', name='ck_round_profile_ref'),
    )
    round_id: Mapped[UUID] = mapped_column(ForeignKey('qa_round.id'), primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'), primary_key=True)
    role: Mapped[str] = mapped_column(Text, primary_key=True)
    profile_id: Mapped[UUID | None] = mapped_column(ForeignKey('agent_profile.id'))
    revision: Mapped[int | None]
