from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import yaml

from pydantic import ValidationError

from backend.app.console.domain import environment as judgement
from backend.app.console.schema.environment import EnvironmentView
from backend.app.console.schema.profile_settings import BuiltinSettings
from backend.app.console.service.environment import StoppedWork, environment_view, view_digest
from backend.app.user.service import daemon as user_daemon
from backend.common.daemon_report import (
    HeartbeatReport,
    ReportedCapacity,
    ReportedModel,
    ReportedProvider,
    ReportedRole,
    Usage,
)

pytestmark = pytest.mark.unit
_NOW = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)
_TABLES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures/contracts/environment.yaml').read_text(encoding='utf-8')
)


def _model(model_id: str = 'a', *, roles: tuple[str, ...] = ('exec', 'review')) -> ReportedModel:
    return ReportedModel(id=model_id, roles=roles, efforts=('low', 'high'), default_effort='low')


def _provider(
    name: str = 'codex',
    *,
    installed: bool = True,
    version: str | None = '1.0',
    login: str = 'authenticated',
    roles: dict[str, bool] | None = None,
    models: tuple[ReportedModel, ...] | None = None,
    observed_at: datetime = _NOW,
) -> ReportedProvider:
    ready = {'exec': True, 'review': True} if roles is None else roles
    return ReportedProvider(
        provider=name,
        installed=installed,
        version=version if installed else None,
        login=login,
        observed_at=observed_at,
        reason=None,
        models=((_model(),) if models is None else models) if installed else (),
        roles=tuple(ReportedRole(role, value, None if value else 'unavailable') for role, value in ready.items()),
    )


def _report(
    *, providers: tuple[ReportedProvider, ...] = (), observed_at: datetime = _NOW, isolation_at: datetime = _NOW
) -> HeartbeatReport:
    return HeartbeatReport(
        heartbeat_seq=1,
        observed_at=observed_at,
        isolation_ready=True,
        isolation_reason=None,
        isolation_observed_at=isolation_at,
        providers=providers,
        capacity=ReportedCapacity(pc=Usage(0, 2), providers=()),
    )


def _ready_provider(name: str) -> judgement.ProviderState:
    return judgement.provider_state(_provider(name), current=True, enabled=True, revision=0)


def _surroundings(**overrides: Any) -> judgement.Surroundings:
    values: dict[str, Any] = {
        'connection': 'connected',
        'awaiting_first_hello': False,
        'isolation': judgement.IsolationState('ready', None),
        'providers': {'codex': _ready_provider('codex'), 'claude': _ready_provider('claude_code')},
        'slots': None,
    }
    return judgement.Surroundings(**(values | overrides))


@pytest.mark.parametrize(('age', 'ready', 'expected'), _TABLES['isolation_state'])
def test_isolation_state_follows_the_contract_table(
    age: float,
    ready: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    expected: str,
) -> None:
    """Trust an isolation check only while it is younger than a minute and not ahead of the server."""
    report = replace(
        _report(isolation_at=_NOW - timedelta(seconds=age)),
        isolation_ready=ready,
        isolation_reason=None if ready else 'ledger_unavailable',
    )
    state = judgement.isolation_state(report, received_at=_NOW, now=_NOW)
    assert state.state == expected


def test_a_clock_running_ahead_stays_unknown_after_time_passes() -> None:
    """Judge the clock difference at arrival, not against a later read."""
    ahead = _NOW + timedelta(seconds=10)
    report = _report(observed_at=ahead, isolation_at=ahead)
    later = _NOW + timedelta(seconds=30)
    assert judgement.isolation_state(report, received_at=_NOW, now=later).state == 'unknown'
    assert judgement.slot_state(report, received_at=_NOW, now=later) is None


def test_an_unlisted_isolation_reason_is_shown_as_undetermined() -> None:
    """Never pass an unknown reason code on to the web."""
    report = replace(_report(), isolation_ready=False, isolation_reason='disk_on_fire')
    state = judgement.isolation_state(report, received_at=_NOW, now=_NOW)
    assert state == judgement.IsolationState('not_ready', 'undetermined')


@pytest.mark.parametrize(('reported', 'expected'), _TABLES['model_report'])
def test_reported_models_follow_the_contract_table(reported: dict[str, Any], expected: dict[str, Any] | None) -> None:
    """Offer only models that have a role and one of the four efforts."""
    choice = judgement.model_choice(
        ReportedModel(
            id=reported['id'],
            roles=tuple(reported['roles']),
            efforts=tuple(reported['efforts']),
            default_effort=reported.get('default_effort'),
        )
    )
    offered = (
        None
        if choice is None
        else {
            'id': choice.id,
            'roles': list(choice.roles),
            'efforts': list(choice.efforts),
            'defaultEffort': choice.default_effort,
        }
    )
    assert offered == expected


@pytest.mark.parametrize(('models', 'fresh', 'state', 'expected'), _TABLES['web_models'])
def test_selectable_models_follow_the_contract_table(
    models: list[str],
    fresh: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    state: str,
    expected: list[str],
) -> None:
    """List candidates only for a connected, current, installed, enabled and signed-in provider."""
    observed_at = _NOW if fresh else _NOW - timedelta(seconds=60)
    report = _report(
        providers=(
            _provider(
                installed=state != 'missing',
                login='expired' if state == 'login_required' else 'authenticated',
                models=tuple(_model(model_id) for model_id in models),
                observed_at=observed_at,
            ),
        )
    )
    connection = state if state in ('offline', 'reconnect_required', 'update_required') else 'connected'
    facts = user_daemon.EnvironmentFacts(
        last_epoch=1,
        view_version=1,
        setup_completed_at=None,
        device=user_daemon.CurrentDevice(
            device_id='D1',
            name='laptop',
            os='macos',
            arch='arm64',
            connection=connection,
            awaiting_kind=None,
            update_reason='capability' if connection == 'update_required' else None,
            reconnect_reason='credential_expired' if connection == 'reconnect_required' else None,
            daemon_version='0.1.0',
            last_seen_at=_NOW,
            report=report,
            report_received_at=_NOW,
            session_id='s',
            credential_expires_at=None,
            first_hello_pending_since=None,
        ),
        history=(),
        profiles=(
            user_daemon.ProfileRecord(uuid4(), 'tc_default', 'TC 실행 기본', 0, None, None, None, ''),
            user_daemon.ProfileRecord(uuid4(), 'review_default', 'AI 검토 기본', 0, None, None, None, ''),
        ),
        providers=(user_daemon.ProviderSetting('codex', 1, enabled=state != 'disabled'),),
        announced_connection=connection,
        announced_session_id='s',
    )
    view = environment_view(facts, StoppedWork({}, {}), now=_NOW, review_dispatch_enabled=True)
    assert [model.id for model in view.providers.codex.models] == expected


@pytest.mark.parametrize(('bases', 'due'), _TABLES['view_due'])
def test_the_view_is_checked_again_at_the_earliest_time_it_can_change(
    bases: dict[judgement.ViewBasis, int], due: int | None
) -> None:
    """Name the next moment a silent PC's view can read differently, or none."""
    times = [(basis, _NOW + timedelta(seconds=offset)) for basis, offset in bases.items()]
    assert judgement.view_due(times, now=_NOW) == (None if due is None else _NOW + timedelta(seconds=due))


def _tc_case(change: dict[str, Any]) -> judgement.Execution:
    selected = change.get('provider', 'codex')
    model_id = 'a' if change.get('modelListed', True) else 'gone'
    roles = {'exec': True, 'review': change.get('review') != 'role_unsupported'}
    if change.get('role') == 'unsupported':
        roles['exec'] = False
    if change.get('role') == 'unknown':
        del roles['exec']
    installation = change.get('installation')
    reported = _provider(
        judgement.WEB_PROVIDERS[selected],
        installed=installation != 'missing',
        login=change.get('login', 'authenticated').replace('login_required', 'expired'),
        roles=roles,
    )
    providers = {'codex': _ready_provider('codex'), 'claude': _ready_provider('claude_code')}
    providers[selected] = judgement.provider_state(
        reported, current=change.get('probeFresh', True), enabled=change.get('enabled', True), revision=0
    )
    if installation == 'unknown':
        providers[selected] = judgement.unobserved_provider(enabled=True, revision=0)

    def use(value: list[int] | None) -> judgement.SlotUse | None:
        return None if value is None else judgement.SlotUse(*value)

    pc = change.get('pc', [0, 2])
    slots = (
        None
        if pc is None
        else judgement.SlotState(
            pc=judgement.SlotUse(*pc),
            providers={name: use(change.get(name, [0, 1])) for name in ('codex', 'claude')},
            observed_at=_NOW,
        )
    )
    isolation = change.get('isolation', 'ready')
    surroundings = _surroundings(
        connection=change.get('connection', 'connected'),
        awaiting_first_hello=change.get('pairing', False),
        isolation=judgement.IsolationState(isolation, 'undetermined' if isolation == 'not_ready' else None),
        providers=providers,
        slots=slots,
    )
    unset = change.get('builtinUnset', False) and not change.get('explicit')
    effort = 'high' if change.get('effortSupported', True) else 'medium'
    saved = None if unset else judgement.SavedChoice(selected, model_id, effort)
    occupancy = judgement.Occupancy(
        cleanup=change.get('cleanup', False),
        exclusive=change.get('exclusive', False),
        person_limit=change.get('person_limit', False),
    )
    return judgement.tc_execution(surroundings, saved, occupancy)


# The last column is the console's own rule about its connection to the server.
@pytest.mark.parametrize(('change', 'state', 'reason', 'passes_in_web'), _TABLES['web_tc_execution'])
def test_tc_execution_follows_the_contract_table(
    change: dict[str, Any],
    state: str,
    reason: str | None,
    passes_in_web: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
) -> None:
    """Report the first blocking reason in the contract's order, otherwise a wait or ready."""
    execution = _tc_case(change)
    assert (execution.state, execution.reason) == (state, reason)


@pytest.mark.parametrize(
    ('dispatch', 'surroundings', 'choice', 'expected'),
    [
        (False, {'connection': 'offline'}, ('codex', 'gone', None), 'review_held'),
        (True, {}, ('codex', 'a', None), 'ready'),
        (True, {'connection': 'offline'}, ('codex', 'a', None), 'unknown'),
        (True, {'isolation': judgement.IsolationState('unknown', None)}, ('codex', 'a', None), 'unknown'),
        (True, {}, ('codex', 'gone', None), 'model_unavailable'),
        (True, {}, ('codex', 'a', 'xhigh'), 'effort_unsupported'),
    ],
)
def test_review_readiness_is_judged_on_its_own(
    dispatch: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    surroundings: dict[str, Any],
    choice: tuple[judgement.WebProvider, str, judgement.Effort | None],
    expected: str,
) -> None:
    """Hold review before any other condition and otherwise follow the execution order for the review role."""
    readiness = judgement.review_readiness(
        _surroundings(**surroundings), judgement.SavedChoice(*choice), dispatch_enabled=dispatch
    )
    assert readiness == expected


def test_an_installed_cli_without_a_version_stays_unknown() -> None:
    """Treat an installation without a version as not yet known."""
    state = judgement.provider_state(_provider(version=None), current=True, enabled=True, revision=0)
    assert (state.installation, state.cli_version, state.models) == ('unknown', None, ())


@pytest.mark.parametrize(
    ('installed', 'version', 'login', 'exec_ready', 'review_ready', 'shown', 'reason'), _TABLES['provider_report']
)
def test_provider_reports_follow_the_contract_table(
    installed: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    version: str | None,
    login: str,
    exec_ready: bool | None,  # ruff:ignore[boolean-type-hint-positional-argument]
    review_ready: bool | None,  # ruff:ignore[boolean-type-hint-positional-argument]
    shown: list[str],
    reason: str | None,
) -> None:
    """Show a role as unsupported only when a signed-in CLI says so, and block with the matching reason."""
    reported = ReportedProvider(
        provider='codex',
        installed=installed,
        version=version,
        login=login,
        observed_at=_NOW,
        reason=None,
        models=(_model(),) if installed else (),
        roles=tuple(
            ReportedRole(role, ready, None if ready else 'unavailable')
            for role, ready in (('exec', exec_ready), ('review', review_ready))
            if ready is not None
        ),
    )
    state = judgement.provider_state(reported, current=True, enabled=True, revision=0)
    assert [state.installation, state.login, state.roles['tc'], state.roles['review']] == shown
    surroundings = _surroundings(providers={'codex': state, 'claude': state})
    assert judgement.tc_execution(surroundings, judgement.SavedChoice('codex', 'a', None)).reason == reason


@pytest.mark.parametrize(('before', 'after', 'changed'), _TABLES['view_change'])
def test_a_view_change_is_signalled_as_the_contract_table_says(
    before: dict[str, Any],
    after: dict[str, Any],
    changed: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
) -> None:
    """Compare what the screens show, ignoring the version and how recent an observation is."""
    digests = [view_digest(EnvironmentView.model_validate(view)) for view in (before, after)]
    assert (digests[0] != digests[1]) is changed


# The last column is the effort fixed when a run is accepted.
@pytest.mark.parametrize(('models', 'role', 'model_id', 'effort', 'outcome', '_frozen'), _TABLES['effort_selection'])
def test_a_saved_effort_follows_the_contract_table(
    models: dict[str, Any],
    role: judgement.WebRole,
    model_id: str,
    effort: str | None,
    outcome: str,
    _frozen: str | None,
) -> None:
    """Accept only a reported model for the role with a reported effort, or its default when one is reported."""
    try:
        value = BuiltinSettings.model_validate({'provider': 'codex', 'model': model_id, 'reasoningEffort': effort})
    except ValidationError:
        assert outcome == 'INVALID_PAYLOAD'
        return
    reported = tuple(
        ReportedModel(
            id=name,
            roles=tuple('exec' if item == 'tc' else item for item in entry['roles']),
            efforts=tuple(entry['efforts']),
            default_effort=entry['defaultEffort'],
        )
        for name, entry in models.items()
    )
    state = judgement.provider_state(_provider(models=reported), current=True, enabled=True, revision=0)
    choice = judgement.SavedChoice(value.provider, value.model, value.reasoning_effort)
    fault = judgement.candidate_fault(choice, {'codex': state, 'claude': state}, (role,))
    codes = {None: 'saved', 'model_unavailable': 'INVALID_MODEL', 'effort_unsupported': 'INVALID_EFFORT'}
    assert codes[fault] == outcome


@pytest.mark.parametrize(
    ('dispatch', 'connection', 'tc_saved', 'review_saved', 'tc_supported', 'review_supported', '_before', 'recorded'),
    # A record made earlier stays whatever holds now; the database tests cover that.
    [row for row in _TABLES['setup_completed'] if not row[6]],
)
def test_first_setup_follows_the_contract_table(
    dispatch: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    connection: judgement.Connection,
    tc_saved: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    review_saved: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    tc_supported: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    review_supported: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    _before: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    recorded: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
) -> None:
    """Complete once the PC is connected and supports what is saved."""

    def choice(*, saved: bool, supported: bool) -> judgement.SavedChoice | None:
        return judgement.SavedChoice('codex', 'a' if supported else 'gone', None) if saved else None

    reached = judgement.setup_reached(
        _surroundings(connection=connection),
        tc=choice(saved=tc_saved, supported=tc_supported),
        review=choice(saved=review_saved, supported=review_supported),
        review_dispatch_enabled=dispatch,
    )
    assert reached is recorded
