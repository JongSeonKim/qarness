"""Judge what the signed-in person's PC can do from what it last reported.

Nothing here reads a database or a clock: the connection is already judged and every time is passed in.
"""

import re

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Literal

from backend.app.console.domain.inbox import WAIT_STALLED_SECONDS
from backend.common.daemon_contract import (
    CLOCK_SKEW_SECONDS,
    FIRST_HELLO_SECONDS,
    OFFLINE_AFTER_SECONDS,
    READINESS_MAX_AGE_SECONDS,
    STALE_AFTER_SECONDS,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping
    from datetime import datetime
    from uuid import UUID

    from backend.common.daemon_report import HeartbeatReport, ReportedModel, ReportedProvider

type Connection = Literal[
    'none', 'connected', 'unconfirmed', 'offline', 'update_required', 'reconnect_required', 'disconnected'
]
type WebProvider = Literal['codex', 'claude']
type WebRole = Literal['tc', 'review']
type Effort = Literal['low', 'medium', 'high', 'xhigh']
type Installation = Literal['installed', 'missing', 'unknown']
type Login = Literal['authenticated', 'login_required', 'unknown']
type RoleSupport = Literal['ready', 'unsupported', 'unknown']
type IsolationReason = Literal[
    'work_dir_unavailable', 'ledger_unavailable', 'process_control_unavailable', 'undetermined'
]
type ConnectionBlock = Literal[
    'disconnected',
    'reconnect_required',
    'pairing_pending',
    'not_connected',
    'update_required',
    'offline',
    'unconfirmed',
]
type ProviderFault = Literal['provider_disabled', 'provider_not_installed', 'tc_unknown', 'login_required']
type ModelFault = Literal['model_unavailable', 'effort_unsupported']
type CandidateFault = ProviderFault | ModelFault
type ProfileFault = CandidateFault | Literal['role_unsupported']
type ExecutionState = Literal['ready', 'wait', 'blocked']
type ReviewReadiness = Literal[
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

# A time the view was judged from, and how long after it the judgement can turn out differently.
type ViewBasis = Literal[
    'last_heard_at',
    'isolation_observed_at',
    'provider_observed_at',
    'capacity_observed_at',
    'first_hello_pending_since',
    'credential_expires_at',
    'connection_lost_at',
]
# What the owner's runs have to be told of: another connection, or the same one through a new session.
type LinkShift = Literal['connection', 'session']

_DUE_AFTER: Mapping[ViewBasis, tuple[int, ...]] = {
    'last_heard_at': (STALE_AFTER_SECONDS, OFFLINE_AFTER_SECONDS),
    'isolation_observed_at': (READINESS_MAX_AGE_SECONDS,),
    'provider_observed_at': (READINESS_MAX_AGE_SECONDS,),
    'capacity_observed_at': (READINESS_MAX_AGE_SECONDS,),
    'first_hello_pending_since': (FIRST_HELLO_SECONDS,),
    'credential_expires_at': (0,),
    'connection_lost_at': (WAIT_STALLED_SECONDS,),
}
WEB_PROVIDERS: Mapping[WebProvider, str] = {'codex': 'codex', 'claude': 'claude_code'}
ROLES_BY_KIND: Mapping[str, tuple[WebRole, ...]] = {
    'tc_default': ('tc',),
    'review_default': ('review',),
    'custom': ('tc', 'review'),
}
_DAEMON_ROLES: Mapping[WebRole, str] = {'tc': 'exec', 'review': 'review'}
_EFFORTS: tuple[Effort, ...] = ('low', 'medium', 'high', 'xhigh')
_ISOLATION_REASONS: Mapping[str, IsolationReason] = {
    'work_dir_unavailable': 'work_dir_unavailable',
    'ledger_unavailable': 'ledger_unavailable',
    'process_control_unavailable': 'process_control_unavailable',
}
_LOGINS: Mapping[str, Login] = {
    'authenticated': 'authenticated',
    'expired': 'login_required',
    'signed_out': 'login_required',
    'unknown': 'unknown',
}
_MODEL_PATTERN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}')


def view_due(bases: Iterable[tuple[ViewBasis, datetime | None]], *, now: datetime) -> datetime | None:
    """The earliest later time the view can change without a new report, or nothing when time alone changes none."""
    later = (
        due
        for basis, at in bases
        if at is not None
        for seconds in _DUE_AFTER[basis]
        if (due := at + timedelta(seconds=seconds)) > now
    )
    return min(later, default=None)


@dataclass(frozen=True, slots=True)
class Link:
    """The connection and the session the owner's runs are shown through."""

    connection: Connection
    session_id: str | None


def link_shift(announced: Link, current: Link) -> LinkShift | None:
    if announced.connection != current.connection:
        return 'connection'
    return 'session' if announced.session_id != current.session_id else None


@dataclass(frozen=True, slots=True)
class ModelChoice:
    id: str
    roles: tuple[WebRole, ...]
    efforts: tuple[Effort, ...]
    default_effort: Effort | None


@dataclass(frozen=True, slots=True)
class ProviderState:
    installation: Installation
    cli_version: str | None
    enabled: bool
    revision: int
    login: Login
    roles: Mapping[WebRole, RoleSupport]
    models: tuple[ModelChoice, ...]
    checked_at: datetime | None


@dataclass(frozen=True, slots=True)
class IsolationState:
    state: Literal['ready', 'not_ready', 'unknown']
    reason: IsolationReason | None


@dataclass(frozen=True, slots=True)
class SlotUse:
    used: int
    total: int

    @property
    def full(self) -> bool:
        return self.used >= self.total


@dataclass(frozen=True, slots=True)
class SlotState:
    pc: SlotUse
    providers: Mapping[WebProvider, SlotUse | None]
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class SavedChoice:
    provider: WebProvider
    model: str
    effort: Effort | None


@dataclass(frozen=True, slots=True)
class Occupancy:
    """What the server itself holds against a new run."""

    cleanup: bool = False
    exclusive: bool = False
    person_limit: bool = False


@dataclass(frozen=True, slots=True)
class Execution:
    state: ExecutionState
    reason: str | None


@dataclass(frozen=True, slots=True)
class Surroundings:
    """Everything a profile is judged against."""

    connection: Connection
    awaiting_first_hello: bool
    isolation: IsolationState | None
    providers: Mapping[WebProvider, ProviderState]
    slots: SlotState | None


def _ahead(observed_at: datetime, received_at: datetime) -> bool:
    return (observed_at - received_at).total_seconds() > CLOCK_SKEW_SECONDS


def is_current(observed_at: datetime, *, signal_observed_at: datetime, received_at: datetime, now: datetime) -> bool:
    """Whether one observation may still be trusted.

    A PC clock running ahead is judged against when the heartbeat arrived, so that waiting does not turn it current.
    """
    return (
        (now - observed_at).total_seconds() < READINESS_MAX_AGE_SECONDS
        and not _ahead(observed_at, received_at)
        and not _ahead(signal_observed_at, received_at)
    )


def isolation_state(report: HeartbeatReport, *, received_at: datetime, now: datetime) -> IsolationState:
    if not is_current(
        report.isolation_observed_at, signal_observed_at=report.observed_at, received_at=received_at, now=now
    ):
        return IsolationState('unknown', None)
    if report.isolation_ready:
        return IsolationState('ready', None)
    return IsolationState('not_ready', _ISOLATION_REASONS.get(report.isolation_reason or '', 'undetermined'))


def model_choice(model: ReportedModel) -> ModelChoice | None:
    """The model as the console may offer it, or nothing when no task could be specified for it."""
    roles = tuple(role for role, daemon_role in _DAEMON_ROLES.items() if daemon_role in model.roles)
    efforts = tuple(effort for effort in _EFFORTS if effort in model.efforts)
    if not roles or not efforts or not _MODEL_PATTERN.fullmatch(model.id):
        return None
    default = next((effort for effort in efforts if effort == model.default_effort), None)
    return ModelChoice(model.id, roles, efforts, default)


def unobserved_provider(*, enabled: bool, revision: int, checked_at: datetime | None = None) -> ProviderState:
    return ProviderState(
        installation='unknown',
        cli_version=None,
        enabled=enabled,
        revision=revision,
        login='unknown',
        roles={'tc': 'unknown', 'review': 'unknown'},
        models=(),
        checked_at=checked_at,
    )


def _role_support(report: ReportedProvider, role: WebRole, login: Login) -> RoleSupport:
    reported = next((item for item in report.roles if item.role == _DAEMON_ROLES[role]), None)
    if not report.installed or reported is None:
        return 'unknown'
    if reported.ready:
        return 'ready'
    # A CLI that is not signed in refuses every role, which says nothing about what it supports.
    return 'unsupported' if login == 'authenticated' else 'unknown'


def provider_state(report: ReportedProvider, *, current: bool, enabled: bool, revision: int) -> ProviderState:
    # An installed CLI without a version cannot be shown as installed, so it stays unknown.
    if not current or (report.installed and report.version is None):
        return unobserved_provider(enabled=enabled, revision=revision, checked_at=report.observed_at)
    login: Login = _LOGINS.get(report.login, 'unknown') if report.installed else 'unknown'
    models: dict[str, ModelChoice] = {}
    if report.installed and enabled and login == 'authenticated':
        for model in report.models:
            if (choice := model_choice(model)) is not None:
                models.setdefault(choice.id, choice)
    return ProviderState(
        installation='installed' if report.installed else 'missing',
        cli_version=report.version if report.installed else None,
        enabled=enabled,
        revision=revision,
        login=login,
        roles={'tc': _role_support(report, 'tc', login), 'review': _role_support(report, 'review', login)},
        models=tuple(models.values()),
        checked_at=report.observed_at,
    )


def slot_state(report: HeartbeatReport, *, received_at: datetime, now: datetime) -> SlotState | None:
    """The PC-wide slots, or nothing when the capacity observation is no longer current."""
    if not is_current(report.observed_at, signal_observed_at=report.observed_at, received_at=received_at, now=now):
        return None
    reported = {usage.provider: SlotUse(usage.used, usage.limit) for usage in reversed(report.capacity.providers)}
    return SlotState(
        pc=SlotUse(report.capacity.pc.used, report.capacity.pc.limit),
        providers={web: reported.get(daemon) for web, daemon in WEB_PROVIDERS.items()},
        observed_at=report.observed_at,
    )


def connection_block(connection: Connection, *, awaiting_first_hello: bool) -> ConnectionBlock | None:
    if connection == 'connected':
        return None
    if connection == 'none':
        return 'not_connected'
    if connection == 'unconfirmed' and awaiting_first_hello:
        return 'pairing_pending'
    return connection


def _environment_block(surroundings: Surroundings) -> str | None:
    if block := connection_block(surroundings.connection, awaiting_first_hello=surroundings.awaiting_first_hello):
        return block
    if surroundings.isolation is None or surroundings.isolation.state == 'unknown':
        return 'isolation_unknown'
    if surroundings.isolation.state == 'not_ready':
        return 'isolation_not_ready'
    return None


def _provider_block(provider: ProviderState) -> ProviderFault | None:
    if not provider.enabled:
        return 'provider_disabled'
    if provider.installation == 'missing':
        return 'provider_not_installed'
    if provider.installation == 'unknown' or provider.login == 'unknown':
        return 'tc_unknown'
    if provider.login == 'login_required':
        return 'login_required'
    return None


def _model_block(provider: ProviderState, choice: SavedChoice, roles: Collection[WebRole]) -> ModelFault | None:
    model = next(
        (item for item in provider.models if item.id == choice.model and not set(roles).isdisjoint(item.roles)), None
    )
    if model is None:
        return 'model_unavailable'
    supported = model.default_effort is not None if choice.effort is None else choice.effort in model.efforts
    return None if supported else 'effort_unsupported'


def candidate_fault(
    choice: SavedChoice, providers: Mapping[WebProvider, ProviderState], roles: Collection[WebRole]
) -> CandidateFault | None:
    """Why this value is not among what the PC offers now for any of these roles.

    A role the provider does not support has no candidates, whatever its models report.
    """
    provider = providers[choice.provider]
    offered = [role for role in roles if provider.roles[role] != 'unsupported']
    return _provider_block(provider) or _model_block(provider, choice, offered)


def _profile_block(
    choice: SavedChoice, providers: Mapping[WebProvider, ProviderState], role: WebRole
) -> ProfileFault | None:
    provider = providers[choice.provider]
    if block := _provider_block(provider):
        return block
    if provider.roles[role] == 'unknown':
        return 'tc_unknown'
    if provider.roles[role] == 'unsupported':
        return 'role_unsupported'
    return _model_block(provider, choice, (role,))


# Why a new TC run is refused, for each reason that blocks ``tc_execution``.
_REFUSALS: Mapping[str, str] = {
    'update_required': 'UPDATE_REQUIRED',
    'not_connected': 'NOT_CONNECTED',
    'disconnected': 'NOT_CONNECTED',
    'reconnect_required': 'NOT_CONNECTED',
    'offline': 'NOT_CONNECTED',
    # A PC whose signal or compatibility nobody has confirmed yet.
    'pairing_pending': 'NOT_READY',
    'unconfirmed': 'NOT_READY',
    'isolation_not_ready': 'NOT_READY',
    'isolation_unknown': 'NOT_READY',
    'tc_unset': 'PROFILE_REQUIRED',
    'provider_disabled': 'PROVIDER_DISABLED',
    'provider_not_installed': 'PROVIDER_NOT_INSTALLED',
    'tc_unknown': 'NOT_READY',
    'login_required': 'LOGIN_REQUIRED',
    'role_unsupported': 'ROLE_UNSUPPORTED',
    'model_unavailable': 'MODEL_UNAVAILABLE',
    'effort_unsupported': 'EFFORT_UNSUPPORTED',
}


# The names a queued run waits under, where they differ from the reasons above.
_WAIT_REASONS: Mapping[str, str] = {
    'update_required': 'connection',
    'not_connected': 'connection',
    'disconnected': 'connection',
    'reconnect_required': 'connection',
    'offline': 'connection',
    'pairing_pending': 'connection',
    'unconfirmed': 'connection',
    'tc_unknown': 'not_ready',
    'login_required': 'login',
}


def _slots_full(surroundings: Surroundings, provider: WebProvider) -> bool:
    slots = surroundings.slots
    if slots is None:
        return False
    use = slots.providers[provider]
    return slots.pc.full or (use is not None and use.full)


def wait_reason(surroundings: Surroundings, choice: SavedChoice, role: WebRole) -> str | None:
    """Why the PC cannot be given queued work of this profile now; ``slot`` when it only has no free slot."""
    block = _environment_block(surroundings) or _profile_block(choice, surroundings.providers, role)
    if block is not None:
        return _WAIT_REASONS.get(block, block)
    return 'slot' if _slots_full(surroundings, choice.provider) else None


def refusal_code(execution: Execution) -> str | None:
    """The error code of a blocked execution; a ready or waiting one is accepted."""
    return _REFUSALS[execution.reason or ''] if execution.state == 'blocked' else None


def default_effort(provider: ProviderState, model: str, role: WebRole) -> Effort | None:
    """The effort the PC reports as the model's own, when it offers the model for the role."""
    return next((item.default_effort for item in provider.models if item.id == model and role in item.roles), None)


def choosable(kind: str | None) -> bool:
    """Whether a profile can be chosen for a round; ``kind`` is None when the person has none or removed it.

    A built-in profile is not chosen: leaving the role without a choice uses it.
    """
    return kind == 'custom'


def profile_refusal(
    used: Mapping[WebRole, tuple[UUID, int] | None],
    removed: Collection[WebRole],
    seen: Mapping[WebRole, tuple[UUID, int] | None],
) -> Literal['PROFILE_UNAVAILABLE', 'PROFILE_REQUIRED', 'PROFILE_CHANGED'] | None:
    """Why a batch cannot run with the profiles the person saw; the order of the reasons is the contract's.

    ``used`` holds the profile and revision each role would run with, and nothing for a built-in profile without a
    model or a chosen one that was removed. Only the roles in ``seen`` are judged.
    """
    if any(role in removed for role in seen):
        return 'PROFILE_UNAVAILABLE'
    if 'tc' in seen and used['tc'] is None:
        return 'PROFILE_REQUIRED'
    return 'PROFILE_CHANGED' if any(used[role] != value for role, value in seen.items()) else None


def setup_reached(
    surroundings: Surroundings,
    *,
    tc: SavedChoice | None,
    review: SavedChoice | None,
    review_dispatch_enabled: bool,
) -> bool:
    """Whether the first setup is complete: connected, with each default saved and supported for its role.

    A deployment that holds AI review asks for the execution default only.
    """
    if surroundings.connection != 'connected':
        return False
    required: list[tuple[SavedChoice | None, WebRole]] = [(tc, 'tc')]
    if review_dispatch_enabled:
        required.append((review, 'review'))
    return all(
        choice is not None and _profile_block(choice, surroundings.providers, role) is None for choice, role in required
    )


def tc_execution(
    surroundings: Surroundings, choice: SavedChoice | None, occupancy: Occupancy | None = None
) -> Execution:
    """Whether a new TC run may be requested with this profile now. The order of the reasons is the contract's."""
    if block := _environment_block(surroundings):
        return Execution('blocked', block)
    if choice is None:
        return Execution('blocked', 'tc_unset')
    if block := _profile_block(choice, surroundings.providers, 'tc'):
        return Execution('blocked', block)
    held = occupancy or Occupancy()
    waits = (
        ('cleanup', held.cleanup),
        ('exclusive', held.exclusive),
        ('person_limit', held.person_limit),
        ('slot', _slots_full(surroundings, choice.provider)),
    )
    reason = next((name for name, holds in waits if holds), None)
    return Execution('ready' if reason is None else 'wait', reason)


def review_readiness(surroundings: Surroundings, choice: SavedChoice, *, dispatch_enabled: bool) -> ReviewReadiness:
    if not dispatch_enabled:
        return 'review_held'
    if _environment_block(surroundings):
        return 'unknown'
    block = _profile_block(choice, surroundings.providers, 'review')
    if block is None:
        return 'ready'
    return 'unknown' if block == 'tc_unknown' else block
