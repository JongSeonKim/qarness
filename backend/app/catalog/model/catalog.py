"""프로젝트 카탈로그의 현재 위치와 불변 리비전."""

from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.common.model import MappedBase


class Tc(MappedBase):
    __tablename__ = 'tc'
    __table_args__ = (
        UniqueConstraint('project_id', 'key'),
        ForeignKeyConstraint(
            ['id', 'head_revision'],
            ['tc_revision.tc_id', 'tc_revision.revision'],
            deferrable=True,
            initially='DEFERRED',
            use_alter=True,
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'))
    key: Mapped[str] = mapped_column(Text)
    head_revision: Mapped[int]
    last_step_no: Mapped[int] = mapped_column(server_default=text('0'))


class TcRevision(MappedBase):
    __tablename__ = 'tc_revision'

    tc_id: Mapped[UUID] = mapped_column(ForeignKey('tc.id'), primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    body: Mapped[dict[str, Any]] = mapped_column(JSONB)


class TcRevisionStep(MappedBase):
    __tablename__ = 'tc_revision_step'
    __table_args__ = (
        ForeignKeyConstraint(['tc_id', 'revision'], ['tc_revision.tc_id', 'tc_revision.revision']),
        UniqueConstraint('tc_id', 'revision', 'position'),
    )

    tc_id: Mapped[UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    step_no: Mapped[int] = mapped_column(primary_key=True)
    position: Mapped[int]
    body: Mapped[dict[str, Any]] = mapped_column(JSONB)


class Tool(MappedBase):
    __tablename__ = 'tool'
    __table_args__ = (
        UniqueConstraint('project_id', 'key'),
        ForeignKeyConstraint(
            ['id', 'head_revision'],
            ['tool_revision.tool_id', 'tool_revision.revision'],
            deferrable=True,
            initially='DEFERRED',
            use_alter=True,
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'))
    key: Mapped[str] = mapped_column(Text)
    head_revision: Mapped[int]


class ToolRevision(MappedBase):
    __tablename__ = 'tool_revision'

    tool_id: Mapped[UUID] = mapped_column(ForeignKey('tool.id'), primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    body: Mapped[dict[str, Any]] = mapped_column(JSONB)


class TcRevisionTool(MappedBase):
    __tablename__ = 'tc_revision_tool'
    __table_args__ = (
        ForeignKeyConstraint(['tc_id', 'revision'], ['tc_revision.tc_id', 'tc_revision.revision']),
        ForeignKeyConstraint(['tool_id', 'tool_revision'], ['tool_revision.tool_id', 'tool_revision.revision']),
    )

    tc_id: Mapped[UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    tool_id: Mapped[UUID] = mapped_column(primary_key=True)
    tool_revision: Mapped[int] = mapped_column(primary_key=True)
