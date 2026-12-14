"""콘솔 프로젝트·할당·SUT·초대의 PostgreSQL 통합 시험."""

import asyncio
import base64
import hashlib

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from backend.core.registrar import create_app
from tests.stack import CONSOLE_ORIGIN, OWNER_EMAIL, OWNER_PASSWORD, console_client

if TYPE_CHECKING:
    import asyncpg
    import httpx

    from fastapi import FastAPI

    from backend.core.conf import Settings

pytestmark = [pytest.mark.integration, pytest.mark.api]
CONSOLE = '/api/v1/console'
PROJECTS = f'{CONSOLE}/projects'
INVITES = f'{CONSOLE}/invites'
EMAIL = 'invitee@example.com'


def _error(response: httpx.Response, status: int, code: str) -> None:
    assert (response.status_code, response.json()['code']) == (status, code)


async def _login(client: httpx.AsyncClient, email: str) -> str:
    response = await client.post(f'{CONSOLE}/login', json={'email': email, 'password': OWNER_PASSWORD})
    assert response.status_code == 200, response.text
    account_id: str = response.json()['accountId']
    client.headers['X-QA-User'] = account_id
    return account_id


async def _project(client: httpx.AsyncClient, key: str) -> str:
    response = await client.post(PROJECTS, json={'projectKey': key, 'name': key})
    assert response.status_code == 201, response.text
    project_id: str = response.json()['id']
    return project_id


async def _invite(client: httpx.AsyncClient, projects: list[str], email: str = EMAIL) -> tuple[str, str, datetime]:
    response = await client.post(INVITES, json={'email': email, 'projectIds': projects})
    assert response.status_code == 201, response.text
    invite_id: str = response.json()['id']
    token: str = response.json()['token']
    assert response.json()['link'] == f'/invite#t={token}'
    assert response.headers['Cache-Control'] == 'no-store'
    return invite_id, token, datetime.fromisoformat(response.json()['expiresAt'])


async def _accept(client: httpx.AsyncClient, token: str) -> httpx.Response:
    return await client.post(f'{INVITES}/accept', json={'token': token, 'password': OWNER_PASSWORD})


async def test_project_key_and_retirement(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """키는 생성할 때만 받고 프로젝트를 폐기한 뒤에도 같은 키를 예약한다."""
    async with console_client(auth_app) as admin:
        await _login(admin, OWNER_EMAIL)
        empty = await admin.get(PROJECTS)
        assert empty.json() == {'items': [], 'showCreateProject': True, 'showRequestInvite': False}
        project_id = await _project(admin, 'QA')
        url = f'{PROJECTS}/{project_id}'
        invalid = await admin.patch(url, json={'name': 'new', 'projectKey': 'QB'})
        _error(invalid, 422, 'INVALID_PAYLOAD')
        renamed = await admin.patch(url, json={'name': 'new'})
        assert renamed.json() == {'id': project_id, 'projectKey': 'QA', 'name': 'new'}
        _error(await admin.post(PROJECTS, json={'projectKey': 'Q', 'name': 'invalid'}), 422, 'INVALID_PAYLOAD')
        assert (await admin.delete(url)).status_code == 204
        assert await pg.fetchval('SELECT retired_at IS NOT NULL FROM project WHERE id = $1', UUID(project_id)) is True
        _error(await admin.get(url), 404, 'PROJECT_NOT_FOUND')
        _error(await admin.post(PROJECTS, json={'projectKey': 'QA', 'name': 'reused'}), 409, 'PROJECT_KEY_TAKEN')


async def test_assignments_scope_and_forged_input(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """할당을 바꾸면 동일한 세션의 범위가 바뀌며 요청의 값을 범위로 쓰지 않는다."""
    async with console_client(auth_app) as admin, console_client(auth_app) as user:
        admin_id = await _login(admin, OWNER_EMAIL)
        hidden = await _project(admin, 'HIDDEN')
        visible = await _project(admin, 'VISIBLE')
        _, token, _ = await _invite(admin, [])
        assert (await _accept(user, token)).status_code == 201
        account_id = await _login(user, EMAIL)
        assigned = f'{CONSOLE}/accounts/{account_id}/projects'
        target = f'{PROJECTS}/{hidden}'
        assert (await user.get(PROJECTS)).json() == {'items': [], 'showCreateProject': False, 'showRequestInvite': True}
        _error(await user.put(f'{assigned}/{hidden}'), 403, 'PERMISSION_REQUIRED')
        assert (await admin.put(f'{assigned}/{visible}')).status_code == 204
        assert (await admin.get(assigned)).json() == {'projectIds': [visible]}
        crafted = {'assignedIds': hidden, 'projectIds': hidden, 'accountId': admin_id, 'role': 'admin'}
        _error(await user.get(target, params=crafted, headers={'X-QA-User': admin_id}), 404, 'PROJECT_NOT_FOUND')
        _error(await user.get(f'{target}/sut-targets', params=crafted), 404, 'PROJECT_NOT_FOUND')
        listed = await user.get(PROJECTS, params=crafted)
        assert [item['id'] for item in listed.json()['items']] == [visible]
        assert (await user.get(f'{PROJECTS}/{visible}')).status_code == 200
        assert (await admin.delete(f'{assigned}/{visible}')).status_code == 204
        _error(await user.get(f'{PROJECTS}/{visible}'), 404, 'PROJECT_NOT_FOUND')
        await pg.execute("INSERT INTO account_permission VALUES ($1, 'console.qa.read', 'deny')", UUID(account_id))
        _error(await user.get(target), 403, 'PERMISSION_REQUIRED')


async def test_sut_targets_compare_versions_and_validate(auth_app: FastAPI) -> None:
    """SUT 목록은 프로젝트별 버전을 비교하고 HTTP 주소와 이름 유일성을 검증한다."""
    async with console_client(auth_app) as admin:
        await _login(admin, OWNER_EMAIL)
        project = await _project(admin, 'QA')
        url = f'{PROJECTS}/{project}/sut-targets'
        assert (await admin.get(url)).json() == {'version': 0, 'targets': []}
        target = {'name': 'stage', 'url': 'https://example.com/sut', 'testAccountRef': 'stage-qa'}
        for rows in (
            [target, target | {'name': ' stage '}],
            [target | {'url': 'ftp://example.com'}],
            [target | {'url': 'https://user:pass@example.com'}],
            [target | {'testAccount': {'password': 'synthetic-value'}}],
        ):
            invalid = await admin.put(url, json={'expectedVersion': 0, 'targets': rows})
            _error(invalid, 422, 'INVALID_PAYLOAD')
            assert 'synthetic-value' not in invalid.text
        saved = await admin.put(url, json={'expectedVersion': 0, 'targets': [target]})
        assert saved.status_code == 200
        assert saved.json() == {'version': 1, 'targets': [target]}
        _error(await admin.put(url, json={'expectedVersion': 0, 'targets': []}), 409, 'SUT_TARGET_LIST_CHANGED')
        assert (await admin.get(url)).json() == saved.json()
        no_change = await admin.put(url, json={'expectedVersion': 1, 'targets': [target]})
        assert no_change.json() == saved.json()


async def test_invite_atomic_single_consumption(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """두 요청 중 한 쪽만 가입하며 활성 프로젝트와 역할, 감사까지 함께 저장한다."""
    async with (
        console_client(auth_app) as admin,
        console_client(auth_app, '192.0.2.2') as first,
        console_client(auth_app, '192.0.2.3') as second,
    ):
        await _login(admin, OWNER_EMAIL)
        active = await _project(admin, 'QA')
        retired = await _project(admin, 'OLD')
        before = datetime.now(UTC)
        invite_id, token, expires_at = await _invite(admin, [active, retired], email=' Invitee@Example.com ')
        assert before + timedelta(days=7) <= expires_at <= datetime.now(UTC) + timedelta(days=7)
        assert token.startswith('qwi_') and len(base64.urlsafe_b64decode(token[4:] + '=')) == 32
        assert (await admin.delete(f'{PROJECTS}/{retired}')).status_code == 204
        digest = await pg.fetchval('SELECT digest FROM invite WHERE id = $1', UUID(invite_id))
        assert digest == hashlib.sha256(token.encode()).digest()
        inspected = await first.post(f'{INVITES}/inspect', json={'token': token})
        assert inspected.json() == {'state': 'valid', 'email': EMAIL}
        async with pg.transaction():
            await pg.execute('SELECT 1 FROM invite WHERE id = $1 FOR UPDATE', UUID(invite_id))
            first_accept = asyncio.create_task(_accept(first, token))
            second_accept = asyncio.create_task(_accept(second, token))
            await _wait_for_invite_locks(pg)
        outcomes = await asyncio.gather(first_accept, second_accept)
        assert sorted(response.status_code for response in outcomes) == [201, 409]
        _error(next(response for response in outcomes if response.status_code == 409), 409, 'INVITE_USED')
        assert 'set-cookie' not in next(response for response in outcomes if response.status_code == 201).headers
        assert (await second.post(f'{INVITES}/inspect', json={'token': token})).json() == {'state': 'used'}
        account_id = await _login(first, EMAIL)
        assert (await first.get(f'{CONSOLE}/me')).json()['roles'] == ['user']
        assert (await admin.get(f'{CONSOLE}/accounts/{account_id}/projects')).json() == {'projectIds': [active]}
        assert await pg.fetchval('SELECT count(*) FROM account WHERE email_norm = $1', EMAIL) == 1
        assert await pg.fetchval("SELECT count(*) FROM audit WHERE event = 'invite.accepted'") == 1
        assert await pg.fetchval('SELECT consumed_at IS NOT NULL FROM invite WHERE id = $1', UUID(invite_id)) is True
        _error(await admin.post(f'{INVITES}/{invite_id}/cancel'), 409, 'INVITE_USED')
        listed = await admin.get(INVITES)
        assert token not in listed.text and listed.json()[0]['state'] == 'used'


async def _wait_for_invite_locks(pg: asyncpg.Connection) -> None:
    # 두 API 트랜잭션이 초대 행을 기다린 뒤 시험 트랜잭션의 잠금을 풀어 준다.
    async with asyncio.timeout(5):
        while True:
            await pg.execute('SELECT pg_stat_clear_snapshot()')
            blocked = await pg.fetchval(
                """
                SELECT count(*) FROM pg_stat_activity
                WHERE datname = current_database() AND wait_event_type = 'Lock'
                  AND query LIKE '%FROM invite%' AND query LIKE '%FOR UPDATE%'
                """
            )
            if blocked == 2:
                return
            await asyncio.sleep(0.01)


async def test_cancel_vs_accept(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """가입과 취소를 같은 행 잠금에 대기시키면 한 쪽만 최종 상태를 기록한다."""
    async with console_client(auth_app) as admin, console_client(auth_app, '192.0.2.2') as signup:
        await _login(admin, OWNER_EMAIL)
        invite_id, token, _ = await _invite(admin, [])
        async with pg.transaction():
            await pg.execute('SELECT 1 FROM invite WHERE id = $1 FOR UPDATE', UUID(invite_id))
            accept = asyncio.create_task(_accept(signup, token))
            cancel = asyncio.create_task(admin.post(f'{INVITES}/{invite_id}/cancel'))
            await _wait_for_invite_locks(pg)
        accepted, cancelled = await asyncio.gather(accept, cancel)
        if accepted.status_code == 201:
            _error(cancelled, 409, 'INVITE_USED')
            assert await pg.fetchval("SELECT count(*) FROM audit WHERE event = 'invite.accepted'") == 1
        else:
            assert cancelled.status_code == 204
            _error(accepted, 409, 'INVITE_CANCELLED')
            assert await pg.fetchval('SELECT count(*) FROM account WHERE email_norm = $1', EMAIL) == 0
            assert await pg.fetchval("SELECT count(*) FROM audit WHERE event = 'invite.cancelled'") == 1
        assert (
            await pg.fetchval(
                'SELECT (consumed_at IS NULL) <> (revoked_at IS NULL) FROM invite WHERE id = $1', UUID(invite_id)
            )
            is True
        )


async def test_invite_expiry_cancel_and_signup_guards(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """만료·취소·미발급 토큰과 초대 없는 가입 경로를 거절한다."""
    async with console_client(auth_app) as admin, console_client(auth_app, '192.0.2.2') as signup:
        await _login(admin, OWNER_EMAIL)
        expired_id, expired, _ = await _invite(admin, [])
        revoked_id, revoked, _ = await _invite(admin, [])
        await pg.execute("UPDATE invite SET expires_at = now() - interval '1 second' WHERE id = $1", UUID(expired_id))
        assert (await admin.post(f'{INVITES}/{revoked_id}/cancel')).status_code == 204
        _error(await admin.post(f'{INVITES}/{revoked_id}/cancel'), 409, 'INVITE_CANCELLED')
        _error(await admin.post(f'{INVITES}/{expired_id}/cancel'), 409, 'INVITE_EXPIRED')
        for token, state in ((expired, 'expired'), (revoked, 'cancelled')):
            assert (await signup.post(f'{INVITES}/inspect', json={'token': token})).json() == {'state': state}
            _error(await _accept(signup, token), 409, f'INVITE_{state.upper()}')
        _error(await _accept(signup, 'qwi_unknown'), 404, 'INVITE_NOT_FOUND')
        for days in (0, 15, 7.5, '7'):
            invalid = await admin.post(INVITES, json={'email': EMAIL, 'projectIds': [], 'expiresInDays': days})
            _error(invalid, 422, 'INVALID_PAYLOAD')
        assert (await signup.post(f'{CONSOLE}/signup', json={})).status_code == 404
        assert (await signup.post(f'{CONSOLE}/register', json={})).status_code == 404
        _error(await signup.get(INVITES), 401, 'SESSION_REQUIRED')
        assert await pg.fetchval('SELECT count(*) FROM account') == 1
        assert {row['state'] for row in (await admin.get(INVITES)).json()} == {'expired', 'cancelled'}


async def test_invite_email_conflict_preserves_invite(auth_app: FastAPI, pg: asyncpg.Connection) -> None:
    """이메일이 이미 등록됐으면 기존 계정과 초대의 상태를 그대로 둔다."""
    async with console_client(auth_app) as admin, console_client(auth_app) as signup:
        await _login(admin, OWNER_EMAIL)
        invite_id, token, _ = await _invite(admin, [], email=OWNER_EMAIL)
        _error(await _accept(signup, token), 409, 'EMAIL_TAKEN')
        assert await pg.fetchval('SELECT consumed_at FROM invite WHERE id = $1', UUID(invite_id)) is None
        assert await pg.fetchval("SELECT count(*) FROM audit WHERE event = 'invite.accepted'") == 0


async def test_access_routes_use_write_guards(auth_app: FastAPI) -> None:
    """익명 초대 요청에는 Origin과 요청률 제한이, 관리자 변경에는 사용자 헤더도 적용된다."""
    async with console_client(auth_app) as admin, console_client(auth_app, '192.0.2.3') as public:
        await _login(admin, OWNER_EMAIL)
        _error(
            await admin.post(
                PROJECTS, headers={'Origin': 'https://example.com'}, json={'projectKey': 'AB', 'name': 'x'}
            ),
            403,
            'ORIGIN_MISMATCH',
        )
        tab_changed = await admin.post(
            PROJECTS, headers={'X-QA-User': str(uuid4())}, json={'projectKey': 'AB', 'name': 'x'}
        )
        _error(tab_changed, 403, 'SESSION_USER_MISMATCH')
        _error(
            await public.post(f'{INVITES}/inspect', headers={'Origin': 'https://example.com'}, json={'token': 'x'}),
            403,
            'ORIGIN_MISMATCH',
        )
        for _ in range(5):
            _error(await public.post(f'{INVITES}/inspect', json={'token': 'x'}), 404, 'INVITE_NOT_FOUND')
        limited = await public.post(f'{INVITES}/inspect', json={'token': 'x'})
        _error(limited, 429, 'RATE_LIMITED')
        assert int(limited.headers['Retry-After']) > 0


async def test_invite_routes_wait_for_setup(settings: Settings, pending: str) -> None:
    """설치 대기 중에는 세션 없는 가입 경로도 열리지 않는다."""
    app = create_app(settings.model_copy(update={'PUBLIC_ORIGIN': CONSOLE_ORIGIN}))
    async with app.router.lifespan_context(app), console_client(app) as client:
        _error(await client.post(f'{INVITES}/inspect', json={'token': pending}), 409, 'SETUP_REQUIRED')
        _error(await client.post(f'{INVITES}/accept', json={'token': pending}), 409, 'SETUP_REQUIRED')
        _error(await client.get(PROJECTS), 409, 'SETUP_REQUIRED')
