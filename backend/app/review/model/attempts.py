from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, LargeBinary, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class ReviewAttempt(Base):
    """One review of a recorded run, against the evidence sealed with its verdict."""

    __tablename__ = 'review_attempt'
    __table_args__ = (
        CheckConstraint("state IN ('waiting','running','completed','failed','ended')", name='ck_review_attempt_state'),
        CheckConstraint(
            "(end_reason IS NOT NULL) = (state IN ('failed','ended')) "
            "AND (ended_at IS NOT NULL) = (state IN ('completed','failed','ended'))",
            name='ck_review_attempt_end',
        ),
        Index('uq_review_attempt_initial', 'run_id', unique=True, postgresql_where=text('initial')),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey('run.id'))
    requester_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    seal_hash: Mapped[bytes] = mapped_column(LargeBinary)
    # Whether it is the review every verdict brings, as opposed to one a person asked for.
    initial: Mapped[bool]
    state: Mapped[str] = mapped_column(Text)
    end_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
