from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from typing import Annotated
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from pydantic import Field, StringConstraints

from backend.app.console.schema import WireModel, WireOutput


class CurrentKey(WireModel):
    key_id: UUID


class KeyStatus(WireOutput):
    key_id: UUID
    issued_at: datetime


class Issued(KeyStatus):
    secret: Annotated[
        str, StringConstraints(min_length=48, max_length=48, pattern=r'^qwa_[A-HJ-NP-Za-km-z2-9_-]{44}$')
    ] = Field(repr=False, json_schema_extra={'readOnly': True})
