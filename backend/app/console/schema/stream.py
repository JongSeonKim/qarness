from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from backend.app.console.schema.timestamps import UtcOutput
from backend.common.schema import WireModel, WireOutput

CursorText = Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]{1,1024}$')]


class StreamQuery(WireModel):
    project_id: UUID | None = None
    after: CursorText | None = None


class Change(WireOutput):
    """One row of the change record; a column without a value is left out."""

    scope: Literal['project', 'self']
    seq: int
    type: str
    entity_id: UUID
    version: int
    recorded_at: UtcOutput
    project_id: UUID | None = None
    generation: int | None = None
    impact: Literal['summary', 'detail'] | None = None


class Ping(WireOutput):
    server_time: UtcOutput


type ResetReason = Literal['gap', 'expired', 'scope_changed', 'invalid_cursor']


class Reset(WireOutput):
    reason: ResetReason


@dataclass(frozen=True, slots=True)
class Message:
    """One server-sent event; only a change carries the cursor to continue from."""

    event: Literal['change', 'heartbeat', 'reset']
    data: Change | Ping | Reset
    id: str | None = None

    def encode(self) -> bytes:
        lines = [f'event: {self.event}']
        if self.id:
            lines.append(f'id: {self.id}')
        lines.append(f'data: {self.data.model_dump_json(by_alias=True, exclude_none=True)}')
        return ('\n'.join(lines) + '\n\n').encode()
