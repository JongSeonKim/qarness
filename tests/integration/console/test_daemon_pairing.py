import json

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

import pytest

from sqlalchemy import select

from backend.app.system.model import Audit
from backend.app.user.model import DaemonOwner, DaemonPairing, DaemonRegistration
from backend.app.user.service import daemon as user_daemon
from tests.support.console_accounts import (
    API,
    client_for_console,
    issue_session_headers,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_FIXTURES = Path(__file__).resolve().parents[2] / 'fixtures/daemon'
_START = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)


def _fixture(name: str) -> dict:
    return json.loads((_FIXTURES / name).read_text(encoding='utf-8'))


def _step(name: str, step_id: str) -> dict:
    return next(step for step in _fixture(name)['steps'] if step['id'] == step_id)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Freeze the service clock for contract timestamp assertions."""
    now = [_START]
    monkeypatch.setattr(user_daemon, 'now_utc', lambda: now[0])
    return now


async def _read_cookie(sessions: async_sessionmaker[AsyncSession], account_id: UUID) -> dict[str, str]:
    headers = await issue_session_headers(sessions, account_id)
    return {'Cookie': headers['Cookie']}


async def test_browser_registration_follows_the_contract_example(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Complete prepare, authorize, approve and token exchange with the example payloads."""
    example = _fixture('registration-browser.json')
    samples = example['samples']
    async with isolated_db.begin() as db:
        owner = await db.get_one(DaemonOwner, administrator)
        owner.last_epoch = 7

    async with client_for_console() as client:
        prepare_step = _step('registration-browser.json', 'prepare')
        prepared = await client.post(
            '/v1/registrations/prepare',
            json=prepare_step['request']['json'],
        )
        assert prepared.status_code == 201
        assert prepared.headers['cache-control'] == 'no-store'
        prepared_body = prepared.json()
        assert set(prepared_body) == {
            'controller_id',
            'registration_request_id',
            'expires_at',
            'check_expires_at',
        }
        assert prepared_body['controller_id'] == 'qarness-web-ci'
        assert prepared_body['expires_at'] == '2026-12-23T01:05:00.000Z'
        assert prepared_body['check_expires_at'] == '2026-12-23T01:05:00.000Z'
        request_id = prepared_body['registration_request_id']
        assert UUID(request_id)

        authorize_step = _step('registration-browser.json', 'authorize')
        form = {}
        for key, value in authorize_step['request']['form'].items():
            substituted = value.replace('${registration_request_id}', request_id)
            for sample_key, sample_value in samples.items():
                substituted = substituted.replace(f'${{{sample_key}}}', str(sample_value))
            form[key] = substituted
        clock[0] = datetime(2026, 12, 23, 1, 0, 1, tzinfo=UTC)
        authorized = await client.post('/v1/auth/authorize', data=form)
        assert authorized.status_code == 303
        assert authorized.headers['location'] == f'/daemon/connect?request={request_id}'
        assert authorized.headers['cache-control'] == 'no-store'
        assert authorized.content == b''

        cookie = await _read_cookie(isolated_db, administrator)
        clock[0] = datetime(2026, 12, 23, 1, 0, 2, tzinfo=UTC)
        prompt = await client.get(f'{API}/daemon/pairings/{request_id}', headers=cookie)
        assert prompt.status_code == 200
        prompt_body = prompt.json()
        assert prompt_body == {
            'phase': 'awaiting_approval',
            'kind': 'initial',
            'name': '모의 · Desk 2',
            'os': 'macos',
            'arch': 'arm64',
            'checkedAt': '2026-12-23T01:00:00Z',
            'createdAt': '2026-12-23T01:00:00Z',
            'expiresAt': '2026-12-23T01:05:00Z',
            'generation': 0,
            'previousDevice': None,
            'replaces': None,
            'running': 0,
            'waiting': 0,
            'reviewing': 0,
            'waitingReview': 0,
        }

        clock[0] = datetime(2026, 12, 23, 1, 0, 20, tzinfo=UTC)
        write_headers = await issue_session_headers(isolated_db, administrator)
        approved = await client.post(
            f'{API}/daemon/pairings/{request_id}/approve',
            headers=write_headers,
            json={'expectedGeneration': 0},
        )
        assert approved.status_code == 200
        assert approved.headers['cache-control'] == 'no-store'
        approved_body = approved.json()
        assert set(approved_body) == {'phase', 'callback'}
        assert approved_body['phase'] == 'approved'
        callback = approved_body['callback']
        assert callback['action'] == samples['redirect_uri']
        assert set(callback['fields']) == {'state', 'code'}
        assert callback['fields']['state'] == samples['state']
        raw_code = callback['fields']['code']
        assert raw_code != samples['code']

        clock[0] = datetime(2026, 12, 23, 1, 0, 21, tzinfo=UTC)
        progress = await client.get(f'{API}/daemon/pairings/{request_id}', headers=cookie)
        assert progress.status_code == 200
        assert progress.json()['phase'] == 'approved'
        assert progress.json()['expiresAt'] == '2026-12-23T01:01:20Z'
        assert progress.json()['generation'] is None

        token_step = _step('registration-browser.json', 'token')
        token_form = {
            key: (
                value
                .replace('${code}', raw_code)
                .replace('${redirect_uri}', samples['redirect_uri'])
                .replace('${code_verifier}', samples['code_verifier'])
            )
            for key, value in token_step['request']['form'].items()
        }
        issued = await client.post('/v1/auth/token', data=token_form)
        assert issued.status_code == 200, issued.text
        assert issued.headers['cache-control'] == 'no-store'
        token_body = issued.json()
        assert set(token_body) == {
            'controller_id',
            'account_ref',
            'device_id',
            'device_epoch',
            'access_token',
            'token_type',
            'expires_at',
        }
        assert token_body['controller_id'] == prepared_body['controller_id']
        assert token_body['account_ref'] == str(administrator)
        assert token_body['device_id'] == 'D2'
        assert token_body['device_epoch'] == 8
        assert token_body['token_type'] == 'Bearer'
        assert token_body['expires_at'] == '2027-01-22T01:00:21.000Z'
        access_token = token_body['access_token']
        assert access_token != raw_code

        clock[0] = datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
        reused = await client.post('/v1/auth/token', data=token_form)
        assert reused.status_code == 400
        assert reused.json() == {'error': 'invalid_grant'}
        assert reused.headers['cache-control'] == 'no-store'

        connecting = await client.get(f'{API}/daemon/pairings/{request_id}', headers=cookie)
        assert connecting.status_code == 200
        assert connecting.json()['phase'] == 'connecting'
        assert connecting.json()['kind'] == 'initial'
        assert connecting.json()['generation'] == 8
        assert connecting.json()['replaces'] is None
        assert connecting.json()['previousName'] is None
        assert connecting.json()['expiresAt'] is None
        assert connecting.json()['reason'] is None

        clock[0] = datetime(2026, 12, 23, 1, 1, 21, tzinfo=UTC)
        reconnect = await client.get(f'{API}/daemon/pairings/{request_id}', headers=cookie)
        assert reconnect.status_code == 200
        assert reconnect.json()['phase'] == 'reconnect_required'

    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(request_id))
        assert pairing.state == 'completed'
        assert pairing.epoch == 8
        assert pairing.code_hash == sha256(raw_code.encode()).digest()
        assert raw_code not in str(pairing.__dict__)
        registration = await db.get_one(DaemonRegistration, (administrator, 8))
        assert registration.credential_hash == sha256(access_token.encode()).digest()
        assert access_token not in str(registration.__dict__)
        owner = await db.get_one(DaemonOwner, administrator)
        assert owner.last_epoch == 8
        audits = list(await db.scalars(select(Audit).where(Audit.event == 'daemon_approved')))
        assert len(audits) == 1
        audit = audits[0]
        assert audit.source == 'web'
        assert audit.subject_type == 'device'
        assert audit.subject_id == uuid5(administrator, 'D2')
        assert audit.subject_id != UUID(request_id)
        assert audit.actor_id == administrator
        assert audit.at == datetime(2026, 12, 23, 1, 0, 21, tzinfo=UTC)
        assert raw_code not in str(audit.__dict__)
        assert access_token not in str(audit.__dict__)


async def test_denied_example_cancels_and_rejects_unready_or_stale_checks(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Follow the denied example through authorize, cancel and preflight refusals."""
    example = _fixture('registration-denied.json')
    samples = example['samples']

    def substitute(value: str, request_id: str) -> str:
        value = value.replace('${registration_request_id}', request_id)
        for name, sample in samples.items():
            value = value.replace(f'${{{name}}}', str(sample))
        return value

    async with client_for_console() as client:
        prepare_step = _step('registration-denied.json', 'prepare')
        prepared = await client.post('/v1/registrations/prepare', json=prepare_step['request']['json'])
        assert prepared.status_code == 201
        request_id = prepared.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=1)
        authorize_step = _step('registration-denied.json', 'authorize')
        form = {key: substitute(value, request_id) for key, value in authorize_step['request']['form'].items()}
        authorized = await client.post('/v1/auth/authorize', data=form)
        assert authorized.status_code == 303

        clock[0] = _START + timedelta(seconds=10)
        headers = await issue_session_headers(isolated_db, administrator)
        cancelled = await client.post(f'{API}/daemon/pairings/{request_id}/cancel', headers=headers)
        assert cancelled.status_code == 200
        assert cancelled.json() == {
            'phase': 'cancelled',
            'callback': {
                'action': samples['redirect_uri'],
                'fields': {'state': samples['state'], 'error': 'access_denied'},
            },
        }
        cookie = {'Cookie': headers['Cookie']}
        view = await client.get(f'{API}/daemon/pairings/{request_id}', headers=cookie)
        assert view.status_code == 200
        assert view.json() == {'phase': 'cancelled', 'name': prepare_step['request']['json']['device_name']}

        clock[0] = datetime(2026, 12, 23, 1, 2, 0, tzinfo=UTC)
        stale_step = _step('registration-denied.json', 'stale-check')
        stale = await client.post('/v1/registrations/prepare', json=stale_step['request']['json'])
        assert stale.status_code == 422
        assert stale.json() == {'error': {'code': 'preflight_stale', 'retryable': False}}

        clock[0] = datetime(2026, 12, 23, 1, 2, 1, tzinfo=UTC)
        not_ready_step = _step('registration-denied.json', 'not-ready')
        not_ready = await client.post('/v1/registrations/prepare', json=not_ready_step['request']['json'])
        assert not_ready.status_code == 422
        assert not_ready.json() == {'error': {'code': 'preflight_not_ready', 'retryable': False}}
