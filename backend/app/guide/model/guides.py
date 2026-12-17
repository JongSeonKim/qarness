from sqlalchemy import Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class Guide(Base):
    __tablename__ = 'guide'

    role: Mapped[str] = mapped_column(Text, primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    body_hash: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)


class EvidenceRule(Base):
    __tablename__ = 'evidence_rule'

    revision: Mapped[int] = mapped_column(primary_key=True)
    body_hash: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
