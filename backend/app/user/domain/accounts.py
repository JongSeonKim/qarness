import string

from dataclasses import dataclass
from typing import TYPE_CHECKING

from email_validator import validate_email

if TYPE_CHECKING:
    from uuid import UUID


@dataclass(frozen=True, slots=True)
class AccountIdentity:
    id: UUID
    email: str
    epoch: int


QA_PERMISSIONS = frozenset({'console.qa.read', 'console.qa.write'})
ADMIN_PERMISSIONS = QA_PERMISSIONS | {'console.project.manage', 'console.user.manage', 'console.system.read'}
PASSWORD_MAX_LENGTH = 1024
BUILTIN_ROLES = frozenset({'admin', 'user', 'agent'})


def normalize_email(value: str) -> str:
    email = validate_email(value, check_deliverability=False).normalized.casefold()
    if len(email) > 254:
        raise ValueError('Invalid email length')
    return email


def validate_password(value: str) -> None:
    value.encode('utf-8', errors='strict')
    if not 8 <= len(value) <= PASSWORD_MAX_LENGTH or any(
        not any(char in group for char in value)
        for group in (string.ascii_uppercase, string.digits, string.punctuation)
    ):
        raise ValueError('Invalid password')
