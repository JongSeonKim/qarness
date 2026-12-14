from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, Index, LargeBinary, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from backend.common.model import MappedBase, TimeZone


class Account(MappedBase):
    """사람(`human`), 대몬, 작성 Agent 계정. 사람만 이메일과 암호를 갖고, 나머지는 소유자 사람에 속한다."""

    __tablename__ = 'account'
    __table_args__ = (
        UniqueConstraint('email_norm', name='uq_account_email_norm'),
        UniqueConstraint('owner_id', 'kind', name='uq_account_owner_id_kind'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    kind: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[UUID | None] = mapped_column(ForeignKey('account.id'))
    email_norm: Mapped[str | None] = mapped_column(Text)
    password_hash: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    session_epoch: Mapped[int] = mapped_column(server_default=text('0'))
    created_at: Mapped[datetime] = mapped_column(TimeZone, server_default=func.now())


class WebSession(MappedBase):
    """사람의 웹 세션. 갱신 비밀은 SHA-256 digest로만 저장한다."""

    __tablename__ = 'session'
    __table_args__ = (
        UniqueConstraint('digest', name='uq_session_digest'),
        Index('ix_session_account_id', 'account_id'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    account_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'))
    digest: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(TimeZone, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(TimeZone)
    revoked_at: Mapped[datetime | None] = mapped_column(TimeZone)
