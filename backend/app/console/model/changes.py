from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKeyConstraint, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class StreamHead(Base):
    __tablename__ = 'stream_head'
    __table_args__ = (CheckConstraint("scope IN ('project','self') AND seq >= 0", name='ck_stream_scope'),)
    scope: Mapped[str] = mapped_column(Text, primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, server_default='0')


class Change(Base):
    __tablename__ = 'change'
    __table_args__ = (
        ForeignKeyConstraint(['scope', 'id'], ['stream_head.scope', 'stream_head.id']),
        Index('ix_change_at', 'at'),
        CheckConstraint(
            "(type IN ('daemon.readiness_changed', 'daemon.profiles_changed')) = (generation IS NOT NULL)",
            name='ck_change_generation_kind',
        ),
        CheckConstraint('generation >= 1', name='ck_change_generation'),
        CheckConstraint("(type = 'workload.changed') = (impact IS NOT NULL)", name='ck_change_impact_kind'),
        CheckConstraint("impact IN ('summary', 'detail')", name='ck_change_impact'),
    )
    scope: Mapped[str] = mapped_column(Text, primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    type: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[UUID]
    version: Mapped[int] = mapped_column(BigInteger)
    generation: Mapped[int | None] = mapped_column(Integer)
    impact: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
