from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, LargeBinary, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class Proposal(Base):
    __tablename__ = 'proposal'
    __table_args__ = (
        UniqueConstraint('project_id', 'proposal_key'),
        CheckConstraint("entity IN ('tc', 'tool')", name='ck_proposal_entity'),
        CheckConstraint("state IN ('pending', 'approved', 'rejected')", name='ck_proposal_state'),
        CheckConstraint(
            "(operation = 'create' AND target_id IS NULL AND target_key IS NULL AND base_revision IS NULL) OR "
            "(operation = 'update' AND target_id IS NOT NULL AND target_key IS NOT NULL "
            'AND base_revision IS NOT NULL AND base_revision >= 1)',
            name='ck_proposal_target',
        ),
        CheckConstraint(
            "(submitter_kind = 'author_agent' AND origin_round_id IS NULL) OR "
            "(submitter_kind = 'review_agent' AND origin_round_id IS NOT NULL)",
            name='ck_proposal_origin',
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id', ondelete='CASCADE'))
    proposal_key: Mapped[str] = mapped_column(Text)
    author_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    submitter_kind: Mapped[str] = mapped_column(Text)
    origin_round_id: Mapped[UUID | None]
    entity: Mapped[str] = mapped_column(Text)
    operation: Mapped[str] = mapped_column(Text)
    target_id: Mapped[UUID | None]
    target_key: Mapped[str | None] = mapped_column(Text)
    base_revision: Mapped[int | None]
    replacement: Mapped[dict[str, object]] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(Text)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(Text)


class RequestReplay(Base):
    __tablename__ = 'request_replay'
    __table_args__ = (
        CheckConstraint('octet_length(key_digest) = 32 AND octet_length(body_digest) = 32', name='ck_replay_digests'),
    )

    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'), primary_key=True)
    operation: Mapped[str] = mapped_column(Text, primary_key=True)
    key_digest: Mapped[bytes] = mapped_column(LargeBinary(32), primary_key=True)
    body_digest: Mapped[bytes] = mapped_column(LargeBinary(32))
    proposal_id: Mapped[UUID] = mapped_column(ForeignKey('proposal.id', ondelete='CASCADE'))


class ProposalDecision(Base):
    __tablename__ = 'proposal_decision'
    __table_args__ = (
        CheckConstraint(
            '(rejection_reason IS NULL AND applied_id IS NOT NULL AND applied_key IS NOT NULL '
            'AND applied_revision IS NOT NULL AND applied_revision >= 1) OR '
            '(rejection_reason IS NOT NULL AND char_length(rejection_reason) BETWEEN 1 AND 1000 '
            'AND applied_id IS NULL AND applied_key IS NULL AND applied_revision IS NULL)',
            name='ck_proposal_decision_result',
        ),
    )

    proposal_id: Mapped[UUID] = mapped_column(ForeignKey('proposal.id', ondelete='CASCADE'), primary_key=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    applied_id: Mapped[UUID | None]
    applied_key: Mapped[str | None] = mapped_column(Text)
    applied_revision: Mapped[int | None]
