from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class WorkloadHead(Base):
    """The personal sequence numbers at which a person's work list last changed."""

    __tablename__ = 'workload_head'
    __table_args__ = (CheckConstraint('version >= 0 AND order_revision >= 0', name='ck_workload_head'),)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), primary_key=True)
    version: Mapped[int] = mapped_column(BigInteger, server_default='0')
    order_revision: Mapped[int] = mapped_column(BigInteger, server_default='0')
