from dataclasses import dataclass
from typing import Literal
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

PROJECT_KEY_PATTERN = r'^[A-Z][A-Z0-9]{1,11}$'


class ProjectKeyTakenError(Exception):
    pass


class ToolNameTakenError(Exception):
    pass


class ToolReferenceMissingError(Exception):
    pass


class InvalidSutReferenceError(Exception):
    pass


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
