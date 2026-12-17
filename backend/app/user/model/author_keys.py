from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, LargeBinary, text
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class AuthorKey(Base):
    __tablename__ = 'author_key'
    __table_args__ = (
        CheckConstraint('octet_length(digest) = 32', name='ck_author_key_digest_length'),
        Index('uq_author_key_active_account', 'account_id', unique=True, postgresql_where=text('revoked_at IS NULL')),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    account_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'))
    digest: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
