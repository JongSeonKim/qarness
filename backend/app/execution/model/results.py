from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, LargeBinary, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class ModelObservation(Base):
    """What one launch is known to have run with; the model is only what the CLI itself reported."""

    __tablename__ = 'model_observation'
    __table_args__ = (
        CheckConstraint(
            "(source = 'provider_event' AND observed_model IS NOT NULL) OR "
            "(source = 'unknown' AND observed_model IS NULL)",
            name='ck_model_observation_source',
        ),
    )
    launch_id: Mapped[UUID] = mapped_column(ForeignKey('launch.id'), primary_key=True)
    cli_version: Mapped[str | None] = mapped_column(Text)
    # The revision of the requested profile the PC says it applied.
    applied_revision: Mapped[int | None]
    observed_model: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)


class Artifact(Base):
    """A file the accepted end report of an assignment lists for one step."""

    __tablename__ = 'artifact'
    __table_args__ = (
        ForeignKeyConstraint(['job_id', 'assignment_no'], ['assignment.job_id', 'assignment.no']),
        CheckConstraint(
            "state IN ('declared','uploading','registered','quarantined','missing')", name='ck_artifact_state'
        ),
    )
    job_id: Mapped[UUID] = mapped_column(primary_key=True)
    assignment_no: Mapped[int] = mapped_column(primary_key=True)
    artifact_id: Mapped[str] = mapped_column(Text, primary_key=True)
    step_id: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)


class Seal(Base):
    """The files of one launch as they stood when its run ended. It never changes."""

    __tablename__ = 'seal'
    launch_id: Mapped[UUID] = mapped_column(ForeignKey('launch.id'), primary_key=True)
    manifest_hash: Mapped[bytes] = mapped_column(LargeBinary)
    items: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    sealed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
