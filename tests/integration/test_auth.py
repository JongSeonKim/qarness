"""세션과 권한을 실제 PostgreSQL과 콘솔 HTTP 경로에서 확인한다."""

import asyncio
import hashlib
import secrets

from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import httpx
import jwt
import pytest

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from backend.app.user.domain import credentials
from backend.app.user.domain.jwt_codec import ACCESS_TTL, AccessClaims, JwtCodec
from backend.app.user.service.account_service import set_human_access
from backend.common.errors import RequestError
from backend.core.conf import ACCESS_COOKIE, REFRESH_COOKIE
from backend.core.registrar import create_app
from backend.middleware.setup_gate import SETUP_API
from backend.scripts.init_stack import Outcome, init_stack
from tests import stack

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    import asyncpg

    from fastapi import FastAPI

    from backend.core.conf import Settings
    from backend.database.db import Database

pytestmark = [pytest.mark.api, pytest.mark.integration]
PREFIX = '/api/v1/console'
ORIGIN = 'https://127.0.0.1:59010'
EMAIL = 'owner@example.com'
PASSWORD = 'Synthetic1!'


def _client(app: FastAPI, source: str = '192.0.2.1') -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(source, 12345))
    return httpx.AsyncClient(transport=transport, base_url=ORIGIN, headers={'Origin': ORIGIN})


@pytest.fixture
async def pending(settings: Settings, tmp_path: Path) -> str:
    """설정을 마치기 전의 설치 행과 시험용 비밀을 준비한다."""
    secret = tmp_path / 'setup_secret'
    stack.new_setup_secret(secret)
    assert await init_stack(settings, secret_file=secret) is Outcome.installed
    return secret.read_text().strip()


@pytest.fixture
async def auth_app(settings: Settings, pending: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FastAPI]:
    """설정 API로 관리자를 만든 뒤 로그인 경로가 열려 있는 앱을 제공한다."""
    hasher = PasswordHash((Argon2Hasher(time_cost=1, memory_cost=64),))
    monkeypatch.setattr(credentials, '_password_hash', hasher)
    monkeypatch.setattr(credentials, '_dummy_password_hash', hasher.hash('dummy-test-value'))
    app = create_app(settings.model_copy(update={'PUBLIC_ORIGIN': ORIGIN}))
    async with app.router.lifespan_context(app), _client(app) as client:
        response = await client.post(SETUP_API, json={'setupSecret': pending, 'email': EMAIL, 'password': PASSWORD})
        assert response.status_code == 201
        yield app


async def _login(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post(PREFIX + '/login', json={'email': ' OWNER@EXAMPLE.COM ', 'password': PASSWORD})


def _write_headers(login: httpx.Response) -> dict[str, str]:
    return {'X-QA-User': login.json()['accountId']}


def _cookies(response: httpx.Response) -> SimpleCookie:
    cookies: SimpleCookie = SimpleCookie()
    for header in response.headers.get_list('set-cookie'):
        cookies.load(header)
    return cookies


async def test_auth_routes_wait_for_closed_installation(settings: Settings, tmp_path: Path) -> None:
    """설치 상태가 없거나 pending이면 실제 인증 라우트가 503 또는 409를 돌려준다."""
    app = create_app(settings.model_copy(update={'PUBLIC_ORIGIN': ORIGIN}))
    paths = [('GET', '/me'), ('POST', '/login'), ('POST', '/refresh'), ('POST', '/logout')]
    async with app.router.lifespan_context(app), _client(app) as client:
        for method, path in paths:
            response = await client.request(method, PREFIX + path)
            assert (response.status_code, response.json()['code']) == (503, 'UNAVAILABLE')

        secret = tmp_path / 'setup_secret'
        stack.new_setup_secret(secret)
        assert await init_stack(settings, secret_file=secret) is Outcome.installed
        for method, path in paths:
            response = await client.request(method, PREFIX + path)
            assert (response.status_code, response.json()['code']) == (409, 'SETUP_REQUIRED')


async def test_login_and_me(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """로그인은 브라우저 인증 쿠키를 발급하고 DB에 갱신 비밀의 digest만 저장한다."""
    async with _client(auth_app) as client:
        response = await _login(client)
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
        cookies = _cookies(response)
        assert set(cookies) == {ACCESS_COOKIE, REFRESH_COOKIE}
        for cookie in cookies.values():
            assert cookie['secure'] and cookie['httponly']
            assert cookie['samesite'].lower() == 'strict'
            assert cookie['path'] == '/'
            assert not cookie['domain']
        assert cookies[ACCESS_COOKIE]['max-age'] == '900'
        assert (
            await pg.fetchval('SELECT digest FROM session')
            == hashlib.sha256(cookies[REFRESH_COOKIE].value.encode()).digest()
        )
        me = await client.get(PREFIX + '/me')
        assert me.status_code == 200
        assert me.headers['cache-control'] == 'no-store'
        assert me.json() == response.json()
        assert me.json()['email'] == EMAIL
        assert me.json()['roles'] == ['admin']
        assert 'console.user.manage' in me.json()['permissions']


async def test_login_failures_and_limit(auth_app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """알 수 없는 이메일과 틀린 암호는 더미 또는 실제 Argon2 검증을 거쳐 같은 오류를 받는다."""
    verified_hashes: list[str] = []
    verify = credentials._password_hash.verify

    def track(password: bytes, stored_hash: str) -> bool:
        verified_hashes.append(stored_hash)
        return verify(password, stored_hash)

    monkeypatch.setattr(credentials._password_hash, 'verify', track)
    async with _client(auth_app) as client:
        denied = await client.post(PREFIX + '/login', headers={'Origin': 'https://example.com'}, content=b'{')
        assert (denied.status_code, denied.json()['code']) == (403, 'ORIGIN_MISMATCH')
        wrong = await client.post(PREFIX + '/login', json={'email': EMAIL, 'password': 'wrong'})
        absent = await client.post(PREFIX + '/login', json={'email': 'unknown@example.com', 'password': 'wrong'})
        assert wrong.status_code == absent.status_code == 401
        assert wrong.json() == absent.json()
        assert wrong.json()['code'] == 'INVALID_CREDENTIALS'
        assert not wrong.cookies and not absent.cookies
        assert len(verified_hashes) == 2
        assert verified_hashes[0] != credentials._dummy_password_hash == verified_hashes[1]
        for _ in range(3):
            assert (await client.post(PREFIX + '/login', json={})).status_code == 422
        limited = await _login(client)
        assert (limited.status_code, limited.json()['code']) == (429, 'RATE_LIMITED')
        assert int(limited.headers['retry-after']) > 0


@pytest.mark.parametrize('path', ['/refresh', '/logout'])
async def test_session_write_checks(auth_app: FastAPI, path: str) -> None:
    """인증된 세션에도 출처 불일치와 누락·불일치·중복 사용자 헤더를 거절한다."""
    async with _client(auth_app) as client:
        login = await _login(client)
        account_id = login.json()['accountId']
        client.headers.clear()
        for headers, code in [
            ([('X-QA-User', account_id)], 'ORIGIN_MISMATCH'),
            ([('Origin', 'https://example.com'), ('X-QA-User', account_id)], 'ORIGIN_MISMATCH'),
            ([('Origin', ORIGIN)], 'SESSION_USER_MISMATCH'),
            ([('Origin', ORIGIN), ('X-QA-User', str(uuid4()))], 'SESSION_USER_MISMATCH'),
            ([('Origin', ORIGIN), ('X-QA-User', account_id), ('X-QA-User', account_id)], 'SESSION_USER_MISMATCH'),
        ]:
            response = await client.post(PREFIX + path, headers=headers)
            assert (response.status_code, response.json()['code']) == (403, code)
        assert (
            await client.post(PREFIX + path, headers={'Origin': ORIGIN, 'X-QA-User': account_id})
        ).status_code == 204


async def test_refresh_rotation_and_logout(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """동시에 같은 비밀을 보내도 한 번만 갱신되며 로그아웃은 남은 두 자격을 철회한다."""
    async with _client(auth_app) as client:
        login = await _login(client)
        old_refresh = login.cookies[REFRESH_COOKIE]
        tab = _write_headers(login)
        sid = await pg.fetchval('SELECT id FROM session')
        expires_at = await pg.fetchval('SELECT expires_at FROM session')

        async with _client(auth_app) as other:
            other.cookies.set(REFRESH_COOKIE, old_refresh)
            client.cookies.delete(ACCESS_COOKIE)
            results = await asyncio.gather(
                client.post(PREFIX + '/refresh', headers=tab), other.post(PREFIX + '/refresh', headers=tab)
            )
        assert sorted(response.status_code for response in results) == [204, 401]
        winner = next(response for response in results if response.status_code == 204)
        new_access = winner.cookies[ACCESS_COOKIE]
        new_refresh = winner.cookies[REFRESH_COOKIE]
        assert old_refresh != new_refresh
        row = await pg.fetchrow('SELECT id, digest, expires_at FROM session')
        assert row is not None
        assert (row['id'], row['expires_at']) == (sid, expires_at)
        assert row['digest'] == hashlib.sha256(new_refresh.encode()).digest()

    async with _client(auth_app) as replay, _client(auth_app) as winner_client:
        replay.cookies.set(REFRESH_COOKIE, old_refresh)
        assert (await replay.post(PREFIX + '/refresh', headers=tab)).status_code == 401
        winner_client.cookies.update(winner.cookies)
        assert (await winner_client.get(PREFIX + '/me')).status_code == 200
        logout = await winner_client.post(PREFIX + '/logout', headers=tab)
        assert logout.status_code == 204
        assert not winner_client.cookies
        assert all(cookie['max-age'] == '0' and cookie['secure'] for cookie in _cookies(logout).values())
        assert await pg.fetchval('SELECT revoked_at FROM session WHERE id = $1', sid) is not None
        replay.cookies.set(ACCESS_COOKIE, new_access)
        replay.cookies.set(REFRESH_COOKIE, new_refresh)
        assert (await replay.get(PREFIX + '/me')).status_code == 401
        assert (await replay.post(PREFIX + '/refresh', headers=tab)).status_code == 401


async def test_epoch_bump_revokes_every_session(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """epoch가 바뀌면 두 브라우저의 접근·갱신 자격이 철회되고 새 로그인은 가능하다."""
    async with _client(auth_app) as one, _client(auth_app) as two:
        login = await _login(one)
        assert (await _login(two)).status_code == 200
        await pg.execute('UPDATE account SET session_epoch = session_epoch + 1')
        for client in (one, two):
            assert (await client.get(PREFIX + '/me')).status_code == 401
            assert (await client.post(PREFIX + '/refresh', headers=_write_headers(login))).status_code == 401
        assert (await _login(one)).status_code == 200
        assert (await one.get(PREFIX + '/me')).status_code == 200


async def test_expired_access_can_refresh(auth_app: FastAPI, pg: asyncpg.Connection, settings: Settings) -> None:
    """접근 만료는 401이고 갱신 비밀은 세션 자체가 만료되기 전까지 쓸 수 있다."""
    async with _client(auth_app) as client, _client(auth_app) as expired:
        login = await _login(client)
        sid = await pg.fetchval('SELECT id FROM session')
        assert isinstance(sid, UUID)
        claims = AccessClaims(UUID(login.json()['accountId']), sid, 0)
        access = JwtCodec(settings).encode(claims, datetime.now(UTC) - ACCESS_TTL - timedelta(seconds=1))
        expired.cookies.set(ACCESS_COOKIE, access)
        expired.cookies.set(REFRESH_COOKIE, login.cookies[REFRESH_COOKIE])
        assert (await expired.get(PREFIX + '/me')).status_code == 401
        assert (await expired.post(PREFIX + '/refresh', headers=_write_headers(login))).status_code == 204
        await pg.execute(
            "UPDATE session SET created_at = now() - interval '2 days', expires_at = now() - interval '1 day'"
        )
        assert (await expired.get(PREFIX + '/me')).status_code == 401
        assert (await expired.post(PREFIX + '/refresh', headers=_write_headers(login))).status_code == 401


async def test_permission_deny_wins_on_existing_session(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """권한은 DB의 현재 역할 허용과 개별 거부에 따라 기존 세션에서도 즉시 바뀐다."""
    async with _client(auth_app) as client:
        login = await _login(client)
        await pg.execute(
            "INSERT INTO account_permission (account_id, code, effect) VALUES ($1, 'console.user.manage', 'deny')",
            UUID(login.json()['accountId']),
        )
        current = await client.get(PREFIX + '/me')
        assert current.status_code == 200
        assert 'console.user.manage' not in current.json()['permissions']
        assert 'console.system.read' in current.json()['permissions']


async def test_last_admin_stays_active_under_concurrent_changes(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """서로 다른 관리자의 강등과 비활성화가 경합해도 활성 관리자 한 명이 남는다."""
    first = await pg.fetchval('SELECT admin_id FROM installation')
    second = await pg.fetchval(
        "INSERT INTO account (kind, email_norm, password_hash) VALUES ('human', 'other@example.com', 'x') RETURNING id"
    )
    assert isinstance(first, UUID) and isinstance(second, UUID)
    await pg.execute("INSERT INTO account_role (account_id, role_code) VALUES ($1, 'admin')", second)
    db: Database = auth_app.state.db

    async def change(account_id: UUID, **kwargs: bool) -> str:
        try:
            async with db.sessions.begin() as session:
                await set_human_access(session, account_id, **kwargs)
        except RequestError as exc:
            return exc.code
        return 'changed'

    results = await asyncio.gather(change(first, admin=False), change(second, active=False))
    assert sorted(results) == ['LAST_ACTIVE_ADMIN', 'changed']
    remaining = await pg.fetchval(
        "SELECT id FROM account JOIN account_role ON id = account_id WHERE role_code = 'admin' AND status = 'active'"
    )
    assert isinstance(remaining, UUID)
    assert await change(remaining, active=False) == 'LAST_ACTIVE_ADMIN'
    assert await change(remaining, admin=False) == 'LAST_ACTIVE_ADMIN'


@pytest.mark.isolation
async def test_synthetic_legacy_credentials_and_audit(
    auth_app: FastAPI, pg: asyncpg.Connection, settings: Settings
) -> None:
    """합성 58010 자격 네 종류는 거절되고 감사는 출처별로 제한되며 관리자와 비밀은 그대로다."""
    accounts = await pg.fetch('SELECT * FROM account')
    async with _client(auth_app) as valid_client:
        valid = await _login(valid_client)
        assert valid.status_code == 200
        assert (await valid_client.get(PREFIX + '/me')).status_code == 200
    sessions = await pg.fetch('SELECT * FROM session')
    access, refresh = valid.cookies[ACCESS_COOKIE], valid.cookies[REFRESH_COOKIE]
    header = jwt.get_unverified_header(access)
    payload = jwt.decode(access, options={'verify_signature': False})
    legacy = {**payload, 'iss': 'qarness:synthetic-instance', 'aud': 'qarness:console'}
    wrong_key = jwt.encode({**legacy, 'sub': 1}, secrets.token_bytes(32), algorithm='HS256', headers=header)
    right_key = jwt.encode(legacy, settings.jwt_signing_key.get_secret_value(), algorithm='HS256', headers=header)
    cases = [
        {'Cookie': f'qarness_access={access}; qarness_refresh={refresh}'},
        {'Cookie': f'{ACCESS_COOKIE}={wrong_key}'},
        {'Cookie': f'{ACCESS_COOKIE}={right_key}'},
        {'Authorization': 'Bearer qtk_synthetic'},
    ]
    for index, headers in enumerate(cases, 1):
        async with _client(auth_app, f'192.0.2.{index}') as client:
            responses = await asyncio.gather(*(client.get(PREFIX + '/me', headers=headers) for _ in range(3)))
            for response in responses:
                assert (response.status_code, response.json()['code']) == (401, 'SESSION_REQUIRED')
                assert not response.cookies
    assert await pg.fetch('SELECT * FROM account') == accounts
    assert await pg.fetch('SELECT * FROM session') == sessions
    audit = await pg.fetch(
        "SELECT actor_id, subject_id, metadata FROM audit WHERE event = 'auth.legacy_credential_rejected'"
    )
    assert {row['metadata'] for row in audit} == {
        '{"source": "' + hashlib.sha256(f'192.0.2.{index}'.encode()).hexdigest() + '"}'
        for index in range(1, len(cases) + 1)
    }
    assert len(audit) == len(cases)
    assert all(row['actor_id'] is None and row['subject_id'] is None for row in audit)
