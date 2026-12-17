from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

AUTHOR_KEY_PREFIX = 'qwa_'
AUTHOR_KEY_RANDOM_LENGTH = 44


@dataclass(frozen=True, slots=True)
class KeyStatus:
    key_id: UUID
    issued_at: datetime


@dataclass(frozen=True, slots=True)
class Issued(KeyStatus):
    secret: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class AuthorIdentity:
    owner_id: UUID
    account_id: UUID
    key_id: UUID


@dataclass(frozen=True, slots=True)
class AuthorActor:
    identity: AuthorIdentity
    role: str
