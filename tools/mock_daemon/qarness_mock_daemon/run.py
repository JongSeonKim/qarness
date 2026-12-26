"""Control run loop for the mock daemon over WSS or HTTPS."""

import json
import random
import threading
import time

from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import httpx

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection

from qarness_mock_daemon import constants
from qarness_mock_daemon.connect import format_contract_time, isolation_report
from qarness_mock_daemon.control_transport import (
    _PermanentError,
    _Registration,
    _RestartError,
    _TransientError,
    _connection_error,
    _http_request,
    _open_websocket,
    _perform,
    _request_payload,
    _ws_request,
    _ws_wait,
)
from qarness_mock_daemon.errors import MockDaemonError, RefusedError
from qarness_mock_daemon.origin import normalize_origin
from qarness_mock_daemon.state import (
    Assignments,
    ProfileLock,
    ProfilePaths,
    load_state,
    profile_paths,
    read_scene,
    write_state,
)
from qarness_mock_daemon.tasks import _Tasks, _now_text

Transport = Literal['wss', 'https']


class _SilenceError(Exception):
    """The scene asks to drop the connection and stay away for a while."""


def _load_registration(paths: ProfilePaths, state: dict[str, Any]) -> _Registration:
    origin_value = state.get('server_origin')
    registration = state.get('registration')
    if not isinstance(origin_value, str) or not isinstance(registration, dict):
        raise MockDaemonError('the profile has no registration; run connect first')
    origin = normalize_origin(origin_value)
    access_token = registration.get('access_token')
    device_id = registration.get('device_id')
    device_epoch = registration.get('device_epoch')
    token_type = registration.get('token_type')
    if (
        not isinstance(access_token, str)
        or not access_token
        or not isinstance(device_id, str)
        or not device_id
        or not isinstance(device_epoch, int)
        or isinstance(device_epoch, bool)
        or device_epoch < 1
        or token_type != 'Bearer'
    ):
        raise MockDaemonError('the stored registration is not valid; run connect again')
    return _Registration(origin=origin, access_token=access_token, device_id=device_id, device_epoch=device_epoch)


def _provider_report(provider: str, scene: str, observed_at: str) -> dict[str, object]:
    login_expired = scene == 'login-expired' and provider == constants.LOGIN_EXPIRED_PROVIDER
    reasons: dict[str, str | None] = {'exec': None, 'review': None}
    if login_expired:
        reasons = dict.fromkeys(reasons, constants.LOGIN_EXPIRED_REASON)
    elif scene == 'review-unsupported':
        reasons['review'] = constants.REVIEW_UNSUPPORTED_REASON
    model_roles = () if scene == 'model-gone' else ('exec', 'review')
    if scene == 'review-unsupported':
        model_roles = ('exec',)
    return {
        'provider': provider,
        'installed': True,
        'version': 'mock',
        'login': 'expired' if login_expired else 'authenticated',
        'observed_at': observed_at,
        'reason': None,
        'models': [
            {
                'id': f'mock-{role}',
                'roles': [role],
                'efforts': ['low', 'medium', 'high'],
                'default_effort': 'medium',
            }
            for role in model_roles
        ],
        'roles': [{'role': role, 'ready': reason is None, 'reason': reason} for role, reason in reasons.items()],
    }


def _providers(scene: str, observed_at: str) -> list[dict[str, object]]:
    return [_provider_report(provider, scene, observed_at) for provider in ('claude_code', 'codex')]


def _hello_body(scene: str, observed_at: str, *, wake: bool) -> dict[str, object]:
    return {
        'daemon_version': constants.DAEMON_VERSION,
        'capabilities': [*constants.CLIENT_CAPABILITIES, *([constants.WAKE_CAPABILITY] if wake else [])],
        'isolation': isolation_report(scene),
        'providers': _providers(scene, observed_at),
        'observed_at': observed_at,
    }


def _heartbeat_body(seq: int, scene: str, observed_at: str, running: list[str]) -> dict[str, object]:
    """One heartbeat; ``running`` names the provider of each task that holds a slot."""
    return {
        'heartbeat_seq': seq,
        'observed_at': observed_at,
        'isolation': isolation_report(scene),
        'isolation_observed_at': observed_at,
        'providers': _providers(scene, observed_at),
        'capacity': {
            'pc': {'used': len(running), 'limit': constants.SLOTS_PER_OS_USER},
            'providers': [
                {'provider': provider, 'used': running.count(provider), 'limit': constants.SLOTS_PER_PROVIDER}
                for provider in ('claude_code', 'codex')
            ],
        },
    }


def _sample_time(scene: str) -> str:
    age = timedelta(seconds=constants.LATE_SAMPLE_SECONDS if scene == 'late' else 0)
    return format_contract_time(datetime.now(UTC) - age)


def _negotiate(
    request: Callable[[dict[str, object]], dict[str, object]],
    registration: _Registration,
    paths: ProfilePaths,
    *,
    wake: bool,
) -> str:
    scene = read_scene(paths)
    protocol_version = (
        constants.OLD_PROTOCOL_VERSION if scene == 'old-protocol' else constants.SUPPORTED_PROTOCOL_VERSION
    )
    observed_at = _now_text()
    hello_payload = _request_payload(
        op='session.hello',
        body=_hello_body(scene, observed_at, wake=wake),
        registration=registration,
        session_id=None,
        protocol_version=protocol_version,
    )
    hello_body = _perform(request, hello_payload)
    compatible = hello_body.get('compatible')
    if not isinstance(compatible, bool):
        raise _PermanentError('invalid_response', 'the controller hello response has no compatible flag')
    if not compatible:
        reason = hello_body.get('reason')
        if not isinstance(reason, str) or not reason:
            reason = 'capability_missing'
        raise _PermanentError(reason, f'update_required: {reason}')
    session_id = hello_body.get('session_id')
    if not isinstance(session_id, str) or not session_id:
        raise _PermanentError('invalid_response', 'the controller hello response has no session_id')
    return session_id


def _backoff_delay(attempt: int) -> float:
    delays = constants.WS_RECONNECT_SECONDS
    delay = delays[min(attempt, len(delays) - 1)]
    return float(delay) * random.uniform(0.8, 1.0)


def _wait(seconds: float, stop_event: threading.Event | None) -> None:
    if seconds <= 0:
        return
    if stop_event is not None:
        stop_event.wait(seconds)
    else:
        time.sleep(seconds)


def _stopping(stop_event: threading.Event | None) -> bool:
    return stop_event is not None and stop_event.is_set()


def _run_session(
    request: Callable[[dict[str, object]], dict[str, object]],
    registration: _Registration,
    paths: ProfilePaths,
    assignments: Assignments,
    stop_event: threading.Event | None,
    on_acknowledged: Callable[[], None],
    falls_silent: Callable[[str], bool],
    pause: Callable[[float], None],
    reconcile_interval: float,
    incoming: list[dict[str, object]],
    respond: Callable[[dict[str, object]], None] | None,
) -> None:
    session_id = _negotiate(request, registration, paths, wake=respond is not None)
    heartbeat_seq = 0
    tasks = _Tasks(request, registration, session_id, paths, assignments, stop_event, incoming, respond)

    def heartbeat() -> None:
        nonlocal heartbeat_seq
        scene = read_scene(paths)
        if falls_silent(scene):
            raise _SilenceError
        heartbeat_seq += 1
        payload = _request_payload(
            op='session.heartbeat',
            body=_heartbeat_body(heartbeat_seq, scene, _sample_time(scene), tasks.running()),
            registration=registration,
            session_id=session_id,
            protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
        )
        _perform(request, payload)

    # The first heartbeat comes before the first claim: the controller judges readiness from heartbeats only. The
    # connection counts as working once all of them are answered.
    heartbeat()
    next_heartbeat = time.monotonic() + constants.HEARTBEAT_INTERVAL_SECONDS
    tasks.handle_incoming()
    tasks.report_restart_pending()
    tasks.reconcile_and_claim()
    next_reconcile = time.monotonic() + reconcile_interval
    on_acknowledged()
    while not _stopping(stop_event):
        tasks.handle_incoming()
        if time.monotonic() >= next_heartbeat:
            heartbeat()
            on_acknowledged()
            next_heartbeat = time.monotonic() + constants.HEARTBEAT_INTERVAL_SECONDS
        if time.monotonic() >= next_reconcile:
            tasks.reconcile_and_claim()
            next_reconcile = time.monotonic() + reconcile_interval
        tasks.finish_due()
        tasks.handle_incoming()
        tasks.claim_if_woken()
        remaining = min(next_heartbeat, next_reconcile) - time.monotonic()
        due = tasks.seconds_until_due()
        if due is not None:
            remaining = min(remaining, due)
        # What arrived during the requests above is handled before waiting for more.
        if remaining > 0 and not incoming:
            pause(remaining)


def _run_https_session(
    client: httpx.Client,
    registration: _Registration,
    paths: ProfilePaths,
    assignments: Assignments,
    stop_event: threading.Event | None,
    on_acknowledged: Callable[[], None],
    falls_silent: Callable[[str], bool],
) -> None:
    def request(payload: dict[str, object]) -> dict[str, object]:
        return _http_request(client, registration, payload)

    def pause(remaining: float) -> None:
        _wait(min(remaining, constants.HTTPS_POLL_SECONDS if stop_event is None else 0.2), stop_event)

    _run_session(
        request,
        registration,
        paths,
        assignments,
        stop_event,
        on_acknowledged,
        falls_silent,
        pause,
        constants.HTTPS_POLL_SECONDS,
        [],
        None,
    )


def _run_wss_session(
    connection: ClientConnection,
    registration: _Registration,
    paths: ProfilePaths,
    assignments: Assignments,
    stop_event: threading.Event | None,
    on_acknowledged: Callable[[], None],
    falls_silent: Callable[[str], bool],
) -> None:
    incoming: list[dict[str, object]] = []

    def request(payload: dict[str, object]) -> dict[str, object]:
        return _ws_request(connection, payload, incoming.append)

    def pause(remaining: float) -> None:
        _ws_wait(connection, min(remaining, 0.2) if stop_event is not None else remaining, incoming.append)

    def respond(payload: dict[str, object]) -> None:
        try:
            connection.send(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
        except (ConnectionClosed, OSError) as exc:
            raise _connection_error(exc) from exc

    _run_session(
        request,
        registration,
        paths,
        assignments,
        stop_event,
        on_acknowledged,
        falls_silent,
        pause,
        constants.RECONCILE_INTERVAL_SECONDS,
        incoming,
        respond,
    )


def _run_transport(
    registration: _Registration,
    paths: ProfilePaths,
    assignments: Assignments,
    transport: Transport,
    stop_event: threading.Event | None,
    report: Callable[[str | None], None],
) -> None:
    attempt = 0
    silenced = False

    def acknowledged() -> None:
        nonlocal attempt
        attempt = 0
        report(None)

    def falls_silent(scene: str) -> bool:
        # Once per selection of the scene: the daemon comes back and reports while it is still selected.
        nonlocal silenced
        falls = scene == 'silent' and not silenced
        silenced = scene == 'silent'
        return falls

    client = httpx.Client(
        timeout=httpx.Timeout(constants.RESPONSE_TIMEOUT_SECONDS),
        follow_redirects=False,
        trust_env=False,
    )
    try:
        while not _stopping(stop_event):
            outcome = _run_transport_once(
                registration, paths, assignments, transport, stop_event, client, acknowledged, falls_silent, report
            )
            if outcome == 'done':
                return
            if outcome == 'silence':
                _wait(constants.SILENCE_SECONDS, stop_event)
            elif outcome == 'restart':
                continue
            else:
                _wait(_backoff_delay(attempt), stop_event)
                attempt += 1
    finally:
        client.close()


def _run_transport_once(
    registration: _Registration,
    paths: ProfilePaths,
    assignments: Assignments,
    transport: Transport,
    stop_event: threading.Event | None,
    client: httpx.Client,
    acknowledged: Callable[[], None],
    falls_silent: Callable[[str], bool],
    report: Callable[[str | None], None],
) -> Literal['done', 'silence', 'restart', 'transient']:
    try:
        if transport == 'wss':
            with _open_websocket(registration) as connection:
                try:
                    _run_wss_session(
                        connection, registration, paths, assignments, stop_event, acknowledged, falls_silent
                    )
                except (_SilenceError, _RestartError):
                    # Vanish without a close frame, as a PC that lost its network or crashed does.
                    connection.close_socket()
                    raise
        else:
            _run_https_session(client, registration, paths, assignments, stop_event, acknowledged, falls_silent)
    except _SilenceError:
        report('silent scene')
        return 'silence'
    except _RestartError:
        return 'restart'
    except _TransientError as exc:
        report(exc.code)
        return 'transient'
    return 'done'


def clear_registration(paths: ProfilePaths, state: dict[str, Any]) -> None:
    state.pop('registration', None)
    write_state(paths, state)


def run(
    *,
    profile: str = 'default',
    transport: Transport = 'wss',
    home: Path | None = None,
    stop_event: threading.Event | None = None,
    report: Callable[[str | None], None] = lambda _reason: None,
    held: bool = False,
) -> None:
    """Negotiate and keep sending control requests until stopped or refused.

    ``report`` hears ``None`` each time the controller has answered and the reason each time the connection is
    lost. ``held`` says the caller already holds the profile lock.
    """
    paths = profile_paths(profile, home=home)
    with nullcontext() if held else ProfileLock(paths):
        state = load_state(paths)
        registration = _load_registration(paths, state)
        stored = state['registration']
        owner = [stored.get('controller_id'), stored.get('account_ref'), registration.device_epoch]
        try:
            _run_transport(registration, paths, Assignments(paths, state, owner), transport, stop_event, report)
        except _PermanentError as exc:
            if exc.code == 'stale_epoch':
                clear_registration(paths, state)
            raise RefusedError(exc.code, exc.message) from None
