"""PostgreSQL과 새 API 프로세스에서 첫 관리자 설정을 검증한다."""

import asyncio
import hashlib
import json

from contextlib import AsyncExitStack
from typing import TYPE_CHECKING

import httpx
import pytest

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from sqlalchemy.exc import IntegrityError

from backend.app.console.api import setup_limit
from backend.app.user.domain import credentials
from backend.core.registrar import create_app
from backend.middleware.setup_gate import SETUP_API
from backend.scripts.init_stack import Outcome, ReplaceRefusedError, init_stack
from tests import stack

if TYPE_CHECKING:
    from pathlib import Path

    import asyncpg

    from fastapi import FastAPI

    from backend.core.conf import Settings

pytestmark = [pytest.mark.api, pytest.mark.integration]
EMAIL = '  OWNER@xn--bcher-kva.de '
PASSWORD = 'A1!🦊🦊🦊🦊🦊'


@pytest.fixture
async def payload(settings: Settings, tmp_path: Path) -> dict[str, str]:
    """일회성 비밀로 새 설치를 준비하고 유효한 설정 요청을 만든다."""
    secret_file = tmp_path / 'setup_secret'
    stack.new_setup_secret(secret_file)
    assert await init_stack(settings, secret_file=secret_file) is Outcome.installed
    return {'setupSecret': secret_file.read_text().strip(), 'email': EMAIL, 'password': PASSWORD}


@pytest.fixture(autouse=True)
def fast_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    """통합 시험의 Argon2 비용만 줄인다."""
    monkeypatch.setattr(credentials, '_password_hash', PasswordHash((Argon2Hasher(time_cost=1, memory_cost=64),)))


def _assert_error(response: httpx.Response, status: int, code: str, *, retryable: bool = False) -> None:
    assert response.status_code == status
    assert response.headers['cache-control'] == 'no-store'
    body = response.json()
    assert set(body) == {'code', 'reason', 'retryable'}
    assert body['code'] == code
    assert body['reason']
    assert body['retryable'] is retryable


def _client(app: FastAPI, settings: Settings, *, ip: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(ip, 12345)),
        base_url=settings.PUBLIC_ORIGIN,
        headers={'Origin': settings.PUBLIC_ORIGIN},
    )


async def test_unknown_installation_recovers_after_init(settings: Settings, tmp_path: Path) -> None:
    """설치 상태를 모를 때는 503을 돌려주고 같은 앱에서 초기화 직후 설정을 받을 수 있다."""
    secret_file = tmp_path / 'setup_secret'
    stack.new_setup_secret(secret_file)
    data = {'setupSecret': secret_file.read_text().strip(), 'email': EMAIL, 'password': PASSWORD}

    async with stack.running_app(settings) as client:
        headers = {'Origin': settings.PUBLIC_ORIGIN}
        response = await client.post(SETUP_API, json=data, headers=headers)
        _assert_error(response, 503, 'UNAVAILABLE', retryable=True)
        assert await init_stack(settings, secret_file=secret_file) is Outcome.installed
        assert (await client.post(SETUP_API, json=data, headers=headers)).status_code == 201


@pytest.mark.parametrize(
    'origins',
    [[], ['https://example.com'], ['http://127.0.0.1:59010/'], ['http://127.0.0.1:59010'] * 2],
    ids=['missing', 'different', 'trailing-slash', 'duplicate'],
)
async def test_origin_precedes_parsing_and_rate_limit(
    settings: Settings, payload: dict[str, str], origins: list[str]
) -> None:
    """Origin이 정확히 하나이고 설정값과 같아야 한다. Origin 거절은 요청 한도를 소모하지 않는다."""
    async with stack.running_app(settings) as client:
        for _ in range(6):
            response = await client.post(
                SETUP_API,
                content=b'{',
                headers=[('content-type', 'application/json'), *[('origin', origin) for origin in origins]],
            )
            _assert_error(response, 403, 'ORIGIN_MISMATCH')

        assert (
            await client.post(SETUP_API, json=payload, headers={'Origin': settings.PUBLIC_ORIGIN})
        ).status_code == 201


@pytest.mark.parametrize(
    'changed',
    [
        {'setupSecret': 'A' * 42},
        {'setupSecret': 'A' * 42 + '='},
        {'setupSecret': 'A' * 42 + 'B'},
        {'email': 'invalid'},
        {'email': 123},
        {'password': 'A1!🦊🦊🦊🦊'},
        {'password': 'Ä1!abcdefgh'},
        {'password': 'Aa１!abcdefgh'},
        {'password': 'Aa1　abcdefgh'},
        {'password': 'Aa1!abc\ud800'},
        {'role': 'admin'},
    ],
)
async def test_invalid_payload(settings: Settings, payload: dict[str, str], changed: dict[str, object]) -> None:
    """형식, 암호 규칙, 타입, 추가 필드를 검증하고 오류 응답에 입력값을 담지 않는다."""
    async with stack.running_app(settings) as client:
        response = await client.post(
            SETUP_API,
            content=json.dumps({**payload, **changed}),
            headers={'Origin': settings.PUBLIC_ORIGIN, 'Content-Type': 'application/json'},
        )
    _assert_error(response, 422, 'INVALID_PAYLOAD')
    assert payload['setupSecret'] not in response.text
    assert PASSWORD not in response.text


@pytest.mark.parametrize('body', [b'{', b'{"email":"\xff"}', b'null', b'{}'])
async def test_invalid_json(settings: Settings, payload: dict[str, str], body: bytes) -> None:
    """JSON 파싱 오류와 객체 전체가 비어 있는 경우에도 계약 오류 본문을 돌려준다."""
    async with stack.running_app(settings) as client:
        response = await client.post(
            SETUP_API, content=body, headers={'Origin': settings.PUBLIC_ORIGIN, 'Content-Type': 'application/json'}
        )
    _assert_error(response, 422, 'INVALID_PAYLOAD')


async def test_wrong_secret_skips_argon2(
    settings: Settings, pg: asyncpg.Connection, payload: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """형식이 유효한 다른 비밀은 거절 감사 한 건만 쓰고 암호 해시를 계산하지 않는다."""

    def unexpected_hash(password: str) -> str:
        pytest.fail('비밀을 확인하기 전에 Argon2가 호출됐다')

    monkeypatch.setattr(credentials, 'hash_password', unexpected_hash)
    before = await pg.fetchrow('SELECT * FROM installation')
    stack.new_setup_secret(wrong := tmp_path / 'wrong')

    async with stack.running_app(settings) as client:
        response = await client.post(
            SETUP_API,
            json={**payload, 'setupSecret': wrong.read_text().strip()},
            headers={'Origin': settings.PUBLIC_ORIGIN},
        )
    _assert_error(response, 403, 'INVALID_SETUP_SECRET')
    assert await pg.fetchrow('SELECT * FROM installation') == before
    assert before is not None and before['state'] == 'pending'
    assert await pg.fetchval('SELECT count(*) FROM account') == 0
    assert await pg.fetchval("SELECT count(*) FROM audit WHERE event = 'setup.rejected'") == 1
    assert await pg.fetchval("SELECT metadata->>'reason' FROM audit WHERE event = 'setup.rejected'") == (
        'INVALID_SETUP_SECRET'
    )


async def test_sliding_rate_limits(
    settings: Settings, payload: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """IP당 5건, 전체 30건을 받고 10분이 지난 접수 건을 빼면 다시 요청을 받는다."""
    now = 1_000.0
    monkeypatch.setattr(setup_limit, 'monotonic', lambda: now)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        for index in range(6):
            async with _client(app, settings, ip=f'192.0.2.{index + 1}') as client:
                for _ in range(5):
                    response = await client.post(SETUP_API, json={})
                    _assert_error(response, 422, 'INVALID_PAYLOAD')
                response = await client.post(SETUP_API, json={})
                _assert_error(response, 429, 'RATE_LIMITED', retryable=True)
                assert response.headers['Retry-After'] == '600'

        async with _client(app, settings, ip='192.0.2.7') as client:
            now += 599.75
            response = await client.post(SETUP_API, json={})
            _assert_error(response, 429, 'RATE_LIMITED', retryable=True)
            assert response.headers['Retry-After'] == '1'

            now += 0.25
            response = await client.post(SETUP_API, json={})
            _assert_error(response, 422, 'INVALID_PAYLOAD')


async def _wait_for_setup_locks(pg: asyncpg.Connection, count: int) -> None:
    # PostgreSQL의 대기는 Python 이벤트로 알 수 없다. 잠금을 잡은 트랜잭션에서 최신 통계를 읽는다.
    async with asyncio.timeout(10):
        while True:
            await pg.execute('SELECT pg_stat_clear_snapshot()')
            waiting = await pg.fetchval(
                """SELECT count(*) FROM pg_stat_activity
                   WHERE datname = current_database() AND wait_event_type = 'Lock'
                     AND query LIKE '%FOR UPDATE%'""",
            )
            if isinstance(waiting, int) and waiting >= count:
                return
            await asyncio.sleep(0.01)


@pytest.mark.parametrize('requests', [2, 10])
async def test_concurrent_setup(
    settings: Settings, pg: asyncpg.Connection, payload: dict[str, str], requests: int, tmp_path: Path
) -> None:
    """모든 동시 요청이 설치 행 잠금을 기다려도 관리자 한 명과 완료 감사 한 건만 커밋된다."""
    app = create_app(settings)
    async with app.router.lifespan_context(app), AsyncExitStack() as clients:
        # 한 IP당 최대 5건을 보내 요청률 제한과 행 잠금 검사를 분리한다.
        peers = [
            await clients.enter_async_context(_client(app, settings, ip=f'192.0.2.{index + 1}'))
            for index in range((requests + 4) // 5)
        ]
        async with asyncio.TaskGroup() as group:
            async with pg.transaction():
                await pg.execute('SELECT * FROM installation FOR UPDATE')
                tasks = [
                    group.create_task(peers[index // 5].post(SETUP_API, json=payload)) for index in range(requests)
                ]
                await _wait_for_setup_locks(pg, requests)
                assert await pg.fetchval('SELECT count(*) FROM account') == 0

        responses = [task.result() for task in tasks]
        successful = [response for response in responses if response.status_code == 201]
        assert len(successful) == 1
        assert successful[0].content == b''
        assert successful[0].headers['cache-control'] == 'no-store'
        assert 'set-cookie' not in successful[0].headers
        for response in responses:
            if response is not successful[0]:
                _assert_error(response, 409, 'SETUP_CLOSED')
        assert app.state.setup_closed is True

    accounts = await pg.fetch('SELECT * FROM account')
    assert len(accounts) == 1
    admin = accounts[0]
    assert (admin['kind'], admin['email_norm'], admin['status']) == ('human', 'owner@bücher.de', 'active')
    assert credentials.verify_password(PASSWORD, admin['password_hash'])
    roles = await pg.fetch('SELECT account_id, role_code FROM account_role')
    assert [tuple(role.values()) for role in roles] == [(admin['id'], 'admin')]
    installation = await pg.fetchrow('SELECT state, setup_digest, admin_id, completed_at FROM installation')
    assert installation is not None
    assert (installation['state'], installation['setup_digest'], installation['admin_id']) == (
        'closed',
        None,
        admin['id'],
    )
    assert installation['completed_at'] is not None
    audits = await pg.fetch("SELECT subject_id FROM audit WHERE event = 'setup.completed'")
    assert [audit['subject_id'] for audit in audits] == [admin['id']]
    assert await pg.fetchval('SELECT count(*) FROM session') == 0

    stack.new_setup_secret(fresh := tmp_path / 'fresh')
    assert await init_stack(settings, secret_file=fresh) is Outcome.closed
    with pytest.raises(ReplaceRefusedError):
        await init_stack(settings, secret_file=fresh, replace=True)

    async with stack.running_app(settings) as restarted:
        for path in ('/setup', '/setup/again', SETUP_API, SETUP_API + '/again'):
            assert (await restarted.get(path)).status_code == 404
        for secret in (payload['setupSecret'], fresh.read_text().strip()):
            retry = await restarted.post(
                SETUP_API,
                json={**payload, 'setupSecret': secret, 'email': 'owner@bücher.de', 'password': 'Different1!'},
                headers={'Origin': settings.PUBLIC_ORIGIN},
            )
            _assert_error(retry, 409, 'SETUP_CLOSED')

    assert await pg.fetch('SELECT * FROM account') == accounts
    assert await pg.fetch('SELECT account_id, role_code FROM account_role') == roles
    assert await pg.fetchrow('SELECT state, setup_digest, admin_id, completed_at FROM installation') == installation
    assert await pg.fetch("SELECT subject_id FROM audit WHERE event = 'setup.completed'") == audits


@pytest.mark.parametrize('status', ['active', 'disabled'])
async def test_existing_account_is_preserved(
    settings: Settings, pg: asyncpg.Connection, payload: dict[str, str], status: str
) -> None:
    """설치가 pending이어도 같은 정규화 주소의 기존 계정은 덮어쓰거나 승격하지 않는다."""
    await pg.execute(
        "INSERT INTO account (kind, email_norm, password_hash, status) VALUES ('human', 'owner@bücher.de', 'old', $1)",
        status,
    )
    accounts = await pg.fetch('SELECT * FROM account')
    installation = await pg.fetchrow('SELECT * FROM installation')

    async with stack.running_app(settings) as client:
        response = await client.post(SETUP_API, json=payload, headers={'Origin': settings.PUBLIC_ORIGIN})
    _assert_error(response, 409, 'SETUP_CLOSED')
    assert await pg.fetch('SELECT * FROM account') == accounts
    assert await pg.fetchrow('SELECT * FROM installation') == installation
    assert await pg.fetchval('SELECT count(*) FROM account_role') == 0
    assert await pg.fetchval("SELECT count(*) FROM audit WHERE event = 'setup.completed'") == 0


async def test_secret_rotation_while_waiting_for_lock(
    settings: Settings, pg: asyncpg.Connection, payload: dict[str, str], tmp_path: Path
) -> None:
    """미리 확인을 통과했어도 행 잠금을 기다리는 동안 비밀이 교체되면 커밋하지 않는다."""
    new_secret = stack.new_setup_secret(_fresh := tmp_path / 'fresh')
    digest = hashlib.sha256(new_secret).digest()

    async with stack.running_app(settings) as client, asyncio.TaskGroup() as group:
        async with pg.transaction():
            await pg.execute('UPDATE installation SET setup_digest = $1', digest)
            task = group.create_task(client.post(SETUP_API, json=payload, headers={'Origin': settings.PUBLIC_ORIGIN}))
            await _wait_for_setup_locks(pg, 1)

    _assert_error(task.result(), 409, 'SETUP_CLOSED')
    assert await pg.fetchval('SELECT setup_digest FROM installation') == digest
    assert await pg.fetchval('SELECT count(*) FROM account') == 0


async def test_completion_audit_failure_rolls_back(
    settings: Settings, pg: asyncpg.Connection, payload: dict[str, str]
) -> None:
    """완료 감사 적재에 실패하면 계정, 역할, 설치 상태를 되돌리고 같은 요청을 다시 처리할 수 있다."""
    before = await pg.fetchrow('SELECT * FROM installation')
    await pg.execute("ALTER TABLE audit ADD CONSTRAINT reject_completion CHECK (event <> 'setup.completed')")

    async with stack.running_app(settings) as client:
        with pytest.raises(IntegrityError):
            await client.post(SETUP_API, json=payload, headers={'Origin': settings.PUBLIC_ORIGIN})

        assert await pg.fetchrow('SELECT * FROM installation') == before
        assert await pg.fetchval('SELECT count(*) FROM account') == 0
        assert await pg.fetchval('SELECT count(*) FROM account_role') == 0
        assert await pg.fetchval("SELECT count(*) FROM audit WHERE event = 'setup.completed'") == 0

        await pg.execute('ALTER TABLE audit DROP CONSTRAINT reject_completion')
        assert (
            await client.post(SETUP_API, json=payload, headers={'Origin': settings.PUBLIC_ORIGIN})
        ).status_code == 201
