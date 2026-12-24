import asyncio

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import UUID, uuid4, uuid5

import pytest

from sqlalchemy import func, select

from backend.app.system.model import Audit
from backend.app.user.model import Account, DaemonOwner, DaemonPairing, DaemonRegistration
from backend.app.user.service import add_human
from backend.app.user.service import daemon as user_daemon
from tests.support.console_accounts import (
    API,
    ORIGIN_HEADER,
    assert_contract_error,
    client_for_console,
    issue_session_headers,
)
from tests.support.daemon_pairing import (
    REDIRECT_URI,
    STATE,
    authorization_form,
    authorize,
    contract_time,
    prepare,
    prepare_payload,
    read_cookie,
    start_authorized_request,
    token_form,
)

if TYPE_CHECKING:
    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

START = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Freeze the service clock and let each test advance it."""
    now = [START]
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


async def _registration(
    sessions: async_sessionmaker[AsyncSession],
    owner_id: UUID,
    *,
    epoch: int,
    device_id: str,
    approved_at: datetime,
) -> None:
    async with sessions.begin() as db:
        owner = await db.get_one(DaemonOwner, owner_id)
        owner.last_epoch = max(owner.last_epoch, epoch)
        db.add(
            DaemonRegistration(
                owner_id=owner_id,
                epoch=epoch,
                device_id=device_id,
                device_name='기존 PC',
                os='linux',
                arch='x64',
                approved_at=approved_at,
                credential_hash=sha256(f'credential-{epoch}'.encode()).digest(),
                credential_expires_at=approved_at + timedelta(days=30),
            )
        )


async def test_same_device_replacement_retires_the_previous_generation(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Replace the same PC, keep history and move old progress to disconnected."""
    async with client_for_console() as client:
        first = await start_authorized_request(client, clock, device_id='D2')
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = START + timedelta(seconds=20)
        approved = await _approve(client, headers, first.request_id, 0)
        assert approved.status_code == 200
        first_code = approved.json()['callback']['fields']['code']
        clock[0] = START + timedelta(seconds=21)
        first_issued = await client.post('/v1/auth/token', data=first.token_data(first_code))
        assert first_issued.status_code == 200
        assert first_issued.json()['device_epoch'] == 1

        clock[0] = START + timedelta(seconds=120)
        second = await start_authorized_request(client, clock, device_id='D2', device_name='모의 · Desk 2 B')
        clock[0] = START + timedelta(seconds=121)
        prompt = await client.get(f'{API}/daemon/pairings/{second.request_id}', headers=read_cookie(headers))
        assert prompt.status_code == 200
        prompt_body = prompt.json()
        assert prompt_body['phase'] == 'awaiting_approval'
        assert prompt_body['kind'] == 'replacement'
        assert prompt_body['generation'] == 1
        assert prompt_body['replaces'] == 'same_device'
        assert prompt_body['previousDevice'] == {
            'deviceId': 'D2',
            'name': '모의 · Desk 2',
            'os': 'macos',
            'arch': 'arm64',
            'connection': 'reconnect_required',
        }
        assert prompt_body['running'] == 0
        assert prompt_body['waiting'] == 0
        assert prompt_body['reviewing'] == 0
        assert prompt_body['waitingReview'] == 0

        clock[0] = START + timedelta(seconds=140)
        replacement = await _approve(client, headers, second.request_id, 1)
        assert replacement.status_code == 200
        second_code = replacement.json()['callback']['fields']['code']
        clock[0] = START + timedelta(seconds=141)
        second_issued = await client.post('/v1/auth/token', data=second.token_data(second_code))
        assert second_issued.status_code == 200, second_issued.text
        assert second_issued.json()['device_epoch'] == 2

        clock[0] = START + timedelta(seconds=142)
        old_view = await client.get(f'{API}/daemon/pairings/{first.request_id}', headers=read_cookie(headers))
        assert old_view.status_code == 200
        assert old_view.json() == {
            'phase': 'disconnected',
            'kind': 'initial',
            'name': '모의 · Desk 2',
            'replaces': None,
            'previousName': None,
            'expiresAt': None,
            'generation': 1,
            'reason': None,
        }
        new_view = await client.get(f'{API}/daemon/pairings/{second.request_id}', headers=read_cookie(headers))
        assert new_view.status_code == 200
        assert new_view.json()['phase'] == 'connecting'
        assert new_view.json()['kind'] == 'replacement'
        assert new_view.json()['generation'] == 2
        assert new_view.json()['replaces'] == 'same_device'
        assert new_view.json()['previousName'] == '모의 · Desk 2'

    async with isolated_db() as db:
        old_registration = await db.get_one(DaemonRegistration, (administrator, 1))
        assert old_registration.retired_at == START + timedelta(seconds=141)
        assert old_registration.retire_reason == 'replaced'
        new_registration = await db.get_one(DaemonRegistration, (administrator, 2))
        assert new_registration.retired_at is None
        owner = await db.get_one(DaemonOwner, administrator)
        assert owner.last_epoch == 2
        events = list(await db.scalars(select(Audit.event).order_by(Audit.at)))
        assert events == ['daemon_approved', 'daemon_replaced']
        subjects = list(await db.scalars(select(Audit.subject_id).order_by(Audit.at)))
        assert subjects == [uuid5(administrator, 'D2'), uuid5(administrator, 'D2')]


async def test_prepare_only_browser_request_is_not_found_for_all_web_actions(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Hide a browser request that has not passed authorize, even after its expiry."""
    async with client_for_console() as client:
        prepared = await prepare(client, clock, device_id='D-prepare-only')
        assert prepared.status_code == 201
        request_id = prepared.json()['registration_request_id']
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = START + timedelta(seconds=301)
        read = await client.get(f'{API}/daemon/pairings/{request_id}', headers=read_cookie(headers))
        assert_contract_error(read, 404, 'NOT_FOUND')
        approve = await _approve(client, headers, request_id, 0)
        assert_contract_error(approve, 404, 'NOT_FOUND')
        cancel = await client.post(f'{API}/daemon/pairings/{request_id}/cancel', headers=headers)
        assert_contract_error(cancel, 404, 'NOT_FOUND')
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(request_id))
        assert pairing.state == 'prepared'
        assert pairing.owner_id is None
        assert pairing.redirect_uri is None
        assert pairing.state_value is None
        assert pairing.code_challenge is None
        assert pairing.approved_at is None
        assert pairing.fail_reason is None
        assert pairing.expires_at == START + timedelta(seconds=300)


@pytest.mark.parametrize('phase', ['approved', 'cancelled'])
async def test_other_account_cannot_access_a_browser_request_after_owner_action(
    phase: str,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Hide an already approved or cancelled browser request from every other account."""
    async with isolated_db.begin() as db:
        member_id = await add_human(db, email=f'hidden-{phase}@example.org', hashed_password='fixture', role='user')
    async with client_for_console() as client:
        started = await start_authorized_request(client, clock, device_id='D-hidden')
        owner_headers = await issue_session_headers(isolated_db, administrator)
        other_headers = await issue_session_headers(isolated_db, member_id)
        clock[0] = START + timedelta(seconds=20)
        if phase == 'approved':
            action = await _approve(client, owner_headers, started.request_id, 0)
        else:
            action = await client.post(f'{API}/daemon/pairings/{started.request_id}/cancel', headers=owner_headers)
        assert action.status_code == 200
        read = await client.get(f'{API}/daemon/pairings/{started.request_id}', headers=read_cookie(other_headers))
        assert_contract_error(read, 404, 'NOT_FOUND')
        approve = await _approve(client, other_headers, started.request_id, 0)
        assert_contract_error(approve, 404, 'NOT_FOUND')
        cancel = await client.post(f'{API}/daemon/pairings/{started.request_id}/cancel', headers=other_headers)
        assert_contract_error(cancel, 404, 'NOT_FOUND')
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        assert pairing.state == ('approved' if phase == 'approved' else 'canceled')
        assert pairing.owner_id == administrator


@pytest.mark.parametrize(
    ('field', 'value', 'accepted'),
    [
        ('device_name', ' ', False),
        ('os', ' ', False),
        ('arch', '\t', False),
        ('os', '', False),
        ('arch', 'aarch64', True),
        ('os', 'macOS 27', True),
        ('device_id', 'D2', True),
        ('device_id', '', False),
    ],
)
async def test_prepare_text_vectors(
    field: str,
    value: str,
    accepted: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    administrator: UUID,
    clock: list[datetime],
) -> None:
    """Accept one-to-64-character prepare text and reject empty or whitespace-only values."""
    async with client_for_console() as client:
        payload = prepare_payload(observed_at=clock[0])
        payload[field] = value
        response = await client.post('/v1/registrations/prepare', json=payload)
        if accepted:
            assert response.status_code == 201, response.text
        else:
            assert response.status_code == 400
            assert response.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
            assert response.headers['cache-control'] == 'no-store'


async def test_conflict_and_cancel_block_reuse_and_hide_the_request(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Stop a conflicting initial request, cancel it once and hide it from another account."""
    async with client_for_console() as client:
        first = await start_authorized_request(client, clock, device_id='D2')
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = START + timedelta(seconds=20)
        approved = await _approve(client, headers, first.request_id, 0)
        assert approved.status_code == 200
        first_code = approved.json()['callback']['fields']['code']
        clock[0] = START + timedelta(seconds=21)
        token = await client.post('/v1/auth/token', data=first.token_data(first_code))
        assert token.status_code == 200

        async with isolated_db.begin() as db:
            member_id = await add_human(db, email='other@example.org', hashed_password='fixture', role='user')
        member_headers = await issue_session_headers(isolated_db, member_id)
        clock[0] = START + timedelta(seconds=120)
        second = await start_authorized_request(client, clock, device_id='D3', device_name='모의 · Desk 3')
        clock[0] = START + timedelta(seconds=121)

        member_view = await client.get(
            f'{API}/daemon/pairings/{second.request_id}', headers=read_cookie(member_headers)
        )
        assert member_view.status_code == 200
        assert member_view.json()['phase'] == 'awaiting_approval'
        assert member_view.json()['generation'] == 0
        assert member_view.json()['kind'] == 'initial'

        conflict = await client.get(f'{API}/daemon/pairings/{second.request_id}', headers=read_cookie(headers))
        assert conflict.status_code == 200
        conflict_body = conflict.json()
        assert set(conflict_body) == {
            'phase',
            'name',
            'os',
            'arch',
            'expiresAt',
            'currentDevice',
        }
        assert conflict_body['phase'] == 'registration_conflict'
        assert conflict_body['name'] == '모의 · Desk 3'
        assert conflict_body['os'] == 'macos'
        assert conflict_body['arch'] == 'arm64'
        assert conflict_body['expiresAt'] == '2026-12-23T01:07:00Z'
        assert conflict_body['currentDevice']['deviceId'] == 'D2'
        assert conflict_body['currentDevice']['name'] == '모의 · Desk 2'
        assert conflict_body['currentDevice']['connection'] == 'reconnect_required'

        refused = await _approve(client, headers, second.request_id, 1)
        assert_contract_error(refused, 409, 'REGISTRATION_CONFLICT')

        cancelled = await client.post(f'{API}/daemon/pairings/{second.request_id}/cancel', headers=headers)
        assert cancelled.status_code == 200
        assert cancelled.headers['cache-control'] == 'no-store'
        cancelled_body = cancelled.json()
        assert cancelled_body['phase'] == 'cancelled'
        assert cancelled_body['callback'] == {
            'action': REDIRECT_URI,
            'fields': {'state': STATE, 'error': 'access_denied'},
        }
        own_view = await client.get(f'{API}/daemon/pairings/{second.request_id}', headers=read_cookie(headers))
        assert own_view.status_code == 200
        assert own_view.json() == {'phase': 'cancelled', 'name': '모의 · Desk 3'}
        hidden = await client.get(f'{API}/daemon/pairings/{second.request_id}', headers=read_cookie(member_headers))
        assert_contract_error(hidden, 404, 'NOT_FOUND')

        used = await client.post(f'{API}/daemon/pairings/{second.request_id}/cancel', headers=headers)
        assert_contract_error(used, 409, 'PAIRING_USED')
        used_approve = await _approve(client, headers, second.request_id, 1)
        assert_contract_error(used_approve, 409, 'PAIRING_USED')

    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(second.request_id))
        assert pairing.state == 'canceled'
        assert pairing.owner_id == administrator
        assert pairing.approved_epoch is None
        assert await db.scalar(select(func.count()).select_from(Audit)) == 1


async def test_any_signed_in_human_can_view_and_approve_before_ownership(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Bind an unbound request to the approving human and restrict later reads to that owner."""
    async with isolated_db.begin() as db:
        member_id = await add_human(db, email='approver@example.org', hashed_password='fixture', role='user')
    async with client_for_console() as client:
        started = await start_authorized_request(client, clock, device_id='D4')
        admin_headers = await issue_session_headers(isolated_db, administrator)
        member_headers = await issue_session_headers(isolated_db, member_id)
        clock[0] = START + timedelta(seconds=20)
        prompt = await client.get(f'{API}/daemon/pairings/{started.request_id}', headers=read_cookie(admin_headers))
        assert prompt.status_code == 200
        assert prompt.json()['phase'] == 'awaiting_approval'
        approved = await _approve(client, member_headers, started.request_id, 0)
        assert approved.status_code == 200
        code = approved.json()['callback']['fields']['code']
        hidden = await client.get(f'{API}/daemon/pairings/{started.request_id}', headers=read_cookie(admin_headers))
        assert_contract_error(hidden, 404, 'NOT_FOUND')
        progress = await client.get(f'{API}/daemon/pairings/{started.request_id}', headers=read_cookie(member_headers))
        assert progress.status_code == 200
        assert progress.json()['phase'] == 'approved'
        assert progress.json()['expiresAt'] == '2026-12-23T01:01:20Z'
        clock[0] = START + timedelta(seconds=21)
        issued = await client.post('/v1/auth/token', data=started.token_data(code))
        assert issued.status_code == 200
        assert issued.json()['account_ref'] == str(member_id)
        used = await client.post(f'{API}/daemon/pairings/{started.request_id}/cancel', headers=member_headers)
        assert_contract_error(used, 409, 'PAIRING_USED')
        other_approve = await _approve(client, admin_headers, started.request_id, 0)
        assert_contract_error(other_approve, 404, 'NOT_FOUND')
    async with isolated_db() as db:
        registration = await db.get_one(DaemonRegistration, (member_id, 1))
        assert registration.device_id == 'D4'
        audit = await db.get_one(Audit, await db.scalar(select(Audit.id).limit(1)))
        assert audit.event == 'daemon_approved'
        assert audit.actor_id == member_id
        assert audit.details == {'actorRole': 'user'}


async def test_request_and_approved_deadlines_fail_expired_requests(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Reject expired unapproved requests and read approved deadlines as failed."""
    async with client_for_console() as client:
        expired = await start_authorized_request(client, clock, device_id='D2')
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = START + timedelta(seconds=300)
        read = await client.get(f'{API}/daemon/pairings/{expired.request_id}', headers=read_cookie(headers))
        assert_contract_error(read, 409, 'PAIRING_EXPIRED')
        refused_approve = await _approve(client, headers, expired.request_id, 0)
        assert_contract_error(refused_approve, 409, 'PAIRING_EXPIRED')
        refused_cancel = await client.post(f'{API}/daemon/pairings/{expired.request_id}/cancel', headers=headers)
        assert_contract_error(refused_cancel, 409, 'PAIRING_EXPIRED')

        clock[0] = START
        approved_late = await start_authorized_request(client, clock, device_id='D5')
        async with isolated_db.begin() as db:
            member_id = await add_human(db, email='member@example.org', hashed_password='fixture', role='user')
        member_headers = await issue_session_headers(isolated_db, member_id)
        clock[0] = START + timedelta(seconds=270)
        approved = await _approve(client, member_headers, approved_late.request_id, 0)
        assert approved.status_code == 200
        code = approved.json()['callback']['fields']['code']
        clock[0] = START + timedelta(seconds=300)
        failed = await client.get(
            f'{API}/daemon/pairings/{approved_late.request_id}', headers=read_cookie(member_headers)
        )
        assert failed.status_code == 200
        assert failed.json() == {
            'phase': 'failed',
            'kind': 'initial',
            'name': '모의 · Desk 2',
            'replaces': None,
            'previousName': None,
            'expiresAt': None,
            'generation': None,
            'reason': 'expired',
        }
        async with isolated_db.begin() as db:
            (await db.get_one(Account, member_id)).status = 'disabled'
        token = await client.post('/v1/auth/token', data=approved_late.token_data(code))
        assert token.status_code == 400
        assert token.json() == {'error': 'invalid_grant'}
        retry = await client.post('/v1/auth/token', data=approved_late.token_data(code))
        assert retry.status_code == 400
        assert retry.json() == {'error': 'invalid_grant'}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(approved_late.request_id))
        assert pairing.state == 'failed'
        assert pairing.fail_reason == 'expired'
        assert await db.scalar(select(func.count()).select_from(DaemonRegistration)) == 0


async def test_exchange_keeps_invalid_code_attempts_until_a_valid_exchange(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Keep the request open for a wrong code, verifier or redirect, then consume it once."""
    async with client_for_console() as client:
        started = await start_authorized_request(client, clock, device_id='D2')
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = START + timedelta(seconds=20)
        approved = await _approve(client, headers, started.request_id, 0)
        assert approved.status_code == 200
        code = approved.json()['callback']['fields']['code']
        clock[0] = START + timedelta(seconds=21)
        attempts = [
            token_form('unknown-code'),
            started.token_data(code) | {'code_verifier': 'x' * 43},
            started.token_data(code) | {'redirect_uri': 'http://127.0.0.1:49153/callback'},
        ]
        for data in attempts:
            response = await client.post('/v1/auth/token', data=data)
            assert response.status_code == 400
            assert response.json() == {'error': 'invalid_grant'}
            assert response.headers['cache-control'] == 'no-store'
        async with isolated_db() as db:
            pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
            assert pairing.state == 'approved'
            assert pairing.fail_reason is None

        issued = await client.post('/v1/auth/token', data=started.token_data(code))
        assert issued.status_code == 200
        assert issued.json()['device_epoch'] == 1
        reused = await client.post('/v1/auth/token', data=started.token_data(code))
        assert reused.status_code == 400
        assert reused.json() == {'error': 'invalid_grant'}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        assert pairing.state == 'completed'
        assert pairing.epoch == 1
        assert pairing.exchanged_at == START + timedelta(seconds=21)
        assert await db.scalar(select(func.count()).select_from(DaemonRegistration)) == 1
        assert await db.scalar(select(func.count()).select_from(Audit)) == 1


async def test_exchange_owner_disabled_returns_access_denied_and_closes(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Close an approved request with changed when its approving account is disabled."""
    async with client_for_console() as client:
        started = await start_authorized_request(client, clock, device_id='D5')
        async with isolated_db.begin() as db:
            member_id = await add_human(db, email='disabled@example.org', hashed_password='fixture', role='user')
        headers = await issue_session_headers(isolated_db, member_id)
        clock[0] = START + timedelta(seconds=20)
        approved = await _approve(client, headers, started.request_id, 0)
        assert approved.status_code == 200
        code = approved.json()['callback']['fields']['code']
        async with isolated_db.begin() as db:
            (await db.get_one(Account, member_id)).status = 'disabled'
        clock[0] = START + timedelta(seconds=21)
        first = await client.post('/v1/auth/token', data=started.token_data(code))
        assert first.status_code == 400
        assert first.json() == {'error': 'access_denied'}
        retry = await client.post('/v1/auth/token', data=started.token_data(code))
        assert retry.status_code == 400
        assert retry.json() == {'error': 'access_denied'}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        assert pairing.state == 'failed'
        assert pairing.fail_reason == 'changed'
        owner = await db.get_one(DaemonOwner, member_id)
        assert owner.last_epoch == 0
        assert await db.scalar(select(func.count()).select_from(DaemonRegistration)) == 0
        assert await db.scalar(select(func.count()).select_from(Audit)) == 0


async def test_exchange_other_device_registered_returns_registration_conflict(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Prefer registration_conflict over request_closed when another PC is active."""
    async with client_for_console() as client:
        started = await start_authorized_request(client, clock, device_id='D2')
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = START + timedelta(seconds=20)
        approved = await _approve(client, headers, started.request_id, 0)
        assert approved.status_code == 200
        code = approved.json()['callback']['fields']['code']
        clock[0] = START + timedelta(seconds=21)
        await _registration(isolated_db, administrator, epoch=1, device_id='D3', approved_at=START)
        first = await client.post('/v1/auth/token', data=started.token_data(code))
        assert first.status_code == 400
        assert first.json() == {'error': 'registration_conflict'}
        retry = await client.post('/v1/auth/token', data=started.token_data(code))
        assert retry.status_code == 400
        assert retry.json() == {'error': 'registration_conflict'}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        assert pairing.state == 'failed'
        assert pairing.fail_reason == 'changed'
        active = await db.scalar(
            select(DaemonRegistration).where(
                DaemonRegistration.owner_id == administrator, DaemonRegistration.retired_at.is_(None)
            )
        )
        assert active is not None
        assert active.epoch == 1
        assert active.device_id == 'D3'
        owner = await db.get_one(DaemonOwner, administrator)
        assert owner.last_epoch == 1
        assert await db.scalar(select(func.count()).select_from(DaemonRegistration)) == 1
        assert await db.scalar(select(func.count()).select_from(Audit)) == 0


async def test_exchange_generation_change_closes_with_changed_and_keeps_the_reason(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Fail invalid_grant when the approved generation is no longer current."""
    async with client_for_console() as client:
        started = await start_authorized_request(client, clock, device_id='D2')
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = START + timedelta(seconds=20)
        approved = await _approve(client, headers, started.request_id, 0)
        assert approved.status_code == 200
        code = approved.json()['callback']['fields']['code']
        clock[0] = START + timedelta(seconds=21)
        await _registration(isolated_db, administrator, epoch=1, device_id='D2', approved_at=START)
        first = await client.post('/v1/auth/token', data=started.token_data(code))
        assert first.status_code == 400
        assert first.json() == {'error': 'invalid_grant'}
        retry = await client.post('/v1/auth/token', data=started.token_data(code))
        assert retry.status_code == 400
        assert retry.json() == {'error': 'invalid_grant'}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        assert pairing.state == 'failed'
        assert pairing.fail_reason == 'changed'
        owner = await db.get_one(DaemonOwner, administrator)
        assert owner.last_epoch == 1
        assert await db.scalar(select(func.count()).select_from(DaemonRegistration)) == 1
        assert await db.scalar(select(func.count()).select_from(Audit)) == 0


async def test_concurrent_approve_and_cancel_leave_one_winner(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Serialize approve and cancel for one request and return PAIRING_USED to the loser."""
    async with client_for_console() as setup_client:
        started = await start_authorized_request(setup_client, clock, device_id='D2')
    headers = await issue_session_headers(isolated_db, administrator)
    clock[0] = START + timedelta(seconds=20)
    async with client_for_console() as first, client_for_console() as second:
        approve_response, cancel_response = await asyncio.gather(
            _approve(first, headers, started.request_id, 0),
            second.post(f'{API}/daemon/pairings/{started.request_id}/cancel', headers=headers),
        )
    responses = {approve_response.status_code: approve_response, cancel_response.status_code: cancel_response}
    assert sorted(responses) == [200, 409]
    winner = responses[200]
    loser = responses[409]
    assert_contract_error(loser, 409, 'PAIRING_USED')
    if winner is approve_response:
        assert winner.json()['phase'] == 'approved'
        assert set(winner.json()['callback']['fields']) == {'state', 'code'}
    else:
        assert winner.json()['phase'] == 'cancelled'
        assert set(winner.json()['callback']['fields']) == {'state', 'error'}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        assert pairing.state in ('approved', 'canceled')
        assert pairing.owner_id == administrator
        assert pairing.approved_epoch == (0 if pairing.state == 'approved' else None)
        assert await db.scalar(select(func.count()).select_from(Audit)) == 0


async def test_concurrent_token_exchange_issues_one_credential(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Serialize two exchange attempts so only one token and registration are committed."""
    async with client_for_console() as setup_client:
        started = await start_authorized_request(setup_client, clock, device_id='D2')
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = START + timedelta(seconds=20)
        approved = await _approve(setup_client, headers, started.request_id, 0)
        assert approved.status_code == 200
        code = approved.json()['callback']['fields']['code']
    clock[0] = START + timedelta(seconds=21)
    data = started.token_data(code)
    async with client_for_console() as first, client_for_console() as second:
        first_response, second_response = await asyncio.gather(
            first.post('/v1/auth/token', data=data),
            second.post('/v1/auth/token', data=data),
        )
    statuses = sorted([first_response.status_code, second_response.status_code])
    assert statuses == [200, 400]
    rejected = first_response if first_response.status_code == 400 else second_response
    assert rejected.json() == {'error': 'invalid_grant'}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        assert pairing.state == 'completed'
        assert pairing.exchanged_at == START + timedelta(seconds=21)
        assert await db.scalar(select(func.count()).select_from(DaemonRegistration)) == 1
        assert await db.scalar(select(func.count()).select_from(Audit)) == 1


async def test_authorize_checks_expiry_after_waiting_for_locks(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refuse authorize when the request deadline passes while the pairing lock is held."""
    async with client_for_console() as setup_client:
        prepared = await prepare(setup_client, clock, device_id='D-authorize-lock')
        assert prepared.status_code == 201
        request_id = prepared.json()['registration_request_id']

    entered = asyncio.Event()
    original_find_pairing = user_daemon.daemon_crud.find_pairing

    async def observed_find_pairing(db: AsyncSession, pairing_id: UUID, *, lock: bool = False) -> DaemonPairing | None:
        if lock:
            entered.set()
        return await original_find_pairing(db, pairing_id, lock=lock)

    monkeypatch.setattr(user_daemon.daemon_crud, 'find_pairing', observed_find_pairing)
    clock[0] = START + timedelta(seconds=299.5)
    async with client_for_console() as client, isolated_db.begin() as lock_db:
        await lock_db.scalar(select(DaemonPairing).where(DaemonPairing.id == UUID(request_id)).with_for_update())
        authorization = asyncio.create_task(client.post('/v1/auth/authorize', data=authorization_form(request_id)))
        await asyncio.wait_for(entered.wait(), timeout=5)
        clock[0] = START + timedelta(seconds=303)
    response = await asyncio.wait_for(authorization, timeout=5)

    assert response.status_code == 400
    assert response.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
    assert response.headers['cache-control'] == 'no-store'
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(request_id))
        assert pairing.state == 'prepared'
        assert pairing.redirect_uri is None
        assert pairing.state_value is None
        assert pairing.code_challenge is None


async def test_token_exchange_checks_expiry_after_waiting_for_locks(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refuse an authorization code whose deadline passes while the account lock is held."""
    async with client_for_console() as setup_client:
        started = await start_authorized_request(setup_client, clock, device_id='D2')
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = START + timedelta(seconds=20)
        approved = await _approve(setup_client, headers, started.request_id, 0)
        assert approved.status_code == 200
        code = approved.json()['callback']['fields']['code']

    entered = asyncio.Event()
    original_lock = user_daemon.accounts_service.lock_accounts

    async def observed_lock_accounts(db: AsyncSession, ids: list[UUID], *, nowait: bool = False) -> object:
        entered.set()
        return await original_lock(db, ids, nowait=nowait)

    monkeypatch.setattr(user_daemon.accounts_service, 'lock_accounts', observed_lock_accounts)
    clock[0] = START + timedelta(seconds=78.5)
    async with client_for_console() as client, isolated_db.begin() as lock_db:
        await lock_db.scalar(select(Account.id).where(Account.id == administrator).with_for_update())
        exchange = asyncio.create_task(client.post('/v1/auth/token', data=started.token_data(code)))
        await asyncio.wait_for(entered.wait(), timeout=5)
        clock[0] = START + timedelta(seconds=81.5)
    response = await asyncio.wait_for(exchange, timeout=5)

    assert response.status_code == 400
    assert response.json() == {'error': 'invalid_grant'}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        assert pairing.state == 'failed'
        assert pairing.fail_reason == 'expired'
        assert pairing.exchanged_at is None
        assert await db.scalar(select(func.count()).select_from(DaemonRegistration)) == 0
        assert await db.scalar(select(func.count()).select_from(Audit)) == 0


async def test_token_exchange_records_the_time_after_waiting_for_locks(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Record one post-lock timestamp on the exchange, registration credential and audit event."""
    async with client_for_console() as setup_client:
        started = await start_authorized_request(setup_client, clock, device_id='D2')
        headers = await issue_session_headers(isolated_db, administrator)
        clock[0] = START + timedelta(seconds=20)
        approved = await _approve(setup_client, headers, started.request_id, 0)
        assert approved.status_code == 200
        code = approved.json()['callback']['fields']['code']

    entered = asyncio.Event()
    original_lock = user_daemon.accounts_service.lock_accounts

    async def observed_lock_accounts(db: AsyncSession, ids: list[UUID], *, nowait: bool = False) -> object:
        entered.set()
        return await original_lock(db, ids, nowait=nowait)

    monkeypatch.setattr(user_daemon.accounts_service, 'lock_accounts', observed_lock_accounts)
    clock[0] = START + timedelta(seconds=50)
    async with client_for_console() as client, isolated_db.begin() as lock_db:
        await lock_db.scalar(select(Account.id).where(Account.id == administrator).with_for_update())
        exchange = asyncio.create_task(client.post('/v1/auth/token', data=started.token_data(code)))
        await asyncio.wait_for(entered.wait(), timeout=5)
        clock[0] = START + timedelta(seconds=53)
    response = await asyncio.wait_for(exchange, timeout=5)

    assert response.status_code == 200
    expected = START + timedelta(seconds=53)
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        registration = await db.get_one(DaemonRegistration, (administrator, 1))
        audit_row = await db.scalar(select(Audit))
        assert pairing.exchanged_at == expected
        assert registration.approved_at == expected
        assert registration.credential_expires_at == expected + timedelta(days=30)
        assert audit_row is not None
        assert audit_row.at == expected


@pytest.mark.parametrize('action', ['approve', 'cancel'])
async def test_pairing_writes_check_expiry_after_waiting_for_locks(
    action: str,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refuse approval and cancellation when the request expires while waiting for the owner lock."""
    async with client_for_console() as setup_client:
        started = await start_authorized_request(setup_client, clock, device_id='D2')
    headers = await issue_session_headers(isolated_db, administrator)

    entered = asyncio.Event()
    original_read_owner = user_daemon.daemon_crud.read_owner

    async def observed_read_owner(db: AsyncSession, owner_id: UUID, *, lock: bool = False) -> DaemonOwner | None:
        if lock:
            entered.set()
        return await original_read_owner(db, owner_id, lock=lock)

    monkeypatch.setattr(user_daemon.daemon_crud, 'read_owner', observed_read_owner)
    clock[0] = START + timedelta(seconds=299.5)
    async with client_for_console() as client, isolated_db.begin() as lock_db:
        await lock_db.scalar(select(DaemonOwner).where(DaemonOwner.owner_id == administrator).with_for_update())
        if action == 'approve':
            write = asyncio.create_task(_approve(client, headers, started.request_id, 0))
        else:
            write = asyncio.create_task(
                client.post(f'{API}/daemon/pairings/{started.request_id}/cancel', headers=headers)
            )
        await asyncio.wait_for(entered.wait(), timeout=5)
        clock[0] = START + timedelta(seconds=303)
    response = await asyncio.wait_for(write, timeout=5)

    assert_contract_error(response, 409, 'PAIRING_EXPIRED')
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        assert pairing.state == 'prepared'
        assert pairing.approved_at is None
        assert pairing.code_hash is None


async def test_approval_records_the_time_after_waiting_for_locks(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Record the post-lock approval time and code deadline."""
    async with client_for_console() as setup_client:
        started = await start_authorized_request(setup_client, clock, device_id='D2')
    headers = await issue_session_headers(isolated_db, administrator)

    entered = asyncio.Event()
    original_read_owner = user_daemon.daemon_crud.read_owner

    async def observed_read_owner(db: AsyncSession, owner_id: UUID, *, lock: bool = False) -> DaemonOwner | None:
        if lock:
            entered.set()
        return await original_read_owner(db, owner_id, lock=lock)

    monkeypatch.setattr(user_daemon.daemon_crud, 'read_owner', observed_read_owner)
    clock[0] = START + timedelta(seconds=20)
    async with client_for_console() as client, isolated_db.begin() as lock_db:
        await lock_db.scalar(select(DaemonOwner).where(DaemonOwner.owner_id == administrator).with_for_update())
        approval = asyncio.create_task(_approve(client, headers, started.request_id, 0))
        await asyncio.wait_for(entered.wait(), timeout=5)
        clock[0] = START + timedelta(seconds=23)
    response = await asyncio.wait_for(approval, timeout=5)

    assert response.status_code == 200
    expected = START + timedelta(seconds=23)
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(started.request_id))
        assert pairing.approved_at == expected
        assert pairing.code_expires_at == expected + timedelta(seconds=60)


async def test_prepare_rate_limit_is_ten_per_ip_and_recovers_after_the_window(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Allow ten prepares per minute, then answer the plain rate_limited error."""
    async with client_for_console() as client:
        for index in range(10):
            accepted = await prepare(client, clock, device_id=f'D{index}')
            assert accepted.status_code == 201, accepted.text
        blocked = await prepare(client, clock, device_id='D10')
        assert blocked.status_code == 429
        assert blocked.json() == {'error': {'code': 'rate_limited', 'retryable': True}}
        assert blocked.headers['cache-control'] == 'no-store'
        assert blocked.headers['retry-after'] == '60'
        clock[0] = START + timedelta(seconds=60)
        recovered = await prepare(client, clock, device_id='D11')
        assert recovered.status_code == 201
    async with isolated_db() as db:
        assert await db.scalar(select(func.count()).select_from(DaemonPairing)) == 11


async def test_auth_rate_limit_is_shared_by_authorize_token_and_device(
    administrator: UUID,
    clock: list[datetime],
) -> None:
    """Apply the sixty-per-minute auth limit across every auth endpoint."""
    async with client_for_console() as client:
        for _ in range(60):
            accepted = await client.post('/v1/auth/device')
            assert accepted.status_code == 400
            assert accepted.json() == {'error': 'invalid_request'}
            assert accepted.headers['cache-control'] == 'no-store'
        blocked = await client.post('/v1/auth/device')
        assert blocked.status_code == 429
        assert blocked.json() == {'error': {'code': 'rate_limited', 'retryable': True}}
        assert blocked.headers['retry-after'] == '60'
        authorize_blocked = await authorize(client, '00000000-0000-0000-0000-000000000000')
        assert authorize_blocked.status_code == 429
        assert authorize_blocked.json() == {'error': {'code': 'rate_limited', 'retryable': True}}
        token_blocked = await client.post('/v1/auth/token', data=token_form('unknown'))
        assert token_blocked.status_code == 429
        assert token_blocked.json() == {'error': {'code': 'rate_limited', 'retryable': True}}
        clock[0] = START + timedelta(seconds=60)
        recovered = await client.post('/v1/auth/device')
        assert recovered.status_code == 400
        assert recovered.json() == {'error': 'invalid_request'}


async def test_validation_preflight_and_body_limit_errors(administrator: UUID, clock: list[datetime]) -> None:
    """Decode requests into the plain or OAuth error envelopes before looking up state."""
    async with client_for_console() as client:
        bad_json = await client.post(
            '/v1/registrations/prepare',
            content=b'{',
            headers={'Content-Type': 'application/json'},
        )
        assert bad_json.status_code == 400
        assert bad_json.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
        assert bad_json.headers['cache-control'] == 'no-store'

        resume_with_both = prepare_payload(observed_at=START, intent='resume')
        resume_with_both['previous_request_id'] = '00000000-0000-0000-0000-000000000000'
        resume_with_both['known_registration'] = {
            'controller_id': 'C1',
            'account_ref': 'U1',
            'device_epoch': 1,
        }
        resume_with_none = prepare_payload(observed_at=START, intent='resume')
        resume_with_none['previous_request_id'] = None
        for payload in (
            prepare_payload(observed_at=START, intent='resume'),
            resume_with_both,
            resume_with_none,
            prepare_payload(observed_at=START, intent='replace') | {'previous_request_id': str(uuid4())},
            prepare_payload(observed_at=START) | {'known_registration': {'controller_id': 'C1'}},
        ):
            refused = await client.post('/v1/registrations/prepare', json=payload)
            assert refused.status_code == 400
            assert refused.json() == {'error': {'code': 'invalid_request', 'retryable': False}}

        not_ready = await prepare(client, clock, ready=False, reason='ledger_unavailable')
        assert not_ready.status_code == 422
        assert not_ready.json() == {'error': {'code': 'preflight_not_ready', 'retryable': False}}
        stale = await prepare(client, clock, observed_text=contract_time(START - timedelta(seconds=60)))
        assert stale.status_code == 422
        assert stale.json() == {'error': {'code': 'preflight_stale', 'retryable': False}}

        bad_authorize = await client.post('/v1/auth/authorize', data={'registration_request_id': 'x'})
        assert bad_authorize.status_code == 400
        assert bad_authorize.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
        bad_token = await client.post('/v1/auth/token', data={'grant_type': 'authorization_code'})
        assert bad_token.status_code == 400
        assert bad_token.json() == {'error': 'invalid_request'}
        assert bad_token.headers['cache-control'] == 'no-store'
        device_grant = await client.post('/v1/auth/token', data=token_form('x', grant_type='device_code'))
        assert device_grant.status_code == 400
        assert device_grant.json() == {'error': 'invalid_request'}
        device = await client.post('/v1/auth/device')
        assert device.status_code == 400
        assert device.json() == {'error': 'invalid_request'}
        assert device.headers['cache-control'] == 'no-store'
        bad_device = await client.post('/v1/auth/device', data={'client_id': 'other'})
        assert bad_device.status_code == 400
        assert bad_device.json() == {'error': 'invalid_request'}

        oversized = await client.post(
            '/v1/registrations/prepare',
            content=b'x' * 262145,
            headers={'Content-Type': 'application/json'},
        )
        assert oversized.status_code == 413
        assert oversized.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
        assert oversized.headers['cache-control'] == 'no-store'


async def test_validation_rejects_nul_fields_and_non_boolean_ready(administrator: UUID, clock: list[datetime]) -> None:
    """Reject NUL-bearing text fields and non-boolean isolation flags before touching storage."""
    async with client_for_console() as client:
        for payload in (
            prepare_payload(observed_at=clock[0], device_id='D\x002'),
            prepare_payload(observed_at=clock[0], device_name='모의 · Desk\x002'),
            prepare_payload(observed_at=clock[0], os='macos\x00'),
            prepare_payload(observed_at=clock[0], arch='arm64\x00'),
        ):
            response = await client.post('/v1/registrations/prepare', json=payload)
            assert response.status_code == 400, response.text
            assert response.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
            assert response.headers['cache-control'] == 'no-store'

        for ready in ('true', 'false', 1, 0):
            payload = prepare_payload(observed_at=clock[0])
            payload['isolation']['ready'] = ready
            response = await client.post('/v1/registrations/prepare', json=payload)
            assert response.status_code == 400
            assert response.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
            assert response.headers['cache-control'] == 'no-store'

        prepared = await prepare(client, clock, device_id='D-state')
        assert prepared.status_code == 201
        request_id = prepared.json()['registration_request_id']
        bad_state = await client.post(
            '/v1/auth/authorize',
            data=authorization_form(request_id, state='state\x00'),
        )
        assert bad_state.status_code == 400
        assert bad_state.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
        assert bad_state.headers['cache-control'] == 'no-store'


async def test_web_pairing_routes_enforce_session_origin_and_payload(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Require a full human session, matching Origin, tab user and valid approval body."""
    async with client_for_console() as client:
        unauthenticated = await client.get(f'{API}/daemon/pairings/{uuid4()}')
        assert_contract_error(unauthenticated, 401, 'SESSION_EXPIRED')
        started = await start_authorized_request(client, clock, device_id='D6')
        headers = await issue_session_headers(isolated_db, administrator)
        malformed = await client.get(f'{API}/daemon/pairings/not-a-uuid', headers=read_cookie(headers))
        assert_contract_error(malformed, 404, 'NOT_FOUND')
        clock[0] = START + timedelta(seconds=20)
        no_origin = await client.post(
            f'{API}/daemon/pairings/{started.request_id}/approve',
            headers={'Cookie': headers['Cookie'], 'X-QA-User': str(administrator)},
            json={'expectedGeneration': 0},
        )
        assert_contract_error(no_origin, 403, 'ORIGIN_MISMATCH')
        no_tab = await client.post(
            f'{API}/daemon/pairings/{started.request_id}/approve',
            headers={'Cookie': headers['Cookie'], 'Origin': ORIGIN_HEADER['Origin']},
            json={'expectedGeneration': 0},
        )
        assert_contract_error(no_tab, 403, 'FORBIDDEN')
        no_cookie = await client.post(
            f'{API}/daemon/pairings/{started.request_id}/approve',
            headers={
                'Origin': ORIGIN_HEADER['Origin'],
                'X-QA-User': str(administrator),
                'Authorization': 'Bearer synthetic',
            },
            json={'expectedGeneration': 0},
        )
        assert_contract_error(no_cookie, 403, 'FORBIDDEN')
        for payload in ({}, {'expectedGeneration': -1}, {'expectedGeneration': 0, 'extra': True}):
            invalid = await client.post(
                f'{API}/daemon/pairings/{started.request_id}/approve',
                headers=headers,
                json=payload,
            )
            assert_contract_error(invalid, 422, 'INVALID_PAYLOAD')
        cancelled_without_origin = await client.post(
            f'{API}/daemon/pairings/{started.request_id}/cancel',
            headers={'Cookie': headers['Cookie'], 'X-QA-User': str(administrator)},
        )
        assert_contract_error(cancelled_without_origin, 403, 'ORIGIN_MISMATCH')
        cancelled_without_session = await client.post(
            f'{API}/daemon/pairings/{started.request_id}/cancel', headers=ORIGIN_HEADER
        )
        assert_contract_error(cancelled_without_session, 401, 'SESSION_EXPIRED')
        malformed_approve = await _approve(client, headers, 'not-a-uuid', 0)
        assert_contract_error(malformed_approve, 404, 'NOT_FOUND')
        valid = await _approve(client, headers, started.request_id, 0)
        assert valid.status_code == 200

        unbound = await prepare(client, clock, device_id='D7')
        assert unbound.status_code == 201
        request_id = unbound.json()['registration_request_id']
        unopened = await client.post(f'{API}/daemon/pairings/{request_id}/cancel', headers=headers)
        assert_contract_error(unopened, 404, 'NOT_FOUND')
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(request_id))
        assert pairing.state == 'prepared'
        assert pairing.owner_id is None
