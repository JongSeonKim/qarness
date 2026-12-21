import unicodedata

from dataclasses import dataclass
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

MAX_CASE_CATEGORIES = 10
MAX_CATEGORY_NAME = 50


class CategoryNameTakenError(Exception):
    """Another active category of the project has the same comparison key."""


class CategoryDeletedError(Exception):
    """A category of the project has already been deleted."""


class CategoryNotFoundError(Exception):
    """A category is missing inside the project scope."""


@dataclass(frozen=True, slots=True)
class CategoryRef:
    id: UUID
    name: str


@dataclass(frozen=True, slots=True)
class CategoryCount:
    id: UUID
    name: str
    tc_count: int


@dataclass(frozen=True, slots=True)
class StoredCategory:
    id: UUID
    name: str
    deleted: bool


def clean_category_name(raw: str) -> str:
    """Return the displayed form of a category name, or raise ``ValueError``."""
    if '\x00' in raw:
        raise ValueError('NUL is not allowed')
    raw.encode()  # An unpaired surrogate cannot be stored.
    name = ' '.join(unicodedata.normalize('NFC', raw).split())
    if not 1 <= len(name) <= MAX_CATEGORY_NAME:
        raise ValueError('A category name has 1 to 50 characters')
    return name


def category_name_key(name: str) -> str:
    """Compare cleaned names without spaces or letter case."""
    return unicodedata.normalize('NFC', name.replace(' ', '').casefold())
