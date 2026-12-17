from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import CheckConstraint, DateTime, Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class ReleaseCheck(Base):
    __tablename__ = 'release_check'
    __table_args__ = (
        CheckConstraint(
            "kind IN ('legacy_cookie', 'author_credential', 'database_instance', 'evidence_bucket')",
            name='ck_release_check_kind',
        ),
    )

    request_id: Mapped[UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
