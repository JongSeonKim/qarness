import base64
import json

from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI
from jsonschema import Draft202012Validator

from backend.app.daemon.api.router import include_routers
from tests.support.console_accounts import API

if TYPE_CHECKING:
    import httpx


FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/daemon'
SAMPLES = json.loads((FIXTURES / 'registration-browser.json').read_text(encoding='utf-8'))['samples']
REDIRECT_URI = SAMPLES['redirect_uri']
STATE = SAMPLES['state']
VERIFIER = SAMPLES['code_verifier']
CHALLENGE = SAMPLES['code_challenge']
# The moment the examples start from.
START = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)


def load_example(name: str) -> dict:
    """Read one of the daemon example files."""
    return json.loads((FIXTURES / name).read_text(encoding='utf-8'))


def example_step(name: str, step_id: str) -> dict:
    """Read one step of an example file."""
    return next(step for step in load_example(name)['steps'] if step['id'] == step_id)


@cache
def _daemon_openapi() -> dict:
    app = FastAPI()
    include_routers(app)
    return app.openapi()


def assert_declared_error(response: httpx.Response) -> None:
    """Check an error body against the schema its PC control operation publishes for that status."""
    openapi = _daemon_openapi()
    operation = openapi['paths'][response.request.url.path][response.request.method.lower()]
    schema = operation['responses'][str(response.status_code)]['content']['application/json']['schema']
    Draft202012Validator(schema | {'components': openapi['components']}).validate(response.json())


def contract_time(value: datetime) -> str:
    """Format a contract time with millisecond precision."""
    utc = value.astimezone(UTC)
    return f'{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z'


def prepare_payload(
    *,
    observed_at: datetime,
    device_id: str = 'D2',
    device_name: str = '모의 · Desk 2',
    os: str = 'macos',
    arch: str = 'arm64',
    intent: str = 'register',
    login_method: str = 'browser',
    ready: bool = True,
    reason: str | None = None,
    observed_text: str | None = None,
) -> dict:
    """Build a prepare request body from the shared browser example."""
    return {
        'intent': intent,
        'login_method': login_method,
        'device_id': device_id,
        'device_name': device_name,
        'os': os,
        'arch': arch,
        'observed_at': observed_text or contract_time(observed_at),
        'isolation': {'mode': 'process', 'ready': ready, 'reason': reason},
    }


async def prepare(
    client: httpx.AsyncClient,
    clock: list[datetime],
    *,
    device_id: str = 'D2',
    device_name: str = '모의 · Desk 2',
    os: str = 'macos',
    arch: str = 'arm64',
    intent: str = 'register',
    login_method: str = 'browser',
    ready: bool = True,
    reason: str | None = None,
    observed_text: str | None = None,
) -> httpx.Response:
    """Send a prepare request with the given clock and device fields."""
    return await client.post(
        '/v1/registrations/prepare',
        json=prepare_payload(
            observed_at=clock[0],
            device_id=device_id,
            device_name=device_name,
            os=os,
            arch=arch,
            intent=intent,
            login_method=login_method,
            ready=ready,
            reason=reason,
            observed_text=observed_text,
        ),
    )


def authorization_form(
    request_id: str,
    *,
    redirect_uri: str = REDIRECT_URI,
    state: str = STATE,
    code_challenge: str = CHALLENGE,
) -> dict[str, str]:
    """Build the authorize form for a prepared request."""
    return {
        'registration_request_id': request_id,
        'response_type': 'code',
        'client_id': 'agent-daemon',
        'redirect_uri': redirect_uri,
        'response_mode': 'form_post',
        'state': state,
        'code_challenge': code_challenge,
        'code_challenge_method': 'S256',
    }


def token_form(
    code: str,
    *,
    redirect_uri: str = REDIRECT_URI,
    verifier: str = VERIFIER,
    grant_type: str = 'authorization_code',
) -> dict[str, str]:
    """Build the authorization code token form."""
    return {
        'grant_type': grant_type,
        'client_id': 'agent-daemon',
        'code': code,
        'redirect_uri': redirect_uri,
        'code_verifier': verifier,
    }


async def authorize(
    client: httpx.AsyncClient,
    request_id: str,
    *,
    redirect_uri: str = REDIRECT_URI,
    state: str = STATE,
    code_challenge: str = CHALLENGE,
) -> httpx.Response:
    """Submit the authorize form for a prepared request."""
    return await client.post(
        '/v1/auth/authorize',
        data=authorization_form(request_id, redirect_uri=redirect_uri, state=state, code_challenge=code_challenge),
    )


async def approve(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    request_id: str,
    expected_generation: int,
) -> httpx.Response:
    """Approve a request as the signed-in person."""
    return await client.post(
        f'{API}/daemon/pairings/{request_id}/approve',
        headers=headers,
        json={'expectedGeneration': expected_generation},
    )


def device_form(request_id: str) -> dict[str, str]:
    """Build the device login form for a prepared request."""
    return {'client_id': 'agent-daemon', 'registration_request_id': request_id}


def device_token_form(device_code: str) -> dict[str, str]:
    """Build the device-code token exchange form."""
    return {
        'grant_type': 'urn:ietf:params:oauth:grant-type:device_code',
        'client_id': 'agent-daemon',
        'device_code': device_code,
    }


def substitute(value: object, bindings: dict[str, object]) -> object:
    """Replace ``${name}`` placeholders in an example payload with test values."""
    if isinstance(value, str):
        result = value
        for name, replacement in bindings.items():
            result = result.replace(f'${{{name}}}', str(replacement))
        return result
    if isinstance(value, list):
        return [substitute(item, bindings) for item in value]
    if isinstance(value, dict):
        return {key: substitute(item, bindings) for key, item in value.items()}
    return value


def pkce_challenge(verifier: str) -> str:
    """Derive the S256 challenge from a PKCE verifier."""
    digest = sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


def read_cookie(headers: dict[str, str]) -> dict[str, str]:
    """Keep only the session cookie for a console read."""
    return {'Cookie': headers['Cookie']}


@dataclass(frozen=True, slots=True)
class StartedPairing:
    request_id: str
    redirect_uri: str
    verifier: str
    code_challenge: str

    def token_data(self, code: str) -> dict[str, str]:
        return token_form(code, redirect_uri=self.redirect_uri, verifier=self.verifier)


async def start_authorized_request(
    client: httpx.AsyncClient,
    clock: list[datetime],
    *,
    device_id: str = 'D2',
    device_name: str = '모의 · Desk 2',
    os: str = 'macos',
    arch: str = 'arm64',
    redirect_uri: str = REDIRECT_URI,
    state: str = STATE,
    verifier: str = VERIFIER,
    code_challenge: str | None = None,
    prepare_clock: datetime | None = None,
) -> StartedPairing:
    """Prepare and authorize a request, returning its token form inputs."""
    if prepare_clock is not None:
        clock[0] = prepare_clock
    prepared = await prepare(client, clock, device_id=device_id, device_name=device_name, os=os, arch=arch)
    assert prepared.status_code == 201, prepared.text
    request_id = prepared.json()['registration_request_id']
    if code_challenge is None:
        code_challenge = pkce_challenge(verifier)
    authorized = await authorize(
        client, request_id, redirect_uri=redirect_uri, state=state, code_challenge=code_challenge
    )
    assert authorized.status_code == 303, authorized.text
    return StartedPairing(request_id, redirect_uri, verifier, code_challenge)
