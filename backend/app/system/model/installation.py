from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import] - inferred ORM types need runtime lookup

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class Installation(Base):
    __tablename__ = 'installation'
    __table_args__ = (CheckConstraint('singleton', name='ck_installation_singleton'),)

    singleton: Mapped[bool] = mapped_column(Boolean, primary_key=True)
    instance_id: Mapped[str] = mapped_column(Text)


class Audit(Base):
    __tablename__ = 'audit'
    __table_args__ = (
        Index(
            'uq_audit_install_guide_request',
            'event',
            'request_id',
            unique=True,
            postgresql_where=text("event = 'install_guide_url_changed'"),
        ),
        Index('ix_audit_at_id', 'at', 'id'),
        Index('ix_audit_request_at_id', 'request_id', 'at', 'id'),
        Index('ix_audit_project_at_id', 'project_id', 'at', 'id'),
        Index('ix_audit_actor_at_id', 'actor_id', 'at', 'id'),
        Index('ix_audit_subject_at_id', 'subject_type', 'subject_id', 'at', 'id'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    actor_id: Mapped[UUID | None]
    event: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    subject_type: Mapped[str | None] = mapped_column(Text)
    subject_id: Mapped[UUID | None]
    project_id: Mapped[UUID | None]
    request_id: Mapped[UUID]
    outcome: Mapped[str] = mapped_column(Text)
    reason_code: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    details: Mapped[dict[str, object]] = mapped_column('metadata', JSONB, server_default='{}')
