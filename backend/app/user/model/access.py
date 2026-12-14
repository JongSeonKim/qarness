from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, LargeBinary, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.common.model import MappedBase, TimeZone


class AccountProject(MappedBase):
    __tablename__ = 'account_project'

    account_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'), primary_key=True)


class Invite(MappedBase):
    __tablename__ = 'invite'
    __table_args__ = (UniqueConstraint('digest'),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    email_norm: Mapped[str] = mapped_column(Text)
    digest: Mapped[bytes] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime] = mapped_column(TimeZone)
    consumed_at: Mapped[datetime | None] = mapped_column(TimeZone)
    revoked_at: Mapped[datetime | None] = mapped_column(TimeZone)


class InviteProject(MappedBase):
    __tablename__ = 'invite_project'

    invite_id: Mapped[UUID] = mapped_column(ForeignKey('invite.id', ondelete='CASCADE'), primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'), primary_key=True)
