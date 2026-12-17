from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import httpx

from backend.app.console.api.v1.accounts.security import COOKIE_NAME
from backend.app.user.service.passwords import TEMPORARY_ALPHABET
from backend.common.response.contract_error import ContractError
from backend.core import registrar

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from uuid import UUID

ORIGIN = 'https://qarness.example.org'
ORIGIN_HEADER = {'Origin': ORIGIN}
API = '/api/v1/console'
ADMIN_EMAIL = 'owner@example.org'
USER_EMAIL = 'member@example.org'
PASSWORD = 'Fixture input 7!'
NEW_PASSWORD = 'Fixture replacement 9!'


@asynccontextmanager
async def client_for_console() -> AsyncGenerator[httpx.AsyncClient]:
    """Connect to the assembled console with the test origin."""
    app = registrar.register_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        yield client


def assert_contract_error(response: httpx.Response, status: int, code: str) -> None:
    """Validate an account error and verify that it did not issue a cookie."""
    assert response.status_code == status
    assert ContractError.model_validate(response.json()).code == code
    assert response.headers['cache-control'] == 'no-store'
    assert 'set-cookie' not in response.headers


async def log_in(client: httpx.AsyncClient, email: str, password: str) -> httpx.Response:
    """Log in through the actual console endpoint."""
    return await client.post(f'{API}/login', headers=ORIGIN_HEADER, json={'email': email, 'password': password})


def actor_headers(account_id: UUID | str) -> dict[str, str]:
    """Supply the origin and account ID for an authenticated write."""
    return {**ORIGIN_HEADER, 'X-QA-User': str(account_id)}


def session_cookie(token: str) -> dict[str, str]:
    """Send a synthetic session token as the console cookie."""
    return {'Cookie': f'{COOKIE_NAME}={token}'}


async def create_member(
    client: httpx.AsyncClient, administrator: UUID, *, project_ids: list[str] | None = None
) -> dict:
    """Issue an ordinary user account and return its one-time response."""
    response = await client.post(
        f'{API}/users',
        headers=actor_headers(administrator),
        json={'email': USER_EMAIL, 'projectIds': project_ids or []},
    )
    assert response.status_code == 201
    assert response.headers['cache-control'] == 'no-store'
    payload = response.json()
    assert len(payload['temporaryPassword']) == 16
    assert set(payload['temporaryPassword']) <= set(TEMPORARY_ALPHABET)
    return payload
