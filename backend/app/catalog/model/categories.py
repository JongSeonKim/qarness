from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class TcCategory(Base):
    __tablename__ = 'tc_category'
    __table_args__ = (
        UniqueConstraint('project_id', 'id'),
        CheckConstraint('char_length(name) BETWEEN 1 AND 50', name='ck_tc_category_name'),
        CheckConstraint("name_key <> ''", name='ck_tc_category_name_key'),
        Index(
            'uq_tc_category_active_name',
            'project_id',
            'name_key',
            unique=True,
            postgresql_where=text('deleted_at IS NULL'),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'))
    name: Mapped[str] = mapped_column(Text)
    name_key: Mapped[str] = mapped_column(Text)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TestCaseCategory(Base):
    __tablename__ = 'tc_revision_category'
    __table_args__ = (
        ForeignKeyConstraint(['tc_id', 'revision'], ['tc_revision.tc_id', 'tc_revision.revision']),
        ForeignKeyConstraint(['project_id', 'tc_id'], ['tc.project_id', 'tc.id']),
        ForeignKeyConstraint(['project_id', 'category_id'], ['tc_category.project_id', 'tc_category.id']),
        CheckConstraint('char_length(category_name_at_save) BETWEEN 1 AND 50', name='ck_tc_revision_category_name'),
        Index('ix_tc_revision_category_usage', 'project_id', 'category_id', 'tc_id', 'revision'),
    )

    project_id: Mapped[UUID]
    tc_id: Mapped[UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[UUID] = mapped_column(primary_key=True)
    category_name_at_save: Mapped[str] = mapped_column(Text)
