import asyncio
import json
import re

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import func, select

from backend.app.system.model import Audit
from backend.app.user.model import DaemonOwner, DaemonPairing, DaemonRegistration
from backend.app.user.service import add_human
from backend.app.user.service import daemon as user_daemon
from tests.support.console_accounts import (
    API,
    ORIGIN,
    ORIGIN_HEADER,
    assert_contract_error,
    client_for_console,
    issue_session_headers,
)
from tests.support.daemon_pairing import (
    contract_time,
    device_form,
    device_token_form,
    prepare,
    read_cookie,
    substitute,
)

if TYPE_CHECKING:
    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_FIXTURES = Path(__file__).resolve().parents[2] / 'fixtures/daemon'
_START = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)
_USER_CODE_PATTERN = re.compile(r'^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$')
_WRONG_USER_CODE = 'ZZZZ-ZZZZ'
_ENTRY_ROWS = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/environment.yaml').read_text(encoding='utf-8')
)['enter_user_code']


def _fixture(name: str) -> dict:
    return json.loads((_FIXTURES / name).read_text(encoding='utf-8'))


def _step(name: str, step_id: str) -> dict:
    return next(step for step in _fixture(name)['steps'] if step['id'] == step_id)


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Freeze the service clock for contract timestamp assertions."""
    now = [_START]
    monkeypatch.setattr(user_daemon, 'now_utc', lambda: now[0])
    return now


async def _approve(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    request_id: str,
    expected_generation: int,
) -> httpx.Response:
    return await client.post(
        f'{API}/daemon/pairings/{request_id}/approve',
        headers=headers,
        json={'expectedGeneration': expected_generation},
    )


async def _enter_code(client: httpx.AsyncClient, headers: dict[str, str], user_code: str) -> httpx.Response:
    return await client.post(
        f'{API}/daemon/device-code',
        headers=headers,
        json={'userCode': user_code},
    )


async def _start_device(client: httpx.AsyncClient, request_id: str) -> tuple[str, str]:
    response = await client.post('/v1/auth/device', data=device_form(request_id))
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {'device_code', 'user_code', 'verification_uri', 'expires_in', 'interval'}
    assert _USER_CODE_PATTERN.fullmatch(body['user_code'])
    return body['device_code'], body['user_code']


async def _member(sessions: async_sessionmaker[AsyncSession], email: str) -> UUID:
    async with sessions.begin() as db:
        return await add_human(db, email=email, hashed_password='fixture', role='user')


async def test_device_code_registration_follows_the_contract_example(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Complete the device-code example through pending polls, user code and approval."""
    example = _fixture('registration-device-code.json')
    samples = example['samples']
    async with isolated_db.begin() as db:
        (await db.get_one(DaemonOwner, administrator)).last_epoch = 7

    async with client_for_console() as client:
        prepare_step = _step('registration-device-code.json', 'prepare')
        clock[0] = _at(prepare_step['at'])
        prepared = await client.post('/v1/registrations/prepare', json=prepare_step['request']['json'])
        assert prepared.status_code == 201
        prepared_body = prepared.json()
        assert prepared_body['controller_id'] == 'qarness-web-ci'
        assert prepared_body['expires_at'] == '2026-12-23T01:05:00.000Z'
        assert prepared_body['check_expires_at'] == '2026-12-23T01:05:00.000Z'
        request_id = prepared_body['registration_request_id']
        assert UUID(request_id)

        clock[0] = _at(_step('registration-device-code.json', 'device')['at'])
        device = await client.post('/v1/auth/device', data=device_form(request_id))
        assert device.status_code == 200
        assert device.headers['cache-control'] == 'no-store'
        device_body = device.json()
        assert device_body['verification_uri'] == f'{ORIGIN}/daemon/connect'
        assert device_body['expires_in'] == 299
        assert device_body['interval'] == 5
        assert _USER_CODE_PATTERN.fullmatch(device_body['user_code'])
        assert device_body['user_code'] != samples['user_code']
        device_code = device_body['device_code']
        user_code = device_body['user_code']
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.state == 'prepared'
            assert pairing.owner_id is None
            assert pairing.device_code_hash == sha256(device_code.encode()).digest()
            assert pairing.user_code_hash == sha256(user_code.encode()).digest()
            assert pairing.poll_interval == 5
            assert pairing.last_poll_at == clock[0]

        clock[0] = _at(_step('registration-device-code.json', 'pending')['at'])
        pending = await client.post('/v1/auth/token', data=device_token_form(device_code))
        assert pending.status_code == 400
        assert pending.json() == {'error': 'authorization_pending'}
        assert pending.headers['cache-control'] == 'no-store'
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.last_poll_at == clock[0]
            assert pairing.poll_interval == 5

        clock[0] = _at(_step('registration-device-code.json', 'too-fast')['at'])
        too_fast = await client.post('/v1/auth/token', data=device_token_form(device_code))
        assert too_fast.status_code == 400
        assert too_fast.json() == {'error': 'slow_down'}
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.last_poll_at == clock[0]
            assert pairing.poll_interval == 10

        clock[0] = _at(_step('registration-device-code.json', 'enter-code')['at'])
        headers = await issue_session_headers(isolated_db, administrator)
        entered = await _enter_code(client, headers, user_code)
        assert entered.status_code == 200
        assert entered.headers['cache-control'] == 'no-store'
        assert entered.json() == {'pairingId': request_id}
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.owner_id == administrator
            assert pairing.state == 'bound'

        clock[0] = _at(_step('registration-device-code.json', 'approve')['at'])
        approved = await _approve(client, headers, request_id, 0)
        assert approved.status_code == 200
        assert approved.json() == {'phase': 'approved', 'callback': None}

        clock[0] = _at('2026-12-23T01:00:16.000Z')
        progress = await client.get(f'{API}/daemon/pairings/{request_id}', headers=read_cookie(headers))
        assert progress.status_code == 200
        progress_body = progress.json()
        assert progress_body['phase'] == 'approved'
        assert progress_body['kind'] == 'initial'
        assert progress_body['expiresAt'] == '2026-12-23T01:05:00Z'

        clock[0] = _at(_step('registration-device-code.json', 'token')['at'])
        issued = await client.post('/v1/auth/token', data=device_token_form(device_code))
        assert issued.status_code == 200, issued.text
        token_body = issued.json()
        assert token_body['controller_id'] == prepared_body['controller_id']
        assert token_body['account_ref'] == str(administrator)
        assert token_body['device_id'] == 'D2'
        assert token_body['device_epoch'] == 8
        assert token_body['token_type'] == 'Bearer'
        assert token_body['expires_at'] == '2027-01-22T01:00:18.000Z'
        assert token_body['access_token'] != samples['access_token']

        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.state == 'completed'
            assert pairing.epoch == 8
            registration = await db.get_one(DaemonRegistration, (administrator, 8))
            assert registration.device_id == 'D2'
            assert registration.credential_hash == sha256(token_body['access_token'].encode()).digest()
            audit = await db.scalar(select(Audit))
            assert audit is not None
            assert audit.event == 'daemon_approved'
            assert audit.subject_id == user_daemon.device_subject_id(administrator, 'D2')
            assert await db.scalar(select(func.count()).select_from(Audit)) == 1


async def test_device_code_input_rules_and_errors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Bind an unbound code, reopen it for the same account and hide other bindings."""
    member_id = await _member(isolated_db, 'code-member@example.org')
    async with client_for_console() as client:
        prepared = await prepare(client, clock, login_method='device_code', device_id='D-code')
        assert prepared.status_code == 201
        request_id = prepared.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=1)
        _, user_code = await _start_device(client, request_id)
        admin_headers = await issue_session_headers(isolated_db, administrator)
        member_headers = await issue_session_headers(isolated_db, member_id)

        wrong = await _enter_code(client, admin_headers, _WRONG_USER_CODE)
        assert_contract_error(wrong, 404, 'NOT_FOUND')
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.state == 'prepared'
            assert pairing.owner_id is None

        bound = await _enter_code(client, admin_headers, user_code)
        assert bound.status_code == 200
        assert bound.json() == {'pairingId': request_id}
        reopened = await _enter_code(client, admin_headers, user_code)
        assert reopened.status_code == 200
        assert reopened.json() == {'pairingId': request_id}
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.owner_id == administrator
            assert pairing.state == 'bound'

        other = await _enter_code(client, member_headers, user_code)
        assert_contract_error(other, 404, 'NOT_FOUND')
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.owner_id == administrator
            assert pairing.state == 'bound'

        clock[0] = _START + timedelta(seconds=301)
        expired = await _enter_code(client, admin_headers, user_code)
        assert_contract_error(expired, 409, 'PAIRING_EXPIRED')
        assert set(expired.json()) == {'code', 'reason', 'retryable'}
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.state == 'bound'


async def test_device_code_input_rate_limit_is_per_account(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Allow five attempts per rolling minute and report when the oldest leaves the window."""
    async with client_for_console() as client:
        prepared = await prepare(client, clock, login_method='device_code', device_id='D-rate')
        request_id = prepared.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=1)
        _, user_code = await _start_device(client, request_id)
        headers = await issue_session_headers(isolated_db, administrator)
        invalid = await _enter_code(client, headers, 'not-a-code')
        assert invalid.status_code == 422
        assert invalid.headers['cache-control'] == 'no-store'
        base = clock[0]
        for offset in (0, 10, 20, 30, 40):
            clock[0] = base + timedelta(seconds=offset)
            attempt = await _enter_code(client, headers, _WRONG_USER_CODE)
            assert_contract_error(attempt, 404, 'NOT_FOUND')
        clock[0] = base + timedelta(seconds=50)
        limited = await _enter_code(client, headers, _WRONG_USER_CODE)
        assert_contract_error(limited, 429, 'RATE_LIMITED')
        assert limited.headers['retry-after'] == '10'
        assert limited.json()['retryable'] is True
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.owner_id is None
            assert pairing.state == 'prepared'
        clock[0] = base + timedelta(seconds=60)
        allowed = await _enter_code(client, headers, user_code)
        assert allowed.status_code == 200
        assert allowed.json() == {'pairingId': request_id}
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(request_id))
            assert pairing.owner_id == administrator
            assert pairing.state == 'bound'


async def test_device_code_approve_and_cancel_have_no_callback(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Approve and cancel device-code requests without browser callback fields."""
    async with client_for_console() as client:
        headers = await issue_session_headers(isolated_db, administrator)
        first = await prepare(client, clock, login_method='device_code', device_id='D-approve')
        first_id = first.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=1)
        _, first_code = await _start_device(client, first_id)
        assert (await _enter_code(client, headers, first_code)).status_code == 200
        clock[0] = _START + timedelta(seconds=2)
        approved = await _approve(client, headers, first_id, 0)
        assert approved.status_code == 200
        assert approved.json() == {'phase': 'approved', 'callback': None}

        second = await prepare(client, clock, login_method='device_code', device_id='D-cancel')
        second_id = second.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=3)
        second_device_code, second_code = await _start_device(client, second_id)
        assert (await _enter_code(client, headers, second_code)).status_code == 200
        clock[0] = _START + timedelta(seconds=4)
        cancelled = await client.post(f'{API}/daemon/pairings/{second_id}/cancel', headers=headers)
        assert cancelled.status_code == 200
        assert cancelled.json() == {'phase': 'cancelled', 'callback': None}
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(second_id))
            assert pairing.state == 'canceled'
            assert pairing.owner_id == administrator
        clock[0] = _START + timedelta(seconds=5)
        denied = await client.post('/v1/auth/token', data=device_token_form(second_device_code))
        assert denied.status_code == 400
        assert denied.json() == {'error': 'access_denied'}
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(second_id))
            assert pairing.state == 'canceled'


async def test_device_endpoint_issues_one_code_and_rejects_expired_requests(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Issue a device code once and answer an expired prepared request."""
    async with client_for_console() as client:
        prepared = await prepare(client, clock, login_method='device_code', device_id='D-once')
        request_id = prepared.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=1)
        first = await client.post('/v1/auth/device', data=device_form(request_id))
        assert first.status_code == 200
        second = await client.post('/v1/auth/device', data=device_form(request_id))
        assert second.status_code == 400
        assert second.json() == {'error': 'invalid_request'}
        assert second.headers['cache-control'] == 'no-store'

        expired_prepare = await prepare(client, clock, login_method='device_code', device_id='D-expired-device')
        expired_id = expired_prepare.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=302)
        expired = await client.post('/v1/auth/device', data=device_form(expired_id))
        assert expired.status_code == 400
        assert expired.json() == {'error': 'expired_token'}
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(expired_id))
            assert pairing.device_code_hash is None


async def test_device_code_route_requires_session_origin_and_payload(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Enforce the web session, Origin, tab user and device-code payload gates."""
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        no_session = await client.post(
            f'{API}/daemon/device-code', headers=ORIGIN_HEADER, json={'userCode': 'BCDF-GHJK'}
        )
        assert_contract_error(no_session, 401, 'SESSION_EXPIRED')
        no_origin = await client.post(
            f'{API}/daemon/device-code',
            headers={'Cookie': headers['Cookie'], 'X-QA-User': str(administrator)},
            json={'userCode': 'BCDF-GHJK'},
        )
        assert_contract_error(no_origin, 403, 'ORIGIN_MISMATCH')
        no_tab = await client.post(
            f'{API}/daemon/device-code',
            headers={'Cookie': headers['Cookie'], 'Origin': ORIGIN_HEADER['Origin']},
            json={'userCode': 'BCDF-GHJK'},
        )
        assert_contract_error(no_tab, 403, 'FORBIDDEN')
        bearer_only = await client.post(
            f'{API}/daemon/device-code',
            headers={**ORIGIN_HEADER, 'Authorization': 'Bearer synthetic'},
            json={'userCode': 'BCDF-GHJK'},
        )
        assert_contract_error(bearer_only, 403, 'FORBIDDEN')
        for payload in ({}, {'userCode': 'BCDF'}, {'userCode': 'bcdf-ghjk'}, {'userCode': 'ZZZZ-ZZZZ'} | {'extra': 1}):
            invalid = await client.post(f'{API}/daemon/device-code', headers=headers, json=payload)
            assert_contract_error(invalid, 422, 'INVALID_PAYLOAD')


async def test_other_account_cannot_operate_a_resume_request(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Hide inaccessible resume requests and reject accessible ones with WRONG_OWNER."""
    member_id = await _member(isolated_db, 'resume-member@example.org')
    async with client_for_console() as client:
        admin_headers = await issue_session_headers(isolated_db, administrator)
        member_headers = await issue_session_headers(isolated_db, member_id)
        prepared = await prepare(client, clock, login_method='device_code', device_id='D-owner')
        request_id = prepared.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=1)
        device_code, user_code = await _start_device(client, request_id)
        assert (await _enter_code(client, admin_headers, user_code)).status_code == 200
        clock[0] = _START + timedelta(seconds=2)
        assert (await _approve(client, admin_headers, request_id, 0)).status_code == 200
        clock[0] = _START + timedelta(seconds=3)
        issued = await client.post('/v1/auth/token', data=device_token_form(device_code))
        assert issued.status_code == 200

        browser_resume_payload = {
            'intent': 'resume',
            'login_method': 'browser',
            'device_id': 'D-owner',
            'device_name': '모의 · Desk 2',
            'os': 'macos',
            'arch': 'arm64',
            'observed_at': contract_time(clock[0]),
            'isolation': {'mode': 'process', 'ready': True, 'reason': None},
            'previous_request_id': request_id,
        }
        browser_resume = await client.post('/v1/registrations/prepare', json=browser_resume_payload)
        assert browser_resume.status_code == 201
        browser_id = browser_resume.json()['registration_request_id']
        for method, path, payload in (
            ('get', f'{API}/daemon/pairings/{browser_id}', None),
            ('post', f'{API}/daemon/pairings/{browser_id}/approve', {'expectedGeneration': 0}),
            ('post', f'{API}/daemon/pairings/{browser_id}/cancel', None),
        ):
            unapproved = await client.request(
                method.upper(),
                path,
                headers=read_cookie(member_headers) if method == 'get' else member_headers,
                json=payload,
            )
            assert_contract_error(unapproved, 404, 'NOT_FOUND')
        await client.post(
            '/v1/auth/authorize',
            data={
                'registration_request_id': browser_id,
                'response_type': 'code',
                'client_id': 'agent-daemon',
                'redirect_uri': 'http://127.0.0.1:49152/callback',
                'response_mode': 'form_post',
                'state': 'resume-state',
                'code_challenge': 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM',
                'code_challenge_method': 'S256',
            },
        )
        for request in (browser_id,):
            read = await client.get(f'{API}/daemon/pairings/{request}', headers=read_cookie(member_headers))
            assert_contract_error(read, 403, 'WRONG_OWNER')
            approve = await _approve(client, member_headers, request, 0)
            assert_contract_error(approve, 403, 'WRONG_OWNER')
            cancel = await client.post(f'{API}/daemon/pairings/{request}/cancel', headers=member_headers)
            assert_contract_error(cancel, 403, 'WRONG_OWNER')
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(browser_id))
            assert pairing.state == 'prepared'
            assert pairing.owner_id is None
        approved_browser = await _approve(client, admin_headers, browser_id, 1)
        assert approved_browser.status_code == 200
        for method, path, payload in (
            ('get', f'{API}/daemon/pairings/{browser_id}', None),
            ('post', f'{API}/daemon/pairings/{browser_id}/approve', {'expectedGeneration': 1}),
            ('post', f'{API}/daemon/pairings/{browser_id}/cancel', None),
        ):
            approved_hidden = await client.request(
                method.upper(),
                path,
                headers=read_cookie(member_headers) if method == 'get' else member_headers,
                json=payload,
            )
            assert_contract_error(approved_hidden, 404, 'NOT_FOUND')

        device_resume_payload = browser_resume_payload | {'login_method': 'device_code'}
        device_resume = await client.post('/v1/registrations/prepare', json=device_resume_payload)
        assert device_resume.status_code == 201
        device_resume_id = device_resume.json()['registration_request_id']
        _, resume_code = await _start_device(client, device_resume_id)
        wrong = await _enter_code(client, member_headers, resume_code)
        assert_contract_error(wrong, 403, 'WRONG_OWNER')
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(device_resume_id))
            assert pairing.state == 'prepared'
            assert pairing.owner_id is None
        read = await client.get(f'{API}/daemon/pairings/{device_resume_id}', headers=read_cookie(member_headers))
        assert_contract_error(read, 404, 'NOT_FOUND')
        approve = await _approve(client, member_headers, device_resume_id, 0)
        assert_contract_error(approve, 404, 'NOT_FOUND')
        cancel = await client.post(f'{API}/daemon/pairings/{device_resume_id}/cancel', headers=member_headers)
        assert_contract_error(cancel, 404, 'NOT_FOUND')
        assert (await _enter_code(client, admin_headers, resume_code)).status_code == 200
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(device_resume_id))
            assert pairing.owner_id == administrator
            assert pairing.state == 'bound'
        for method, path, payload in (
            ('get', f'{API}/daemon/pairings/{device_resume_id}', None),
            ('post', f'{API}/daemon/pairings/{device_resume_id}/approve', {'expectedGeneration': 0}),
            ('post', f'{API}/daemon/pairings/{device_resume_id}/cancel', None),
        ):
            hidden = await client.request(
                method.upper(),
                path,
                headers=read_cookie(member_headers) if method == 'get' else member_headers,
                json=payload,
            )
            assert_contract_error(hidden, 404, 'NOT_FOUND')


async def test_resume_registration_follows_the_contract_example(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Recover the same registration and generation after a lost token response."""
    samples = _fixture('registration-resume.json')['samples']
    async with isolated_db.begin() as db:
        (await db.get_one(DaemonOwner, administrator)).last_epoch = 7

    bindings: dict[str, object] = {
        **samples,
        'controller_id': 'qarness-web-ci',
        'account_ref': str(administrator),
    }
    async with client_for_console() as client:
        prepare_step = _step('registration-resume.json', 'prepare')
        clock[0] = _at(prepare_step['at'])
        prepared = await client.post('/v1/registrations/prepare', json=prepare_step['request']['json'])
        assert prepared.status_code == 201
        request_id = prepared.json()['registration_request_id']
        bindings['registration_request_id'] = request_id

        clock[0] = _at(_step('registration-resume.json', 'authorize')['at'])
        authorize_form = substitute(_step('registration-resume.json', 'authorize')['request']['form'], bindings)
        assert isinstance(authorize_form, dict)
        authorized = await client.post('/v1/auth/authorize', data=authorize_form)
        assert authorized.status_code == 303

        cookie = await _read_cookie(isolated_db, administrator)
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = _at(_step('registration-resume.json', 'approve')['at'])
        approved = await _approve(client, headers, request_id, 0)
        assert approved.status_code == 200
        code = approved.json()['callback']['fields']['code']
        bindings['code'] = code

        clock[0] = _at(_step('registration-resume.json', 'token-lost')['at'])
        token_form = substitute(_step('registration-resume.json', 'token-lost')['request']['form'], bindings)
        assert isinstance(token_form, dict)
        lost = await client.post('/v1/auth/token', data=token_form)
        assert lost.status_code == 200, lost.text
        old_token = lost.json()['access_token']
        assert lost.json()['device_epoch'] == 8
        assert lost.json()['expires_at'] == '2027-01-22T01:00:21.000Z'

        resume_prepare_step = _step('registration-resume.json', 'resume-lost')
        clock[0] = _at(resume_prepare_step['at'])
        resume_payload = substitute(
            resume_prepare_step['request']['json'],
            bindings | {'previous_request_id': request_id},
        )
        assert isinstance(resume_payload, dict)
        # The example uses the first request id as the resume reference.
        resume_payload['previous_request_id'] = request_id
        resumed_prepare = await client.post('/v1/registrations/prepare', json=resume_payload)
        assert resumed_prepare.status_code == 201
        resumed_id = resumed_prepare.json()['registration_request_id']
        bindings['resume_request_id'] = resumed_id
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(resumed_id))
            assert pairing.intent == 'resume'
            assert pairing.resume_owner_id == administrator
            assert pairing.resume_epoch == 8

        clock[0] = _at(_step('registration-resume.json', 'resume-authorize')['at'])
        resume_authorize = substitute(
            _step('registration-resume.json', 'resume-authorize')['request']['form'], bindings
        )
        assert isinstance(resume_authorize, dict)
        assert (await client.post('/v1/auth/authorize', data=resume_authorize)).status_code == 303

        clock[0] = _at('2026-12-23T01:01:05.000Z')
        prompt = await client.get(f'{API}/daemon/pairings/{resumed_id}', headers=cookie)
        assert prompt.status_code == 200
        prompt_body = prompt.json()
        assert prompt_body['phase'] == 'awaiting_approval'
        assert prompt_body['kind'] == 'resume'
        assert prompt_body['generation'] == 8
        assert prompt_body['previousDevice'] is None
        assert prompt_body['replaces'] is None
        assert (
            prompt_body['running'],
            prompt_body['waiting'],
            prompt_body['reviewing'],
            prompt_body['waitingReview'],
        ) == (0, 0, 0, 0)

        clock[0] = _at(_step('registration-resume.json', 'resume-approve')['at'])
        resumed_approved = await _approve(client, headers, resumed_id, 8)
        assert resumed_approved.status_code == 200
        resume_code = resumed_approved.json()['callback']['fields']['code']
        bindings['resume_code'] = resume_code

        clock[0] = _at(_step('registration-resume.json', 'resume-token')['at'])
        resume_token_form = substitute(_step('registration-resume.json', 'resume-token')['request']['form'], bindings)
        assert isinstance(resume_token_form, dict)
        resumed_token = await client.post('/v1/auth/token', data=resume_token_form)
        assert resumed_token.status_code == 200, resumed_token.text
        resumed_body = resumed_token.json()
        assert resumed_body['account_ref'] == str(administrator)
        assert resumed_body['device_id'] == 'D2'
        assert resumed_body['device_epoch'] == 8
        assert resumed_body['expires_at'] == '2027-01-22T01:01:11.000Z'
        new_token = resumed_body['access_token']
        assert new_token != old_token
        async with isolated_db() as db:
            admin_owner = await db.get_one(DaemonOwner, administrator)
            assert admin_owner.last_epoch == 8
            registration = await db.get_one(DaemonRegistration, (administrator, 8))
            assert registration.retired_at is None
            assert registration.credential_hash == sha256(new_token.encode()).digest()
            assert await db.scalar(select(func.count()).select_from(DaemonRegistration)) == 1
            pairing = await db.get_one(DaemonPairing, UUID(resumed_id))
            assert pairing.state == 'completed'
            assert pairing.epoch == 8
            assert await db.scalar(select(func.count()).select_from(Audit)) == 2
            events = list(await db.scalars(select(Audit.event).order_by(Audit.at)))
            assert events == ['daemon_approved', 'daemon_approved']
            assert await user_daemon.resolve_control_credential(db, old_token) is None
            assert await user_daemon.resolve_control_credential(db, new_token) is not None

        expired_step = _step('registration-resume.json', 'resume-expired')
        clock[0] = _at(expired_step['at'])
        expired_payload = substitute(expired_step['request']['json'], bindings)
        assert isinstance(expired_payload, dict)
        expired_prepare = await client.post('/v1/registrations/prepare', json=expired_payload)
        assert expired_prepare.status_code == 201
        assert expired_prepare.json()['registration_request_id'] != samples['expired_request_id']

        unknown_step = _step('registration-resume.json', 'resume-unknown')
        clock[0] = _at(unknown_step['at'])
        unknown_payload = substitute(unknown_step['request']['json'], bindings)
        assert isinstance(unknown_payload, dict)
        unknown_prepare = await client.post('/v1/registrations/prepare', json=unknown_payload)
        assert unknown_prepare.status_code == 201
        unknown_id = unknown_prepare.json()['registration_request_id']
        bindings['unknown_request_id'] = unknown_id

        clock[0] = _at(_step('registration-resume.json', 'resume-unknown-authorize')['at'])
        unknown_authorize = substitute(
            _step('registration-resume.json', 'resume-unknown-authorize')['request']['form'], bindings
        )
        assert isinstance(unknown_authorize, dict)
        assert (await client.post('/v1/auth/authorize', data=unknown_authorize)).status_code == 303

        clock[0] = _at('2026-12-23T01:03:05.000Z')
        unavailable = await client.get(f'{API}/daemon/pairings/{unknown_id}', headers=cookie)
        assert unavailable.status_code == 200
        assert unavailable.json() == {
            'phase': 'resume_unavailable',
            'reason': 'not_registered',
            'name': '모의 · Desk 2',
            'expiresAt': '2026-12-23T01:08:02Z',
        }
        clock[0] = _at(_step('registration-resume.json', 'resume-unknown-closed')['at'])
        closed = await client.post(f'{API}/daemon/pairings/{unknown_id}/cancel', headers=headers)
        assert closed.status_code == 200
        assert closed.json() == {
            'phase': 'cancelled',
            'callback': {
                'action': samples['resume_redirect_uri'],
                'fields': {
                    'state': samples['resume_state'],
                    'error': 'access_denied',
                },
            },
        }
        assert samples['unknown_request_id'] != unknown_id


async def _read_cookie(sessions: async_sessionmaker[AsyncSession], account_id: UUID) -> dict[str, str]:
    headers = await issue_session_headers(sessions, account_id)
    return {'Cookie': headers['Cookie']}


async def test_resume_unavailable_and_conflict_results(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Show resume_unavailable for a missing or retired target and refuse approval."""
    async with isolated_db.begin() as db:
        owner = await db.get_one(DaemonOwner, administrator)
        owner.last_epoch = 8
        db.add(
            DaemonRegistration(
                owner_id=administrator,
                epoch=8,
                device_id='D2',
                device_name='모의 · Desk 2',
                os='macos',
                arch='arm64',
                approved_at=_START,
                credential_hash=sha256(b'retired-credential').digest(),
                credential_expires_at=_START + timedelta(days=30),
                retired_at=_START + timedelta(hours=1),
                retire_reason='revoked',
            )
        )
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        retired_payload = {
            'intent': 'resume',
            'login_method': 'device_code',
            'device_id': 'D2',
            'device_name': '모의 · Desk 2',
            'os': 'macos',
            'arch': 'arm64',
            'observed_at': contract_time(clock[0]),
            'isolation': {'mode': 'process', 'ready': True, 'reason': None},
            'known_registration': {
                'controller_id': 'qarness-web-ci',
                'account_ref': str(administrator),
                'device_epoch': 8,
            },
        }
        retired_prepare = await client.post('/v1/registrations/prepare', json=retired_payload)
        assert retired_prepare.status_code == 201
        retired_id = retired_prepare.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=1)
        _, retired_code = await _start_device(client, retired_id)
        assert (await _enter_code(client, headers, retired_code)).status_code == 200
        retired_view = await client.get(f'{API}/daemon/pairings/{retired_id}', headers=read_cookie(headers))
        assert retired_view.status_code == 200
        assert retired_view.json() == {
            'phase': 'resume_unavailable',
            'reason': 'revoked',
            'name': '모의 · Desk 2',
            'expiresAt': '2026-12-23T01:05:00Z',
        }
        retired_approve = await _approve(client, headers, retired_id, 8)
        assert_contract_error(retired_approve, 409, 'REGISTRATION_CONFLICT')
        retired_cancel = await client.post(f'{API}/daemon/pairings/{retired_id}/cancel', headers=headers)
        assert retired_cancel.status_code == 200
        assert retired_cancel.json() == {'phase': 'cancelled', 'callback': None}

        missing_payload = retired_payload | {
            'known_registration': retired_payload['known_registration'] | {'device_epoch': 99}
        }
        missing_prepare = await client.post('/v1/registrations/prepare', json=missing_payload)
        assert missing_prepare.status_code == 201
        missing_id = missing_prepare.json()['registration_request_id']
        _, missing_code = await _start_device(client, missing_id)
        assert (await _enter_code(client, headers, missing_code)).status_code == 200
        missing_view = await client.get(f'{API}/daemon/pairings/{missing_id}', headers=read_cookie(headers))
        assert missing_view.status_code == 200
        assert missing_view.json()['phase'] == 'resume_unavailable'
        assert missing_view.json()['reason'] == 'not_registered'
        missing_approve = await _approve(client, headers, missing_id, 8)
        assert_contract_error(missing_approve, 409, 'REGISTRATION_CONFLICT')

        wrong_controller_payload = retired_payload | {
            'known_registration': retired_payload['known_registration'] | {'controller_id': 'other'}
        }
        wrong_controller = await client.post('/v1/registrations/prepare', json=wrong_controller_payload)
        assert wrong_controller.status_code == 201
        wrong_id = wrong_controller.json()['registration_request_id']
        _, wrong_code = await _start_device(client, wrong_id)
        assert (await _enter_code(client, headers, wrong_code)).status_code == 200
        wrong_view = await client.get(f'{API}/daemon/pairings/{wrong_id}', headers=read_cookie(headers))
        assert wrong_view.json()['phase'] == 'resume_unavailable'
        assert wrong_view.json()['reason'] == 'not_registered'


async def test_registration_conflict_example_allows_only_the_first_exchange(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Approve both device-code PCs and let only the first exchange register."""
    async with isolated_db.begin() as db:
        (await db.get_one(DaemonOwner, administrator)).last_epoch = 7
    example = 'registration-conflict.json'
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        prepare_step = _step(example, 'prepare')
        clock[0] = _at(prepare_step['at'])
        first_prepare = await client.post('/v1/registrations/prepare', json=prepare_step['request']['json'])
        assert first_prepare.status_code == 201
        first_id = first_prepare.json()['registration_request_id']
        clock[0] = _at(_step(example, 'device')['at'])
        first_code, first_user_code = await _start_device(client, first_id)
        assert (await _enter_code(client, headers, first_user_code)).status_code == 200

        second_prepare_step = _step(example, 'second-prepare')
        clock[0] = _at(second_prepare_step['at'])
        second_prepare = await client.post('/v1/registrations/prepare', json=second_prepare_step['request']['json'])
        assert second_prepare.status_code == 201
        second_id = second_prepare.json()['registration_request_id']
        clock[0] = _at(_step(example, 'second-device')['at'])
        second_code, second_user_code = await _start_device(client, second_id)
        assert (await _enter_code(client, headers, second_user_code)).status_code == 200
        clock[0] = _at(_step(example, 'approve')['at'])
        assert (await _approve(client, headers, first_id, 0)).json() == {
            'phase': 'approved',
            'callback': None,
        }
        clock[0] = _at(_step(example, 'second-approve')['at'])
        assert (await _approve(client, headers, second_id, 0)).json() == {
            'phase': 'approved',
            'callback': None,
        }
        clock[0] = _at(_step(example, 'token')['at'])
        first_token = await client.post('/v1/auth/token', data=device_token_form(first_code))
        assert first_token.status_code == 200
        assert first_token.json()['device_epoch'] == 8
        clock[0] = _at(_step(example, 'second-token')['at'])
        refused = await client.post('/v1/auth/token', data=device_token_form(second_code))
        assert refused.status_code == 400
        assert refused.json() == {'error': 'registration_conflict'}
        clock[0] = _at(_step(example, 'second-token-again')['at'])
        again = await client.post('/v1/auth/token', data=device_token_form(second_code))
        assert again.status_code == 400
        assert again.json() == {'error': 'registration_conflict'}
        async with isolated_db() as db:
            second_pairing = await db.get_one(DaemonPairing, UUID(second_id))
            assert second_pairing.state == 'failed'
            assert second_pairing.fail_reason == 'changed'
            registrations = list(await db.scalars(select(DaemonRegistration)))
            assert len(registrations) == 1
            assert registrations[0].device_id == 'D2'
            assert await db.scalar(select(func.count()).select_from(Audit)) == 1


async def test_concurrent_device_exchanges_register_only_one_pc(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Serialize two approved device-code PCs so only the first exchange registers."""
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as setup_client:
        first = await prepare(setup_client, clock, login_method='device_code', device_id='D-one')
        first_id = first.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=1)
        first_device_code, first_user_code = await _start_device(setup_client, first_id)
        assert (await _enter_code(setup_client, headers, first_user_code)).status_code == 200
        second = await prepare(setup_client, clock, login_method='device_code', device_id='D-two')
        second_id = second.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=2)
        second_device_code, second_user_code = await _start_device(setup_client, second_id)
        assert (await _enter_code(setup_client, headers, second_user_code)).status_code == 200
        clock[0] = _START + timedelta(seconds=3)
        assert (await _approve(setup_client, headers, first_id, 0)).status_code == 200
        assert (await _approve(setup_client, headers, second_id, 0)).status_code == 200
    clock[0] = _START + timedelta(seconds=4)
    async with client_for_console() as first_client, client_for_console() as second_client:
        first_response, second_response = await asyncio.gather(
            first_client.post('/v1/auth/token', data=device_token_form(first_device_code)),
            second_client.post('/v1/auth/token', data=device_token_form(second_device_code)),
        )
    statuses = sorted([first_response.status_code, second_response.status_code])
    assert statuses == [200, 400]
    rejected = first_response if first_response.status_code == 400 else second_response
    assert rejected.json() == {'error': 'registration_conflict'}
    async with isolated_db() as db:
        registrations = list(await db.scalars(select(DaemonRegistration)))
        assert len(registrations) == 1
        assert registrations[0].epoch == 1
        assert registrations[0].device_id in ('D-one', 'D-two')
        loser_id = second_id if registrations[0].device_id == 'D-one' else first_id
        loser = await db.get_one(DaemonPairing, UUID(loser_id))
        assert loser.state == 'failed'
        assert loser.fail_reason == 'changed'
        assert await db.scalar(select(func.count()).select_from(Audit)) == 1


@pytest.mark.parametrize(('bound_to', 'resume_owner', 'actor', 'expected'), _ENTRY_ROWS)
async def test_entering_a_code_follows_the_contract_table(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    bound_to: str | None,
    resume_owner: str | None,
    actor: str,
    expected: str,
) -> None:
    """Open a code only for an unbound request or its own account, deciding the account before the deadline."""
    accounts = {'A': administrator, 'B': await _member(isolated_db, 'other@example.org')}
    bound_id = None if bound_to is None else accounts[bound_to]
    pairing_id = uuid4()
    user_code = 'BCDF-GHJK'
    async with isolated_db.begin() as db:
        db.add(
            DaemonPairing(
                id=pairing_id,
                intent='register' if resume_owner is None else 'resume',
                login_method='device_code',
                owner_id=bound_id,
                resume_owner_id=None if resume_owner is None else accounts[resume_owner],
                resume_epoch=None if resume_owner is None else 1,
                device_id='D-code',
                device_name='모의 · Test',
                os='macos',
                arch='arm64',
                checked_at=_START,
                expires_at=_START + timedelta(seconds=300),
                state='prepared' if bound_to is None else 'bound',
                user_code_hash=sha256(user_code.encode()).digest(),
            )
        )
    async with client_for_console() as client:
        headers = await issue_session_headers(isolated_db, accounts[actor])
        errors = {'NOT_FOUND': (404, 'NOT_FOUND'), 'WRONG_OWNER': (403, 'WRONG_OWNER')}

        clock[0] = _START + timedelta(seconds=301)
        late = await _enter_code(client, headers, user_code)
        assert_contract_error(late, *errors.get(expected, (409, 'PAIRING_EXPIRED')))

        clock[0] = _START + timedelta(seconds=1)
        response = await _enter_code(client, headers, user_code)
        if expected in errors:
            assert_contract_error(response, *errors[expected])
        else:
            assert response.json() == {'pairingId': str(pairing_id)}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, pairing_id)
        assert pairing.owner_id == (accounts[actor] if expected in ('bind', 'reopen') else bound_id)
