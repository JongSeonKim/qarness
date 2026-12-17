from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Text, UniqueConstraint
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


class TestCase(Base):
    __tablename__ = 'tc'
    __table_args__ = (UniqueConstraint('project_id', 'key'), UniqueConstraint('project_id', 'id'))

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'))
    key: Mapped[str] = mapped_column(Text)
    head_revision: Mapped[int]
    last_step_no: Mapped[int]


class TestCaseRevision(Base):
    __tablename__ = 'tc_revision'

    tc_id: Mapped[UUID] = mapped_column(ForeignKey('tc.id'), primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    outline_markdown: Mapped[str] = mapped_column(Text)
    exclusive_run: Mapped[bool]
    created_by: Mapped[UUID] = mapped_column(ForeignKey('account.id'))


class TestCaseStep(Base):
    __tablename__ = 'tc_revision_step'
    __table_args__ = (
        ForeignKeyConstraint(['tc_id', 'revision'], ['tc_revision.tc_id', 'tc_revision.revision']),
        UniqueConstraint('tc_id', 'revision', 'step_no'),
        CheckConstraint('position > 0 AND step_no > 0', name='ck_tc_revision_step_position'),
    )

    tc_id: Mapped[UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    step_no: Mapped[int]
    title: Mapped[str] = mapped_column(Text)
    body_markdown: Mapped[str] = mapped_column(Text)


class TestCaseTool(Base):
    __tablename__ = 'tc_revision_tool'
    __table_args__ = (
        ForeignKeyConstraint(['tool_id', 'tool_revision'], ['tool_revision.tool_id', 'tool_revision.revision']),
        ForeignKeyConstraint(['tc_id', 'revision'], ['tc_revision.tc_id', 'tc_revision.revision']),
        ForeignKeyConstraint(['project_id', 'tc_id'], ['tc.project_id', 'tc.id']),
        ForeignKeyConstraint(['project_id', 'tool_id'], ['tool.project_id', 'tool.id']),
    )

    tc_id: Mapped[UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    tool_id: Mapped[UUID] = mapped_column(primary_key=True)
    tool_revision: Mapped[int]
    project_id: Mapped[UUID]
