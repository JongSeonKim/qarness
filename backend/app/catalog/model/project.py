from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from backend.common.model import MappedBase, TimeZone


class Project(MappedBase):
    __tablename__ = 'project'
    __table_args__ = (UniqueConstraint('project_key'),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    project_key: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    retired_at: Mapped[datetime | None] = mapped_column(TimeZone)
    sut_targets_version: Mapped[int] = mapped_column(server_default=text('0'))


class SutTarget(MappedBase):
    __tablename__ = 'sut_target'

    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'), primary_key=True)
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    url: Mapped[str] = mapped_column(Text)
    test_account_ref: Mapped[str | None] = mapped_column(Text)
