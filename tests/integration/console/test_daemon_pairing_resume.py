"""Contract tables for saving the registration to resume and opening a pairing request."""

from datetime import datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from backend.app.user.model import DaemonOwner, DaemonPairing, DaemonRegistration
from backend.app.user.service import add_human
from tests.support.console_accounts import (
    API,
    assert_contract_error,
    client_for_console,
    issue_session_headers,
)
from tests.support.daemon_pairing import (
    CHALLENGE,
    REDIRECT_URI,
    START,
    STATE,
    authorize,
    prepare,
    prepare_payload,
    read_cookie,
)

if TYPE_CHECKING:
    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


async def _member(sessions: async_sessionmaker[AsyncSession]) -> UUID:
    async with sessions.begin() as db:
        return await add_human(db, email='resume-other@example.org', hashed_password='fixture', role='user')


def _registration(owner_id: UUID, epoch: int, device_id: str) -> DaemonRegistration:
    return DaemonRegistration(
        owner_id=owner_id,
        epoch=epoch,
        device_id=device_id,
        device_name='기존 PC',
        os='linux',
        arch='x64',
        approved_at=START,
        credential_hash=sha256(f'credential-{uuid4()}'.encode()).digest(),
        credential_expires_at=START + timedelta(days=30),
    )


def _pairing(**values: object) -> DaemonPairing:
    fields: dict[str, object] = {
        'id': uuid4(),
        'intent': 'register',
        'login_method': 'browser',
        'device_id': 'D2',
        'device_name': '모의 · Desk 2',
        'os': 'macos',
        'arch': 'arm64',
        'checked_at': START,
        'expires_at': START + timedelta(seconds=300),
        'state': 'prepared',
        'poll_interval': 5,
    }
    return DaemonPairing(**(fields | values))


# The contract resume_target table: the prepare value, the facts that hold, whether the target is saved.
_RESUME_TARGET = [
    ('known_registration', {'same_controller', 'registration_exists', 'same_device_id'}, True),
    ('known_registration', {'registration_exists', 'same_device_id'}, False),
    ('known_registration', {'same_controller', 'same_device_id'}, False),
    ('known_registration', {'same_controller', 'registration_exists'}, False),
    ('previous_request_id', {'request_completed', 'registration_exists', 'same_device_id'}, True),
    ('previous_request_id', set(), False),
    ('previous_request_id', {'same_device_id'}, False),
    ('previous_request_id', {'registration_exists', 'same_device_id'}, False),
]


@pytest.mark.parametrize(
    ('reference', 'facts', 'saved'),
    _RESUME_TARGET,
    ids=[f'{reference}-{"+".join(sorted(facts)) or "none"}' for reference, facts, _ in _RESUME_TARGET],
)
async def test_resume_target_is_saved_only_when_the_registration_is_found(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    reference: str,
    facts: set[str],
    saved: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
) -> None:
    """Save owner and generation together, or neither so that no account sees WRONG_OWNER."""
    other_id = await _member(isolated_db)
    previous_id = uuid4()
    completed = 'request_completed' in facts
    async with isolated_db.begin() as db:
        if 'registration_exists' in facts:
            # Without a completed request only the earlier generation of this PC exists.
            epoch = 7 if reference == 'previous_request_id' and not completed else 8
            db.add(_registration(administrator, epoch, 'D2' if 'same_device_id' in facts else 'D-other'))
        if reference == 'previous_request_id' and facts:
            db.add(
                _pairing(
                    id=previous_id,
                    owner_id=administrator,
                    state='completed' if completed else 'approved',
                    approved_epoch=7,
                    approved_at=START,
                    exchanged_at=START if completed else None,
                    epoch=8 if completed else None,
                )
            )

    payload = prepare_payload(observed_at=clock[0], intent='resume')
    if reference == 'known_registration':
        payload['known_registration'] = {
            'controller_id': 'qarness-web-ci' if 'same_controller' in facts else 'other-controller',
            'account_ref': str(administrator),
            'device_epoch': 8,
        }
    else:
        payload['previous_request_id'] = str(previous_id)

    async with client_for_console() as client:
        prepared = await client.post('/v1/registrations/prepare', json=payload)
        assert prepared.status_code == 201, prepared.text
        request_id = prepared.json()['registration_request_id']
        assert (await authorize(client, request_id)).status_code == 303
        headers = await issue_session_headers(isolated_db, other_id)
        view = await client.get(f'{API}/daemon/pairings/{request_id}', headers=read_cookie(headers))

    if saved:
        assert_contract_error(view, 403, 'WRONG_OWNER')
    else:
        assert view.status_code == 200, view.text
        assert view.json()['phase'] == 'resume_unavailable'
        assert view.json()['reason'] == 'not_registered'
    async with isolated_db() as db:
        pairing = await db.get_one(DaemonPairing, UUID(request_id))
        assert (pairing.resume_owner_id, pairing.resume_epoch) == ((administrator, 8) if saved else (None, None))


# The contract pairing_access table: login method, passed step, bound account, owner of the
# registration to resume, and the answer to account A reading, approving or cancelling.
_PAIRING_ACCESS = [
    ('browser', None, None, None, 'NOT_FOUND'),
    ('browser', None, None, 'A', 'NOT_FOUND'),
    ('browser', None, None, 'B', 'NOT_FOUND'),
    ('browser', 'authorize', None, None, 'open'),
    ('browser', 'authorize', None, 'A', 'open'),
    ('browser', 'authorize', None, 'B', 'WRONG_OWNER'),
    ('browser', 'authorize', 'A', 'A', 'open'),
    ('browser', 'authorize', 'A', None, 'open'),
    ('browser', 'authorize', 'B', None, 'NOT_FOUND'),
    ('browser', 'authorize', 'B', 'B', 'NOT_FOUND'),
    ('device_code', None, None, None, 'NOT_FOUND'),
    ('device_code', None, None, 'B', 'NOT_FOUND'),
    ('device_code', 'user_code_entered', 'B', None, 'NOT_FOUND'),
    ('device_code', 'user_code_entered', 'B', 'B', 'NOT_FOUND'),
    ('device_code', 'user_code_entered', 'A', None, 'open'),
    ('device_code', 'user_code_entered', 'A', 'A', 'open'),
]


@pytest.mark.parametrize(('login_method', 'step', 'bound', 'target_owner', 'answer'), _PAIRING_ACCESS)
async def test_opening_a_request_follows_the_contract_check_order(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    login_method: str,
    step: str | None,
    bound: str | None,
    target_owner: str | None,
    answer: str,
) -> None:
    """Answer NOT_FOUND before WRONG_OWNER and leave a refused request unchanged."""
    accounts = {'A': administrator, 'B': await _member(isolated_db)}
    owner_id = accounts[bound] if bound else None
    # A browser request records its account only when that account approves or cancels it.
    state = 'prepared' if bound is None else ('canceled' if login_method == 'browser' else 'bound')
    values: dict[str, object] = {'login_method': login_method, 'owner_id': owner_id, 'state': state}
    if target_owner is not None:
        values |= {'intent': 'resume', 'resume_owner_id': accounts[target_owner], 'resume_epoch': 1}
    if step == 'authorize':
        values |= {'redirect_uri': REDIRECT_URI, 'state_value': STATE, 'code_challenge': CHALLENGE}
    # Each action gets its own request because approving and cancelling consume it.
    pairing_ids = [uuid4(), uuid4(), uuid4()]
    async with isolated_db.begin() as db:
        for account_id in accounts.values():
            (await db.get_one(DaemonOwner, account_id)).last_epoch = 1
            db.add(_registration(account_id, 1, 'D2'))
        db.add_all([_pairing(id=pairing_id, **values) for pairing_id in pairing_ids])

    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        read_id, approve_id, cancel_id = pairing_ids
        responses: list[httpx.Response] = [
            await client.get(f'{API}/daemon/pairings/{read_id}', headers=read_cookie(headers)),
            await client.post(
                f'{API}/daemon/pairings/{approve_id}/approve', headers=headers, json={'expectedGeneration': 1}
            ),
            await client.post(f'{API}/daemon/pairings/{cancel_id}/cancel', headers=headers),
        ]

    if answer == 'open':
        read, *writes = responses
        assert read.status_code == 200, read.text
        for response in writes:
            if state == 'canceled':
                assert_contract_error(response, 409, 'PAIRING_USED')
            else:
                assert response.status_code == 200, response.text
        return
    for response in responses:
        assert_contract_error(response, 404 if answer == 'NOT_FOUND' else 403, answer)
    async with isolated_db() as db:
        for pairing_id in pairing_ids:
            pairing = await db.get_one(DaemonPairing, pairing_id)
            assert (pairing.state, pairing.owner_id) == (state, owner_id)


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
        clock[0] = START + timedelta(days=1)
        resumed = await client.post(
            '/v1/registrations/prepare',
            json=_resume_payload(observed_at=clock[0], previous_request_id=old_id),
        )
        assert resumed.status_code == 201
        clock[0] = START + timedelta(days=1, seconds=301)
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
        clock[0] = START + timedelta(days=2)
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
