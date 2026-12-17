from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class Project(Base):
    __tablename__ = 'project'
    __table_args__ = (CheckConstraint("project_key ~ '^[A-Z][A-Z0-9]{1,11}$'", name='ck_project_key'),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_key: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    sut_targets_version: Mapped[int] = mapped_column(server_default='0')
    last_tc_no: Mapped[int] = mapped_column(server_default='0')
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SutTarget(Base):
    __tablename__ = 'sut_target'
    __table_args__ = (
        CheckConstraint("name ~ '^[a-z][a-z0-9_]*$'", name='ck_sut_target_name'),
        CheckConstraint(
            "(kind = 'none' AND test_account_ref IS NULL AND test_account_name IS NULL) OR "
            "(kind IN ('account', 'api_key') AND test_account_ref IS NOT NULL AND test_account_name IS NOT NULL)",
            name='ck_sut_target_account',
        ),
    )

    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id'), primary_key=True)
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    url: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    test_account_ref: Mapped[UUID | None]
    test_account_name: Mapped[str | None] = mapped_column(Text)


class ProjectDeletion(Base):
    __tablename__ = 'project_deletion'

    project_id: Mapped[UUID] = mapped_column(primary_key=True)
    project_key: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    deleted_user_id: Mapped[UUID] = mapped_column(ForeignKey('account.id'))
    deleted_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    counts: Mapped[dict[str, int]] = mapped_column(JSONB)
    evidence_bytes: Mapped[int] = mapped_column(BigInteger)
