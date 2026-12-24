import asyncio

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from sqlalchemy import select

from backend.app.user.model import DaemonPairing
from backend.app.user.service import daemon as user_daemon
from tests.support.console_accounts import (
    API,
    client_for_console,
    issue_session_headers,
)
from tests.support.daemon_pairing import (
    authorize,
    device_token_form,
    prepare,
    prepare_payload,
    read_cookie,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_START = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Freeze the service clock for cleanup and approval timing."""
    now = [_START]
    monkeypatch.setattr(user_daemon, 'now_utc', lambda: now[0])
    return now


def _resume_payload(*, observed_at: datetime, previous_request_id: str) -> dict[str, object]:
    return prepare_payload(observed_at=observed_at, intent='resume', device_id='D-resume') | {
        'previous_request_id': previous_request_id
    }


async def test_cleanup_keeps_other_prepares_working_after_a_resume_reference(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Delete an expired previous request without blocking a later prepare."""
    async with client_for_console() as client:
        first = await prepare(client, clock, device_id='D-old')
        assert first.status_code == 201
        old_id = first.json()['registration_request_id']
        clock[0] = _START + timedelta(days=1)
        resumed = await client.post(
            '/v1/registrations/prepare',
            json=_resume_payload(observed_at=clock[0], previous_request_id=old_id),
        )
        assert resumed.status_code == 201
        clock[0] = _START + timedelta(days=1, seconds=301)
        other = await prepare(client, clock, device_id='D-other')
        assert other.status_code == 201, other.text
    async with isolated_db() as db:
        assert await db.get(DaemonPairing, UUID(old_id)) is None


async def test_resume_prepare_accepts_an_already_purgeable_previous_request(
    administrator: UUID,
    clock: list[datetime],
) -> None:
    """Resolve resume references even when cleanup deletes the old request first."""
    async with client_for_console() as client:
        first = await prepare(client, clock, device_id='D-old')
        assert first.status_code == 201
        old_id = first.json()['registration_request_id']
        clock[0] = _START + timedelta(days=2)
        resumed = await client.post(
            '/v1/registrations/prepare',
            json=_resume_payload(observed_at=clock[0], previous_request_id=old_id),
        )
        assert resumed.status_code == 201, resumed.text


@pytest.mark.parametrize('device_epoch', [2**31, 2**53 - 1])
async def test_resume_prepare_with_unstorable_device_epoch_shows_not_registered(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    device_epoch: int,
) -> None:
    """Treat an epoch outside the registration column range as no registration."""
    async with client_for_console() as client:
        prepared = await client.post(
            '/v1/registrations/prepare',
            json=prepare_payload(observed_at=clock[0], intent='resume')
            | {
                'known_registration': {
                    'controller_id': 'qarness-web-ci',
                    'account_ref': str(administrator),
                    'device_epoch': device_epoch,
                }
            },
        )
        assert prepared.status_code == 201, prepared.text
        request_id = prepared.json()['registration_request_id']
        assert (await authorize(client, request_id)).status_code == 303
        headers = await issue_session_headers(isolated_db, administrator)
        view = await client.get(f'{API}/daemon/pairings/{request_id}', headers=read_cookie(headers))
        assert view.status_code == 200
        assert view.json() == {
            'phase': 'resume_unavailable',
            'reason': 'not_registered',
            'name': '모의 · Desk 2',
            'expiresAt': '2026-12-23T01:05:00Z',
        }


async def test_cleanup_skips_expired_rows_locked_by_another_transaction(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Do not wait for another transaction's row lock while cleaning expired pairings."""
    expired_id = uuid4()
    async with client_for_console() as review_client, client_for_console() as daemon_client:
        headers = await issue_session_headers(isolated_db, administrator)
        first = await prepare(review_client, clock, device_id='D-approve')
        first_id = first.json()['registration_request_id']
        assert (await authorize(review_client, first_id)).status_code == 303
        second = await prepare(review_client, clock, device_id='D-cancel')
        second_id = second.json()['registration_request_id']
        assert (await authorize(review_client, second_id)).status_code == 303

        async with isolated_db.begin() as db:
            db.add(
                DaemonPairing(
                    id=expired_id,
                    intent='register',
                    login_method='browser',
                    device_id='D-expired',
                    device_name='기존 요청',
                    os='linux',
                    arch='x64',
                    checked_at=_START - timedelta(days=2),
                    expires_at=_START - timedelta(days=1, seconds=400),
                    state='prepared',
                    poll_interval=5,
                )
            )
        async with isolated_db.begin() as lock_db:
            await lock_db.scalar(select(DaemonPairing).where(DaemonPairing.id == expired_id).with_for_update())
            prepared = await asyncio.wait_for(
                daemon_client.post(
                    '/v1/registrations/prepare',
                    json=prepare_payload(
                        observed_at=clock[0],
                        intent='resume',
                        device_id='D-resume',
                    )
                    | {
                        'known_registration': {
                            'controller_id': 'qarness-web-ci',
                            'account_ref': str(administrator),
                            'device_epoch': 1,
                        }
                    },
                ),
                timeout=2,
            )
            assert prepared.status_code == 201, prepared.text
            approved = await asyncio.wait_for(
                review_client.post(
                    f'{API}/daemon/pairings/{first_id}/approve',
                    headers=headers,
                    json={'expectedGeneration': 0},
                ),
                timeout=2,
            )
            assert approved.status_code == 200, approved.text
            cancelled = await asyncio.wait_for(
                review_client.post(
                    f'{API}/daemon/pairings/{second_id}/cancel',
                    headers=headers,
                ),
                timeout=2,
            )
            assert cancelled.status_code == 200, cancelled.text


async def test_completed_device_code_poll_does_not_overwrite_the_finished_request(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
) -> None:
    """Return invalid_grant for a finished device pairing without changing it to failed."""
    raw_code = 'completed-device-code'
    pairing_id = uuid4()
    async with isolated_db.begin() as db:
        db.add(
            DaemonPairing(
                id=pairing_id,
                intent='register',
                login_method='device_code',
                device_id='D-completed',
                device_name='끝난 요청',
                os='linux',
                arch='x64',
                checked_at=_START - timedelta(seconds=600),
                expires_at=_START - timedelta(seconds=1),
                state='completed',
                device_code_hash=sha256(raw_code.encode()).digest(),
                poll_interval=5,
            )
        )
    async with client_for_console() as client:
        response = await client.post('/v1/auth/token', data=device_token_form(raw_code))
    assert response.status_code == 400
    assert response.json() == {'error': 'invalid_grant'}
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, pairing_id)
        assert pairing.state == 'completed'
        assert pairing.fail_reason is None
