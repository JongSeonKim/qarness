from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class InboxItem(Base):
    """One thing delivered to one recipient, open until it is resolved or withdrawn."""

    __tablename__ = 'inbox_item'
    __table_args__ = (
        ForeignKeyConstraint(['project_id', 'round_id'], ['qa_round.project_id', 'qa_round.id']),
        CheckConstraint(
            "kind IN ('judgment', 'proposal', 'execution_failed', 'review_failed', 'wait_stalled', 'notice')",
            name='ck_inbox_item_kind',
        ),
        # Only a notice names its round and run itself; the other kinds find their target through the subject.
        CheckConstraint(
            "CASE WHEN kind = 'notice' THEN notice_code IS NOT NULL AND round_id IS NOT NULL "
            'ELSE num_nonnulls(notice_code, round_id, run_id) = 0 END',
            name='ck_inbox_item_target',
        ),
        CheckConstraint("notice_code ~ '^[a-z][a-z0-9_]{0,63}$'", name='ck_inbox_item_notice_code'),
        CheckConstraint(
            "CASE WHEN kind = 'notice' THEN grade IN ('warning', 'info') ELSE grade = 'action_required' END",
            name='ck_inbox_item_grade',
        ),
        Index(
            'uq_inbox_item_open',
            'recipient_id',
            'project_id',
            'kind',
            'subject_id',
            unique=True,
            postgresql_where=text('resolved_at IS NULL AND withdrawn_at IS NULL'),
        ),
        Index('ix_inbox_item_listing', 'project_id', 'recipient_id', 'updated_at', 'id'),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'))
    recipient_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    kind: Mapped[str] = mapped_column(Text)
    subject_id: Mapped[UUID]
    notice_code: Mapped[str | None] = mapped_column(Text)
    round_id: Mapped[UUID | None]
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey('run.id'))
    grade: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InboxState(Base):
    """What the recipient did with an item."""

    __tablename__ = 'inbox_state'
    item_id: Mapped[UUID] = mapped_column(ForeignKey('inbox_item.id'), primary_key=True)
    recipient_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'), primary_key=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snoozed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
