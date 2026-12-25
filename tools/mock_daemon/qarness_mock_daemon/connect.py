"""Browser and device-code login connect flows for the mock daemon."""

import base64
import platform
import re
import secrets
import threading
import time
import webbrowser

from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal, Never

import httpx

from qarness_mock_daemon.callback import CallbackListener
from qarness_mock_daemon.constants import (
    DEVICE_CODE_GRANT_TYPE,
    DEVICE_CODE_INTERVAL_SECONDS,
    DEVICE_CODE_SLOW_DOWN_ADD_SECONDS,
    DEVICE_NAME_PREFIX,
    NOT_READY_REASON,
    REQUEST_TTL_SECONDS,
    RESPONSE_TIMEOUT_SECONDS,
)
from qarness_mock_daemon.errors import MockDaemonError
from qarness_mock_daemon.origin import normalize_origin
from qarness_mock_daemon.start_page import StartPageServer, render_start_page
from qarness_mock_daemon.state import (
    ProfileLock,
    ProfilePaths,
    load_state,
    persistent_device_id,
    profile_paths,
    read_scene,
    write_state,
)

_TIME_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$')
_ERROR_CODE_PATTERN = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
_USER_CODE_PATTERN = re.compile(r'^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$')
_VERIFICATION_URI_PATTERN = re.compile(r'^https?://[^?#]+$')
_OS_NAMES = {'darwin': 'macos', 'linux': 'linux', 'windows': 'windows'}
_ARCH_NAMES = {'aarch64': 'arm64', 'amd64': 'x64', 'arm64': 'arm64', 'x86_64': 'x64'}
# A resume the server cannot honour: the PC has to register anew.
_UNREGISTERED_ERRORS = ('not_registered', 'revoked')
_CANCELLED_RESUME_HINT = 'if the web said this PC is not registered, run connect --new'


@dataclass(frozen=True, slots=True)
class ConnectResult:
    outcome: Literal['connected', 'cancelled']
    hint: str | None = None


@dataclass(frozen=True, slots=True)
class _Attempt:
    """One prepared login request and the profile that keeps its result."""

    paths: ProfilePaths
    state: dict[str, Any]
    controller_origin: str
    request_id: str
    scene: str
    resume: bool


@dataclass(frozen=True, slots=True)
class _DeviceLogin:
    device_code: str
    user_code: str
    verification_uri: str
    expires_in: int
    interval: int


def format_contract_time(value: datetime) -> str:
    utc = value.astimezone(UTC)
    return f'{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z'


def platform_os() -> str:
    system = platform.system().lower()
    return _OS_NAMES.get(system, system or 'unknown')[:64]


def platform_arch() -> str:
    machine = platform.machine().lower()
    return _ARCH_NAMES.get(machine, machine or 'unknown')[:64]


def isolation_report(scene: str) -> dict[str, object]:
    ready = scene != 'not-ready'
    return {'mode': 'process', 'ready': ready, 'reason': None if ready else NOT_READY_REASON}


def _prepare_payload(
    *,
    device_id: str,
    profile: str,
    scene: str,
    observed_at: datetime,
    intent: str = 'register',
    login_method: str = 'browser',
    known_registration: dict[str, object] | None = None,
    previous_request_id: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        'intent': intent,
        'login_method': login_method,
        'device_id': device_id,
        'device_name': f'{DEVICE_NAME_PREFIX}{profile}',
        'os': platform_os(),
        'arch': platform_arch(),
        'observed_at': format_contract_time(observed_at),
        'isolation': isolation_report(scene),
    }
    if known_registration is not None:
        payload['known_registration'] = known_registration
    if previous_request_id is not None:
        payload['previous_request_id'] = previous_request_id
    return payload


def _pkce_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b'=').decode('ascii')


def _new_verifier() -> str:
    return secrets.token_urlsafe(64)


def _new_state() -> str:
    return secrets.token_urlsafe(32)


def _error_code(response: httpx.Response) -> str | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get('error')
    code = error.get('code') if isinstance(error, dict) else error
    if isinstance(code, str) and _ERROR_CODE_PATTERN.fullmatch(code):
        return code
    return None


def _retry_after(response: httpx.Response) -> int | None:
    raw = response.headers.get('retry-after')
    if raw is None:
        return None
    try:
        seconds = int(raw.strip())
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _http_error(action: str, response: httpx.Response) -> MockDaemonError:
    code = _error_code(response)
    detail = f' ({code})' if code else ''
    return MockDaemonError(f'{action} failed with HTTP {response.status_code}{detail}')


def _parse_prepare_response(response: httpx.Response) -> tuple[str, str]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise MockDaemonError('the prepare response is not valid JSON') from exc
    if not isinstance(payload, dict):
        raise MockDaemonError('the prepare response must be a JSON object')
    request_id = payload.get('registration_request_id')
    expires_at = payload.get('expires_at')
    controller_id = payload.get('controller_id')
    check_expires_at = payload.get('check_expires_at')
    if (
        not isinstance(request_id, str)
        or not request_id
        or not isinstance(controller_id, str)
        or not controller_id
        or not isinstance(expires_at, str)
        or not _TIME_PATTERN.fullmatch(expires_at)
        or not isinstance(check_expires_at, str)
        or not _TIME_PATTERN.fullmatch(check_expires_at)
    ):
        raise MockDaemonError('the prepare response does not match the contract')
    return request_id, expires_at


def _parse_token_response(response: httpx.Response) -> dict[str, object]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise MockDaemonError('the token response is not valid JSON') from exc
    if not isinstance(payload, dict):
        raise MockDaemonError('the token response must be a JSON object')
    required_strings = ('controller_id', 'account_ref', 'device_id', 'access_token', 'token_type', 'expires_at')
    if any(not isinstance(payload.get(key), str) or not payload[key] for key in required_strings):
        raise MockDaemonError('the token response does not match the contract')
    epoch = payload.get('device_epoch')
    if not isinstance(epoch, int) or isinstance(epoch, bool) or epoch < 1:
        raise MockDaemonError('the token response does not match the contract')
    if payload.get('token_type') != 'Bearer':
        raise MockDaemonError('the token response does not match the contract')
    return payload


def _wait_timeout(expires_at: str) -> float:
    try:
        deadline = datetime.strptime(expires_at, '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=UTC)
    except ValueError:
        return float(REQUEST_TTL_SECONDS)
    remaining = (deadline - datetime.now(UTC)).total_seconds()
    if remaining <= 0 or remaining > REQUEST_TTL_SECONDS:
        return float(REQUEST_TTL_SECONDS)
    return remaining


def _parse_device_response(response: httpx.Response) -> _DeviceLogin:
    try:
        payload = response.json()
    except ValueError as exc:
        raise MockDaemonError('the device response is not valid JSON') from exc
    if not isinstance(payload, dict):
        raise MockDaemonError('the device response must be a JSON object')
    device_code = payload.get('device_code')
    user_code = payload.get('user_code')
    verification_uri = payload.get('verification_uri')
    expires_in = payload.get('expires_in')
    interval = payload.get('interval', DEVICE_CODE_INTERVAL_SECONDS)
    if (
        not isinstance(device_code, str)
        or not device_code
        or not isinstance(user_code, str)
        or not _USER_CODE_PATTERN.fullmatch(user_code)
        or not isinstance(verification_uri, str)
        or not _VERIFICATION_URI_PATTERN.fullmatch(verification_uri)
        or not isinstance(expires_in, int)
        or isinstance(expires_in, bool)
        or expires_in < 1
        or not isinstance(interval, int)
        or isinstance(interval, bool)
        or interval < 1
    ):
        raise MockDaemonError('the device response does not match the contract')
    return _DeviceLogin(
        device_code=device_code,
        user_code=user_code,
        verification_uri=verification_uri,
        expires_in=expires_in,
        interval=interval,
    )


def _lose_token_response(attempt: _Attempt) -> Never:
    # A resume keeps the generation, so the reference it was sent with still finds the registration.
    if not attempt.resume:
        attempt.state.pop('registration', None)
        attempt.state['previous_request_id'] = attempt.request_id
        write_state(attempt.paths, attempt.state)
    raise MockDaemonError('the token response was lost; run connect again')


def _accept_token(attempt: _Attempt, response: httpx.Response) -> None:
    if attempt.scene == 'token-lost':
        _lose_token_response(attempt)
    attempt.state['registration'] = _parse_token_response(response)
    attempt.state.pop('previous_request_id', None)
    write_state(attempt.paths, attempt.state)


def _clear_revoked_registration(attempt: _Attempt) -> None:
    attempt.state.pop('registration', None)
    attempt.state.pop('previous_request_id', None)
    write_state(attempt.paths, attempt.state)


def _token_failure(attempt: _Attempt, response: httpx.Response) -> MockDaemonError:
    failure = _http_error('token exchange', response)
    code = _error_code(response)
    if not attempt.resume or code not in _UNREGISTERED_ERRORS:
        return failure
    if code == 'revoked':
        _clear_revoked_registration(attempt)
    return MockDaemonError(f'{failure}; the server has no registration for this PC; run connect --new')


def _has_login_to_resume(state: dict[str, Any]) -> bool:
    """Whether this server already has a registration of the profile, or a request that did not finish."""
    previous_request_id = state.get('previous_request_id')
    if isinstance(previous_request_id, str) and previous_request_id:
        return True
    return isinstance(state.get('registration'), dict)


def _credential_headers(state: dict[str, Any]) -> dict[str, str]:
    """Show the stored device credential, which proves to the server which PC is signing in again."""
    registration = state.get('registration')
    token = registration.get('access_token') if isinstance(registration, dict) else None
    if not isinstance(token, str) or not token:
        return {}
    return {'Authorization': f'Bearer {token}'}


def _resume_reference(state: dict[str, Any]) -> tuple[dict[str, object] | None, str | None]:
    previous_request_id = state.get('previous_request_id')
    if isinstance(previous_request_id, str) and previous_request_id:
        return None, previous_request_id
    registration = state.get('registration')
    if not isinstance(registration, dict):
        raise MockDaemonError('the profile has no registration to resume; run connect first')
    controller_id = registration.get('controller_id')
    account_ref = registration.get('account_ref')
    device_epoch = registration.get('device_epoch')
    if (
        not isinstance(controller_id, str)
        or not controller_id
        or not isinstance(account_ref, str)
        or not account_ref
        or not isinstance(device_epoch, int)
        or isinstance(device_epoch, bool)
        or device_epoch < 1
    ):
        raise MockDaemonError('the stored registration is not valid; run connect --new')
    return {
        'controller_id': controller_id,
        'account_ref': account_ref,
        'device_epoch': device_epoch,
    }, None


def _exchange_authorization_code(
    attempt: _Attempt,
    *,
    client: httpx.Client,
    expires_at: str,
    open_browser: bool,
    stop_event: threading.Event | None,
) -> ConnectResult:
    state_secret = _new_state()
    verifier = _new_verifier()
    challenge = _pkce_challenge(verifier)
    listener = CallbackListener(
        controller_origin=attempt.controller_origin,
        request_id=attempt.request_id,
        expected_state=state_secret,
    )
    redirect_uri = f'http://127.0.0.1:{listener.port}/callback'
    page = render_start_page(
        controller_origin=attempt.controller_origin,
        registration_request_id=attempt.request_id,
        redirect_uri=redirect_uri,
        state=state_secret,
        code_challenge=challenge,
    )
    with listener, StartPageServer(page=page) as start_page:
        print(f'Start URL: {start_page.url}', flush=True)
        if open_browser and not (stop_event is not None and stop_event.is_set()):
            webbrowser.open(start_page.url)
        outcome = listener.wait(_wait_timeout(expires_at), stop_event)
    if outcome is None:
        if stop_event is not None and stop_event.is_set():
            return ConnectResult(outcome='cancelled')
        raise MockDaemonError('the login request expired')
    if outcome.error == 'access_denied':
        return ConnectResult(outcome='cancelled')
    if outcome.code is None:
        raise MockDaemonError('the callback did not contain a code')
    try:
        token_response = client.post(
            f'{attempt.controller_origin}/v1/auth/token',
            data={
                'grant_type': 'authorization_code',
                'client_id': 'agent-daemon',
                'code': outcome.code,
                'redirect_uri': redirect_uri,
                'code_verifier': verifier,
            },
        )
    except httpx.HTTPError:
        _lose_token_response(attempt)
    if token_response.status_code != 200:
        raise _token_failure(attempt, token_response)
    _accept_token(attempt, token_response)
    return ConnectResult(outcome='connected')


def _handle_device_token_response(
    attempt: _Attempt, response: httpx.Response
) -> tuple[Literal['connected', 'continue', 'slow_down', 'cancelled', 'retry_after'], int | None]:
    if response.status_code == 200:
        _accept_token(attempt, response)
        return 'connected', None
    if response.status_code == 429:
        retry_after = _retry_after(response)
        if retry_after is None:
            raise _http_error('token exchange', response)
        return 'retry_after', retry_after
    if response.status_code != 400:
        raise _http_error('token exchange', response)
    error = _error_code(response)
    if error == 'authorization_pending':
        return 'continue', None
    if error == 'slow_down':
        return 'slow_down', None
    if error == 'access_denied':
        return 'cancelled', None
    raise _token_failure(attempt, response)


def _exchange_device_code(
    attempt: _Attempt,
    *,
    client: httpx.Client,
    sleep: Callable[[float], None],
) -> ConnectResult:
    device_response = client.post(
        f'{attempt.controller_origin}/v1/auth/device',
        data={'client_id': 'agent-daemon', 'registration_request_id': attempt.request_id},
    )
    if device_response.status_code != 200:
        raise _http_error('device login', device_response)
    device = _parse_device_response(device_response)
    print(f'Verification URI: {device.verification_uri}', flush=True)
    print(f'User code: {device.user_code}', flush=True)
    interval = device.interval
    remaining = float(device.expires_in)
    wait = float(interval)
    while True:
        if wait > remaining:
            raise MockDaemonError('the login request expired')
        sleep(wait)
        remaining -= wait
        try:
            token_response = client.post(
                f'{attempt.controller_origin}/v1/auth/token',
                data={
                    'grant_type': DEVICE_CODE_GRANT_TYPE,
                    'client_id': 'agent-daemon',
                    'device_code': device.device_code,
                },
            )
        except httpx.HTTPError:
            _lose_token_response(attempt)
        action, retry_after = _handle_device_token_response(attempt, token_response)
        if action == 'connected':
            return ConnectResult(outcome='connected')
        if action == 'cancelled':
            return ConnectResult(outcome='cancelled')
        if action == 'slow_down':
            interval += DEVICE_CODE_SLOW_DOWN_ADD_SECONDS
        # A rate limit names the next poll's time, so the interval is not waited on top of it.
        wait = float(retry_after if retry_after is not None else interval)


def connect(
    *,
    server: str,
    profile: str = 'default',
    home: Path | None = None,
    open_browser: bool = True,
    device_code: bool = False,
    resume: bool = False,
    replace: bool = False,
    new: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    held: bool = False,
    stop_event: threading.Event | None = None,
) -> ConnectResult:
    """Register or re-authenticate this PC.

    ``held`` says the caller already holds the profile lock. Setting ``stop_event`` keeps the browser closed and
    ends the wait for its approval; an approval that has arrived is still exchanged and saved.
    """
    if sum((new, replace, resume)) > 1:
        raise MockDaemonError('only one of new, replace and resume can be given')
    paths = profile_paths(profile, home=home)
    controller_origin = normalize_origin(server)
    with nullcontext() if held else ProfileLock(paths):
        state = load_state(paths)
        previous_origin = state.get('server_origin')
        if isinstance(previous_origin, str) and previous_origin != controller_origin:
            state.pop('registration', None)
            state.pop('previous_request_id', None)
        state['server_origin'] = controller_origin
        device_id = persistent_device_id(paths, state)
        resume = resume or (not new and not replace and _has_login_to_resume(state))
        if not resume:
            state.pop('previous_request_id', None)
        write_state(paths, state)
        scene = read_scene(paths)
        intent = 'resume' if resume else 'replace' if replace else 'register'
        login_method = 'device_code' if device_code else 'browser'
        known_registration = None
        previous_request_id = None
        headers: dict[str, str] = {}
        if resume:
            known_registration, previous_request_id = _resume_reference(state)
            if known_registration is not None:
                headers = _credential_headers(state)
        observed_at = datetime.now(UTC)
        timeout = httpx.Timeout(RESPONSE_TIMEOUT_SECONDS)
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
            prepared = client.post(
                f'{controller_origin}/v1/registrations/prepare',
                headers=headers,
                json=_prepare_payload(
                    device_id=device_id,
                    profile=profile,
                    scene=scene,
                    observed_at=observed_at,
                    intent=intent,
                    login_method=login_method,
                    known_registration=known_registration,
                    previous_request_id=previous_request_id,
                ),
            )
            if prepared.status_code != 201:
                raise _http_error('prepare', prepared)
            request_id, expires_at = _parse_prepare_response(prepared)
            attempt = _Attempt(
                paths=paths,
                state=state,
                controller_origin=controller_origin,
                request_id=request_id,
                scene=scene,
                resume=resume,
            )
            if device_code:
                result = _exchange_device_code(attempt, client=client, sleep=sleep)
            else:
                result = _exchange_authorization_code(
                    attempt, client=client, expires_at=expires_at, open_browser=open_browser, stop_event=stop_event
                )
            # Closing the screen that found no registration reads like any other cancellation.
            if resume and result.outcome == 'cancelled':
                return ConnectResult(outcome='cancelled', hint=_CANCELLED_RESUME_HINT)
            return result
