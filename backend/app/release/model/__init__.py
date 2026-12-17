from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class ReleaseCheck(Base):
    __tablename__ = 'release_check'
    __table_args__ = (
        CheckConstraint(
            "kind IN ('legacy_cookie', 'author_credential', 'database_instance', 'evidence_bucket')",
            name='ck_release_check_kind',
        ),
        CheckConstraint(
            "(kind, target) IN (('legacy_cookie', 'web_session'), ('author_credential', 'author_api'), "
            "('database_instance', 'controller_db'), ('evidence_bucket', 'evidence_store'))",
            name='ck_release_check_target',
        ),
        CheckConstraint(
            "(phase = 'first' AND count IS NOT NULL AND count = 1) OR "
            "(phase = 'repeat' AND count IS NOT NULL AND count > 0) OR (phase = 'suppressed' AND count IS NULL)",
            name='ck_release_check_phase_count',
        ),
        CheckConstraint(
            'window_end > window_start AND MOD(EXTRACT(EPOCH FROM window_start), 60) = 0 '
            'AND MOD(EXTRACT(EPOCH FROM window_end), 60) = 0 '
            "AND (phase = 'suppressed' OR window_end = window_start + INTERVAL '60 seconds')",
            name='ck_release_check_window',
        ),
    )

    request_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    target: Mapped[str] = mapped_column(Text, primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    phase: Mapped[str] = mapped_column(Text, primary_key=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    count: Mapped[int | None] = mapped_column(BigInteger)
