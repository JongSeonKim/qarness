from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import DateTime, ForeignKey, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class Tool(Base):
    __tablename__ = 'tool'
    __table_args__ = (UniqueConstraint('project_id', 'key'), UniqueConstraint('project_id', 'id'))

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'))
    key: Mapped[str] = mapped_column(Text)
    head_revision: Mapped[int]


class ToolRevision(Base):
    __tablename__ = 'tool_revision'

    tool_id: Mapped[UUID] = mapped_column(ForeignKey('tool.id'), primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    purpose: Mapped[str] = mapped_column(Text)
    requires_browser_session: Mapped[bool]
    body_markdown: Mapped[str] = mapped_column(Text)
    created_by: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
