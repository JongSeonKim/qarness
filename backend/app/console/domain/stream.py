import json

from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

REPLAY_MAX = 256
_SEQ_LIMIT = 2**63

type ScopeName = Literal['project', 'self']
type Resume = Literal['continue', 'replay', 'gap', 'expired', 'invalid_cursor']


@dataclass(frozen=True, slots=True)
class Cursor:
    user_id: UUID
    project_id: UUID | None
    project_seq: int
    self_seq: int

    def seq_of(self, scope: ScopeName) -> int:
        return self.project_seq if scope == 'project' else self.self_seq


def encode(cursor: Cursor) -> str:
    values = [
        cursor.user_id.hex,
        cursor.project_id.hex if cursor.project_id else None,
        cursor.project_seq,
        cursor.self_seq,
    ]
    return urlsafe_b64encode(json.dumps(values, separators=(',', ':')).encode()).decode().rstrip('=')


def decode(text: str) -> Cursor | None:
    try:
        user, project, project_seq, self_seq = json.loads(urlsafe_b64decode(text + '=' * (-len(text) % 4)))
        if any(type(seq) is not int or not 0 <= seq < _SEQ_LIMIT for seq in (project_seq, self_seq)):
            return None
        return Cursor(UUID(hex=user), None if project is None else UUID(hex=project), project_seq, self_seq)
    except ValueError, TypeError, AttributeError:
        return None


def resume(*, matches: bool, after: int, oldest: int | None, head: int) -> Resume:
    if not matches:
        return 'invalid_cursor'
    if after > head:
        return 'gap'
    if after == head:
        return 'continue'
    if oldest is None or oldest > after + 1:
        return 'expired'
    return 'gap' if head - after > REPLAY_MAX else 'replay'
