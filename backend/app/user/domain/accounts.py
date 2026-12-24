import string
import unicodedata

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from email_validator import validate_email

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

type WebRole = Literal['admin', 'user']


@dataclass(frozen=True, slots=True)
class AccountIdentity:
    id: UUID
    email: str
    epoch: int


@dataclass(frozen=True, slots=True)
class AccountSummary:
    id: UUID
    email_norm: str | None
    status: str | None
    session_epoch: int
    must_change_password: bool
    temporary_password_expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class AccountState(AccountSummary):
    password_hash: str | None = field(repr=False)
    temporary_password_used_at: datetime | None


@dataclass(frozen=True, slots=True)
class ProfileRecord:
    profile_id: UUID
    kind: Literal['tc_default', 'review_default', 'custom']
    name: str
    revision: int
    provider: str | None
    model: str | None
    effort: str | None
    memo: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class SessionIdentity:
    account_id: UUID
    session_id: UUID


@dataclass(frozen=True, slots=True)
class SessionState:
    id: UUID
    expires_at: datetime
    scope: str


QA_PERMISSIONS = frozenset({'console.qa.read', 'console.qa.write'})
ADMIN_PERMISSIONS = QA_PERMISSIONS | {'console.project.manage', 'console.user.manage', 'console.system.read'}
PASSWORD_MAX_LENGTH = 64
BUILTIN_ROLES = frozenset({'admin', 'user', 'agent'})


def profile_name_key(name: str) -> str:
    """Compare added profile names without surrounding space or letter case."""
    return unicodedata.normalize('NFC', unicodedata.normalize('NFC', name.strip()).casefold())


def normalize_email(value: str) -> str:
    email = validate_email(value, check_deliverability=False).normalized.casefold()
    if len(email) > 254:
        raise ValueError('Invalid email length')
    return email


def validate_password(value: str) -> None:
    value.encode('utf-8', errors='strict')
    if not 8 <= len(value) <= PASSWORD_MAX_LENGTH or any(
        not any(char in group for char in value) for group in (string.ascii_letters, string.digits)
    ):
        raise ValueError('Invalid password')
