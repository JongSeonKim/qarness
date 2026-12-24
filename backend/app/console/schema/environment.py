from typing import Annotated, Literal
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from pydantic import Field, StrictInt, StringConstraints
from pydantic.json_schema import SkipJsonSchema  # ruff:ignore[typing-only-third-party-import]

from backend.app.console.schema import WireModel, WireOutput
from backend.app.console.schema.timestamps import UtcOutput  # ruff:ignore[typing-only-first-party-import]

Count = Annotated[int, Field(ge=0)]
ProfileKind = Literal['tc_default', 'review_default', 'custom']
ProviderName = Literal['codex', 'claude']
ProfileEffort = Literal['low', 'medium', 'high', 'xhigh']
ProfileRole = Literal['tc', 'review']
RoleSupport = Literal['ready', 'unsupported', 'unknown']
ReviewReadiness = Literal[
    'ready',
    'review_held',
    'unknown',
    'provider_disabled',
    'provider_not_installed',
    'login_required',
    'role_unsupported',
    'model_unavailable',
    'effort_unsupported',
]
TcReason = Literal[
    'cleanup',
    'exclusive',
    'person_limit',
    'slot',
    'not_connected',
    'pairing_pending',
    'reconnect_required',
    'disconnected',
    'update_required',
    'unconfirmed',
    'offline',
    'isolation_not_ready',
    'isolation_unknown',
    'tc_unset',
    'provider_disabled',
    'provider_not_installed',
    'login_required',
    'role_unsupported',
    'model_unavailable',
    'effort_unsupported',
    'tc_unknown',
]

# Optional fields have a default and are left out of the response when not given.


class TcExecution(WireOutput):
    state: Literal['ready', 'wait', 'blocked']
    reason: TcReason | None


class IsolationView(WireOutput):
    state: Literal['ready', 'not_ready', 'unknown']
    reason: Literal['work_dir_unavailable', 'ledger_unavailable', 'process_control_unavailable', 'undetermined'] | None


class SlotCapacity(WireOutput):
    used: Count
    total: Count


class ProviderSlots(WireOutput):
    codex: SlotCapacity | None
    claude: SlotCapacity | None


class Slots(WireOutput):
    used: Count
    total: Count
    by_provider: ProviderSlots
    observed_at: UtcOutput


class ModelOption(WireOutput):
    id: str
    roles: list[ProfileRole]
    efforts: list[ProfileEffort]
    default_effort: ProfileEffort | None


class ProviderRoles(WireOutput):
    tc: RoleSupport
    review: RoleSupport


class ProviderView(WireOutput):
    installation: Literal['installed', 'missing', 'unknown']
    cli_version: str | None
    enabled: bool
    revision: Count
    login: Literal['authenticated', 'login_required', 'unknown']
    quota: Literal['unknown']
    roles: ProviderRoles
    models: list[ModelOption]
    checked_at: UtcOutput | None


class Providers(WireOutput):
    codex: ProviderView
    claude: ProviderView


class DeviceHistory(WireOutput):
    device_id: str
    generation: int
    name: str
    approved_at: UtcOutput
    revoked_at: UtcOutput | None
    stopped_tc: Count
    stopped_review: Count
    can_disconnect: bool


class Revoke(WireModel):
    device_id: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    expected_generation: Annotated[StrictInt, Field(ge=1)]


class AwaitingPairing(WireOutput):
    kind: Literal['initial', 'replacement', 'resume']
    phase: Literal['connecting']


class ProfileValue(WireOutput):
    name: str
    provider: ProviderName
    model: str
    reasoning_effort: ProfileEffort | None
    memo: str = Field(repr=False)


class UnsetProfile(WireOutput):
    profile_id: UUID
    kind: Literal['tc_default', 'review_default']
    revision: Literal[0]
    value: None


class SavedProfile(WireOutput):
    profile_id: UUID
    kind: ProfileKind
    revision: Annotated[int, Field(ge=1)]
    value: ProfileValue
    tc_execution: TcExecution | SkipJsonSchema[None] = None
    review_readiness: ReviewReadiness | SkipJsonSchema[None] = None


class EnvironmentView(WireOutput):
    connection: Literal[
        'none', 'connected', 'unconfirmed', 'offline', 'update_required', 'reconnect_required', 'disconnected'
    ]
    device_id: str | None
    device_name: str | SkipJsonSchema[None] = None
    os: str | SkipJsonSchema[None] = None
    arch: str | SkipJsonSchema[None] = None
    generation: Count
    last_seen_at: UtcOutput | None
    history: list[DeviceHistory]
    version: Count
    environment_version: str | SkipJsonSchema[None] = None
    update_reason: Literal['protocol', 'capability'] | None
    reconnect_reason: Literal['credential_expired', 'no_first_hello'] | None
    pending_pairing: AwaitingPairing | None
    setup_completed_at: UtcOutput | None
    review_held: bool
    active_jobs: Count = 0
    isolation: IsolationView | SkipJsonSchema[None] = None
    slots: Slots | None
    tc_execution: TcExecution
    providers: Providers
    profiles: list[SavedProfile | UnsetProfile]
