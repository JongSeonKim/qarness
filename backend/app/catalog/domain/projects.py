from dataclasses import dataclass
from typing import Literal
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

PROJECT_KEY_PATTERN = r'^[A-Z][A-Z0-9]{1,11}$'


class ProjectKeyTakenError(Exception):
    """The prefix is already in use or reserved by a deletion record."""


class ToolNameTakenError(Exception):
    """The tool name is already in use within the project."""


class ToolReferenceMissingError(Exception):
    """A tool reference is missing inside the project scope."""


class InvalidSutReferenceError(Exception):
    """The deployment could not verify the requested test account version."""


type SutKind = Literal['none', 'account', 'api_key']


@dataclass(frozen=True, slots=True)
class Target:
    name: str
    url: str
    kind: SutKind
    test_account_ref: str | None
    test_account_version: UUID | None = None


@dataclass(frozen=True, slots=True)
class ProjectSummary:
    id: UUID
    key: str
    name: str
    tc_count: int


@dataclass(frozen=True, slots=True)
class ManagedProjectSummary:
    id: UUID
    key: str
    name: str
    tc_count: int
    default_sut_urls: dict[str, str] | None


@dataclass(frozen=True, slots=True)
class ProjectRecord:
    id: UUID
    key: str
    name: str
    sut_targets_version: int
