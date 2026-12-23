"""Browser login connect flow for the mock daemon."""

import base64
import platform
import re
import secrets
import webbrowser

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal

import httpx

from qarness_mock_daemon.callback import CallbackListener
from qarness_mock_daemon.constants import (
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
    load_state,
    persistent_device_id,
    profile_paths,
    read_scene,
    write_state,
)

_TIME_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$')
_ERROR_CODE_PATTERN = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
_OS_NAMES = {'darwin': 'macos', 'linux': 'linux', 'windows': 'windows'}
_ARCH_NAMES = {'aarch64': 'arm64', 'amd64': 'x64', 'arm64': 'arm64', 'x86_64': 'x64'}


@dataclass(frozen=True, slots=True)
class ConnectResult:
    outcome: Literal['connected', 'cancelled']


def format_contract_time(value: datetime) -> str:
    utc = value.astimezone(UTC)
    return f'{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z'


def platform_os() -> str:
    system = platform.system().lower()
    return _OS_NAMES.get(system, system or 'unknown')[:64]


def platform_arch() -> str:
    machine = platform.machine().lower()
    return _ARCH_NAMES.get(machine, machine or 'unknown')[:64]


def _prepare_payload(
    *,
    device_id: str,
    profile: str,
    scene: str,
    observed_at: datetime,
) -> dict[str, object]:
    ready = scene != 'not-ready'
    return {
        'intent': 'register',
        'login_method': 'browser',
        'device_id': device_id,
        'device_name': f'{DEVICE_NAME_PREFIX}{profile}',
        'os': platform_os(),
        'arch': platform_arch(),
        'observed_at': format_contract_time(observed_at),
        'isolation': {
            'mode': 'process',
            'ready': ready,
            'reason': None if ready else NOT_READY_REASON,
        },
    }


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


def connect(
    *,
    server: str,
    profile: str = 'default',
    home: Path | None = None,
    open_browser: bool = True,
) -> ConnectResult:
    paths = profile_paths(profile, home=home)
    controller_origin = normalize_origin(server)
    with ProfileLock(paths):
        state = load_state(paths)
        previous_origin = state.get('server_origin')
        if isinstance(previous_origin, str) and previous_origin != controller_origin:
            state.pop('registration', None)
        state['server_origin'] = controller_origin
        device_id = persistent_device_id(paths, state)
        write_state(paths, state)
        scene = read_scene(paths)
        observed_at = datetime.now(UTC)
        timeout = httpx.Timeout(RESPONSE_TIMEOUT_SECONDS)
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
            prepared = client.post(
                f'{controller_origin}/v1/registrations/prepare',
                json=_prepare_payload(
                    device_id=device_id,
                    profile=profile,
                    scene=scene,
                    observed_at=observed_at,
                ),
            )
            if prepared.status_code != 201:
                raise _http_error('prepare', prepared)
            request_id, expires_at = _parse_prepare_response(prepared)

            state_secret = _new_state()
            verifier = _new_verifier()
            challenge = _pkce_challenge(verifier)
            listener = CallbackListener(
                controller_origin=controller_origin,
                request_id=request_id,
                expected_state=state_secret,
            )
            redirect_uri = f'http://127.0.0.1:{listener.port}/callback'
            page = render_start_page(
                controller_origin=controller_origin,
                registration_request_id=request_id,
                redirect_uri=redirect_uri,
                state=state_secret,
                code_challenge=challenge,
            )
            with listener, StartPageServer(page=page) as start_page:
                print(f'Start URL: {start_page.url}', flush=True)
                if open_browser:
                    webbrowser.open(start_page.url)
                outcome = listener.wait(_wait_timeout(expires_at))
            if outcome is None:
                raise MockDaemonError('the login request expired')
            if outcome.error == 'access_denied':
                return ConnectResult(outcome='cancelled')
            if outcome.code is None:
                raise MockDaemonError('the callback did not contain a code')
            token_response = client.post(
                f'{controller_origin}/v1/auth/token',
                data={
                    'grant_type': 'authorization_code',
                    'client_id': 'agent-daemon',
                    'code': outcome.code,
                    'redirect_uri': redirect_uri,
                    'code_verifier': verifier,
                },
            )
            if token_response.status_code != 200:
                raise _http_error('token exchange', token_response)
            registration = _parse_token_response(token_response)
            state['server_origin'] = controller_origin
            state['device_id'] = device_id
            state['registration'] = registration
            write_state(paths, state)
            return ConnectResult(outcome='connected')
