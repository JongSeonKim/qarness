from typing import Annotated, Literal
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from pydantic import StringConstraints

from backend.app.console.schema import WireOutput


class InstallOption(WireOutput):
    environment_version: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    linux_platform: Annotated[str, StringConstraints(pattern=r'\S')]
    channel: Literal['test', 'production']
    record_url: Annotated[str, StringConstraints(pattern=r'^https://[^/?#@\s]+(?:/[^\s]*)?$')]
    release_notes: Annotated[str, StringConstraints(pattern=r'\S')]


class UpdateProblem(WireOutput):
    reason: str
    action: str


class UpdateStatus(WireOutput):
    phase: Literal['idle', 'in_progress', 'failed']
    error: UpdateProblem | None


class UnsetProfile(WireOutput):
    profile_id: UUID
    kind: Literal['tc_default', 'review_default']
    state: Literal['unset'] = 'unset'
    desired_revision: Literal[0] = 0
    applied_revision: Literal[0] = 0
    desired: None = None
    applied: None = None


class UnobservedProvider(WireOutput):
    installation: Literal['unknown'] = 'unknown'
    cli_version: None = None
    enabled: bool = True
    revision: Literal[0] = 0
    login: Literal['unknown'] = 'unknown'
    quota: Literal['unknown'] = 'unknown'
    models: tuple[()] = ()
    efforts: dict[str, list[str]]
    checked_at: None = None


class Providers(WireOutput):
    codex: UnobservedProvider
    claude: UnobservedProvider


class BlockedExecution(WireOutput):
    state: Literal['blocked'] = 'blocked'
    reason: Literal['not_connected'] = 'not_connected'


class EnvironmentView(WireOutput):
    connection: Literal['none'] = 'none'
    device_id: None = None
    generation: Literal[0] = 0
    last_seen_at: None = None
    history: tuple[()] = ()
    version: Literal[0] = 0
    pending_pairing: None = None
    installations: list[InstallOption]
    tc_execution: BlockedExecution
    update: UpdateStatus | None
    source_match: Literal['unknown'] = 'unknown'
    providers: Providers
    profiles: list[UnsetProfile]
