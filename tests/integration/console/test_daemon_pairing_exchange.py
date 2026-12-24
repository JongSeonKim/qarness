"""Contract exchange check order and closing results."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from sqlalchemy import func, select

from backend.app.system.model import Audit
from backend.app.user.domain import daemon as daemon_domain
from backend.app.user.model import Account, DaemonOwner, DaemonPairing, DaemonRegistration
from backend.app.user.service import add_human
from backend.app.user.service import daemon as user_daemon
from tests.support.console_accounts import (
    API,
    client_for_console,
    issue_session_headers,
)
from tests.support.daemon_pairing import (
    REDIRECT_URI,
    STATE,
    VERIFIER,
    device_form,
    device_token_form,
    pkce_challenge,
    prepare,
    read_cookie,
    token_form,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_START = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)

# Every row of the contract exchange_order table.
_EXCHANGE_CASES = [
    pytest.param(
        'browser',
        'register',
        ('other_device_registered', 'generation_changed'),
        'registration_conflict',
        'failed',
        id='browser-register-conflict',
    ),
    pytest.param(
        'browser',
        'register',
        ('generation_changed',),
        'invalid_grant',
        'failed',
        id='browser-register-generation-changed',
    ),
    pytest.param(
        'browser',
        'resume',
        ('registration_retired', 'generation_changed'),
        'revoked',
        'failed',
        id='browser-resume-retired-generation-changed',
    ),
    pytest.param(
        'browser',
        'resume',
        ('registration_retired',),
        'revoked',
        'failed',
        id='browser-resume-retired',
    ),
    pytest.param(
        'browser',
        'resume',
        ('registration_missing',),
        'not_registered',
        'failed',
        id='browser-resume-missing',
    ),
    pytest.param(
        'browser',
        'resume',
        ('generation_changed',),
        None,
        'completed',
        id='browser-resume-generation-changed-ignored',
    ),
    pytest.param(
        'browser',
        'register',
        ('owner_disabled', 'request_closed'),
        'access_denied',
        'failed',
        id='browser-register-disabled',
    ),
    pytest.param(
        'device_code',
        'resume',
        ('owner_disabled', 'registration_retired'),
        'access_denied',
        'failed',
        id='device-resume-disabled-retired',
    ),
    pytest.param(
        'device_code',
        'register',
        ('other_device_registered', 'request_closed'),
        'registration_conflict',
        'failed',
        id='device-register-repeat-conflict',
    ),
    pytest.param(
        'device_code',
        'resume',
        ('registration_retired', 'request_closed'),
        'revoked',
        'failed',
        id='device-resume-retired-closed',
    ),
    pytest.param(
        'device_code',
        'register',
        ('request_closed',),
        'invalid_grant',
        'failed',
        id='device-register-reenabled',
    ),
    pytest.param(
        'browser',
        'register',
        ('wrong_code_or_verifier', 'owner_disabled'),
        'invalid_grant',
        'approved',
        id='browser-register-wrong-code-kept',
    ),
    pytest.param(
        'browser',
        'resume',
        ('code_used', 'registration_retired'),
        'invalid_grant',
        'completed',
        id='browser-resume-code-used-kept',
    ),
    pytest.param(
        'device_code',
        'register',
        (),
        None,
        'completed',
        id='device-register-success',
    ),
    pytest.param(
        'browser',
        'replace',
        ('generation_changed',),
        'invalid_grant',
        'failed',
        id='browser-replace-generation-changed',
    ),
    pytest.param(
        'browser', 'replace', ('other_device_registered',), None, 'completed', id='browser-replace-other-device'
    ),
    pytest.param('browser', 'replace', ('request_closed',), 'invalid_grant', 'failed', id='browser-replace-closed'),
    pytest.param(
        'browser',
        'replace',
        ('code_expired', 'generation_changed'),
        'invalid_grant',
        'failed',
        id='browser-replace-expired',
    ),
    pytest.param(
        'device_code',
        'replace',
        ('code_expired', 'generation_changed'),
        'expired_token',
        'failed',
        id='device-replace-expired',
    ),
]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Freeze the service clock at the exchange moment."""
    now = [_START + timedelta(seconds=20)]
    monkeypatch.setattr(user_daemon, 'now_utc', lambda: now[0])
    return now


async def _seed_exchange_case(
    sessions: async_sessionmaker[AsyncSession],
    owner_id: UUID,
    *,
    login_method: str,
    intent: str,
    conditions: tuple[str, ...],
) -> tuple[UUID, str, str]:
    """Create the owner, registrations and approved pairing for one contract row."""
    conditions_set = set(conditions)
    raw_code = f'browser-code-{uuid4()}'
    raw_device_code = f'device-code-{uuid4()}'
    async with sessions.begin() as db:
        if 'owner_disabled' in conditions_set:
            owner_id = await add_human(
                db, email=f'disabled-{uuid4()}@example.org', hashed_password='fixture', role='user'
            )
        account = await db.get_one(Account, owner_id)
        if 'owner_disabled' in conditions_set:
            account.status = 'disabled'
        owner = await db.get_one(DaemonOwner, owner_id)
        owner.last_epoch = 0
        registration_epoch = (
            8
            if intent == 'resume'
            or 'other_device_registered' in conditions_set
            or 'generation_changed' in conditions_set
            else None
        )
        if registration_epoch is not None and 'registration_missing' not in conditions_set:
            retired = 'registration_retired' in conditions_set
            device_id = 'D3' if 'other_device_registered' in conditions_set else 'D2'
            db.add(
                DaemonRegistration(
                    owner_id=owner_id,
                    epoch=registration_epoch,
                    device_id=device_id,
                    device_name='기존 PC',
                    os='linux',
                    arch='x64',
                    approved_at=_START,
                    credential_hash=sha256(f'old-{uuid4()}'.encode()).digest(),
                    credential_expires_at=_START + timedelta(days=30),
                    retired_at=_START + timedelta(seconds=5) if retired else None,
                    retire_reason='revoked' if retired else None,
                )
            )
            owner.last_epoch = registration_epoch
        if 'request_closed' in conditions_set:
            state = 'failed'
            fail_reason = 'changed'
        elif 'code_used' in conditions_set:
            state = 'completed'
            fail_reason = None
        else:
            state = 'approved'
            fail_reason = None
        if intent == 'resume':
            approved_epoch = 7 if 'generation_changed' in conditions_set else 8
            resume_epoch: int | None = 8
        else:
            # A replacement approved against the current generation passes the last check.
            current = intent == 'replace' and 'generation_changed' not in conditions_set
            approved_epoch = owner.last_epoch if current else 0
            resume_epoch = None
        expired = _START + timedelta(seconds=10) if 'code_expired' in conditions_set else None
        pairing = DaemonPairing(
            id=uuid4(),
            intent=intent,
            login_method=login_method,
            device_id='D2',
            device_name='모의 · Desk 2',
            os='macos',
            arch='arm64',
            checked_at=_START,
            expires_at=expired or _START + timedelta(seconds=300),
            owner_id=owner_id,
            state=state,
            approved_epoch=approved_epoch,
            approved_at=_START + timedelta(seconds=10),
            exchanged_at=_START + timedelta(seconds=15) if state == 'completed' else None,
            fail_reason=fail_reason,
            epoch=8 if state == 'completed' else None,
            resume_owner_id=owner_id if intent == 'resume' else None,
            resume_epoch=resume_epoch,
            redirect_uri=REDIRECT_URI if login_method == 'browser' else None,
            state_value=STATE if login_method == 'browser' else None,
            code_challenge=pkce_challenge(VERIFIER) if login_method == 'browser' else None,
            code_hash=daemon_domain.secret_digest(raw_code) if login_method == 'browser' else None,
            code_expires_at=(expired or _START + timedelta(seconds=70)) if login_method == 'browser' else None,
            device_code_hash=(daemon_domain.secret_digest(raw_device_code) if login_method == 'device_code' else None),
            poll_interval=5,
            last_poll_at=_START + timedelta(seconds=1) if login_method == 'device_code' else None,
        )
        db.add(pairing)
        return pairing.id, raw_code, raw_device_code


@pytest.mark.parametrize(
    ('login_method', 'intent', 'conditions', 'expected_error', 'expected_state'),
    _EXCHANGE_CASES,
)
async def test_exchange_order_matches_the_contract_table(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    login_method: str,
    intent: str,
    conditions: tuple[str, ...],
    expected_error: str | None,
    expected_state: str,
) -> None:
    """Return the first failing check and close or keep the request as contracted."""
    pairing_id, raw_code, raw_device_code = await _seed_exchange_case(
        isolated_db,
        administrator,
        login_method=login_method,
        intent=intent,
        conditions=conditions,
    )
    async with client_for_console() as client:
        if login_method == 'browser':
            if 'wrong_code_or_verifier' in conditions:
                form = token_form(raw_code, verifier='x' * 43)
            else:
                form = token_form(raw_code)
        else:
            form = device_token_form(raw_device_code)
        response = await client.post('/v1/auth/token', data=form)
    if expected_error is None:
        assert response.status_code == 200, response.text
    else:
        assert response.status_code == 400
        assert response.json() == {'error': expected_error}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, pairing_id)
        assert pairing.state == expected_state
        if expected_state == 'failed':
            assert pairing.fail_reason == ('expired' if 'code_expired' in conditions else 'changed')
        if expected_state == 'completed' and expected_error is None:
            assert pairing.epoch is not None
            assert pairing.fail_reason is None
        if expected_error is not None and expected_state in ('approved', 'completed'):
            assert pairing.fail_reason is None


async def test_expired_browser_and_device_codes_close_with_the_contract_errors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Return invalid_grant or expired_token for an expired approved request."""
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        browser_prepare = await prepare(client, clock, device_id='D-browser')
        browser_id = browser_prepare.json()['registration_request_id']
        await client.post(
            '/v1/auth/authorize',
            data={
                'registration_request_id': browser_id,
                'response_type': 'code',
                'client_id': 'agent-daemon',
                'redirect_uri': REDIRECT_URI,
                'response_mode': 'form_post',
                'state': STATE,
                'code_challenge': pkce_challenge(VERIFIER),
                'code_challenge_method': 'S256',
            },
        )
        clock[0] = _START + timedelta(seconds=20)
        approved = await client.post(
            f'{API}/daemon/pairings/{browser_id}/approve',
            headers=headers,
            json={'expectedGeneration': 0},
        )
        browser_code = approved.json()['callback']['fields']['code']
        clock[0] = _START + timedelta(seconds=81)
        browser_token = await client.post('/v1/auth/token', data=token_form(browser_code))
        assert browser_token.status_code == 400
        assert browser_token.json() == {'error': 'invalid_grant'}

        clock[0] = _START + timedelta(seconds=100)
        device_prepare = await prepare(client, clock, login_method='device_code', device_id='D-device')
        device_id = device_prepare.json()['registration_request_id']
        clock[0] = _START + timedelta(seconds=101)
        device_response = await client.post('/v1/auth/device', data=device_form(device_id))
        device_body = device_response.json()
        entered = await client.post(
            f'{API}/daemon/device-code',
            headers=headers,
            json={'userCode': device_body['user_code']},
        )
        assert entered.status_code == 200
        clock[0] = _START + timedelta(seconds=102)
        assert (
            await client.post(
                f'{API}/daemon/pairings/{device_id}/approve',
                headers=headers,
                json={'expectedGeneration': 0},
            )
        ).status_code == 200
        clock[0] = _START + timedelta(seconds=102 + 300)
        device_token = await client.post('/v1/auth/token', data=device_token_form(device_body['device_code']))
        assert device_token.status_code == 400
        assert device_token.json() == {'error': 'expired_token'}
        async with isolated_db() as db:
            browser_pairing = await db.get_one(DaemonPairing, UUID(browser_id))
            assert browser_pairing.state == 'failed'
            assert browser_pairing.fail_reason == 'expired'
            device_pairing = await db.get_one(DaemonPairing, UUID(device_id))
            assert device_pairing.state == 'failed'
            assert device_pairing.fail_reason == 'expired'
        progress = await client.get(f'{API}/daemon/pairings/{browser_id}', headers=read_cookie(headers))
        assert progress.json()['phase'] == 'failed'
        assert progress.json()['reason'] == 'expired'


async def test_resume_registration_and_audit_for_completed_exchange(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Keep one registration and log daemon_approved when a resume exchanges."""
    pairing_id, raw_code, _ = await _seed_exchange_case(
        isolated_db,
        administrator,
        login_method='browser',
        intent='resume',
        conditions=('generation_changed',),
    )
    async with client_for_console() as client:
        response = await client.post('/v1/auth/token', data=token_form(raw_code))
    assert response.status_code == 200, response.text
    assert response.json()['device_epoch'] == 8
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, pairing_id)
        assert pairing.epoch == 8
        owner = await db.get_one(DaemonOwner, administrator)
        assert owner.last_epoch == 8
        registration = await db.get_one(DaemonRegistration, (administrator, 8))
        assert registration.retired_at is None
        assert registration.first_hello_at is None
        audit = await db.scalar(select(Audit))
        assert audit is not None
        assert audit.event == 'daemon_approved'
        assert await db.scalar(select(func.count()).select_from(Audit)) == 1
