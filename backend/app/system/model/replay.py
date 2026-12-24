from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import (
    CheckConstraint,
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


class RequestReplay(Base):
    __tablename__ = 'request_replay'
    __table_args__ = (
        Index('uq_round_replay', 'owner_id', 'key_digest', unique=True, postgresql_where=text('round_id IS NOT NULL')),
        Index(
            'uq_settings_replay',
            'owner_id',
            'key_digest',
            unique=True,
            postgresql_where=text('proposal_id IS NULL AND round_id IS NULL'),
        ),
        CheckConstraint(
            '(proposal_id IS NOT NULL AND round_id IS NULL AND result IS NULL) OR '
            "(proposal_id IS NULL AND jsonb_typeof(result) = 'object' AND result IS NOT NULL)",
            name='ck_replay_result',
        ),
        CheckConstraint('octet_length(key_digest) = 32 AND octet_length(body_digest) = 32', name='ck_replay_digests'),
    )

    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'), primary_key=True)
    operation: Mapped[str] = mapped_column(Text, primary_key=True)
    key_digest: Mapped[bytes] = mapped_column(LargeBinary(32), primary_key=True)
    body_digest: Mapped[bytes] = mapped_column(LargeBinary(32))
    proposal_id: Mapped[UUID | None] = mapped_column(ForeignKey('proposal.id', ondelete='CASCADE'))
    round_id: Mapped[UUID | None] = mapped_column(ForeignKey('qa_round.id'))
    result: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))


class RequestItem(Base):
    """One item of a batch request and how far it got."""

    __tablename__ = 'request_item'
    __table_args__ = (
        UniqueConstraint('owner_id', 'operation', 'item_key'),
        ForeignKeyConstraint(
            ['owner_id', 'operation', 'key_digest'],
            ['request_replay.owner_id', 'request_replay.operation', 'request_replay.key_digest'],
            ondelete='CASCADE',
        ),
        CheckConstraint('octet_length(hash) = 32', name='ck_request_item_hash'),
        Index('ix_request_item_parent', 'owner_id', 'operation', 'key_digest'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID]
    operation: Mapped[str] = mapped_column(Text)
    key_digest: Mapped[bytes] = mapped_column(LargeBinary(32))
    item_key: Mapped[UUID]
    tc_id: Mapped[UUID]
    position: Mapped[int]
    hash: Mapped[bytes] = mapped_column(LargeBinary)
    result: Mapped[dict[str, object]] = mapped_column(JSONB)
