"""Signing in again with a PC that is already connected: the proof of the PC and the approval nobody is asked for."""

import asyncio

from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import select, update

from backend.app.system.model import Audit
from backend.app.user.model import DaemonOwner, DaemonPairing, DaemonRegistration
from backend.app.user.service import add_human
from backend.app.user.service import daemon as user_daemon
from backend.common.log import log
from backend.database.base import Base
from tests.support.console_accounts import (
    API,
    assert_contract_error,
    client_for_console,
    issue_session_headers,
)
from tests.support.daemon_pairing import (
    START,
    approve,
    authorize,
    device_form,
    prepare_payload,
    read_cookie,
    token_form,
)
from tests.support.daemon_person import VIEW

if TYPE_CHECKING:
    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_TABLES = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/environment.yaml').read_text(encoding='utf-8')
)
_CURRENT = 'relogin-current-credential'
_EARLIER = 'relogin-earlier-credential'
_OTHER = 'relogin-other-credential'
_EPOCH = 8


def _registration(owner_id: UUID, credential: str, **values: object) -> DaemonRegistration:
    fields: dict[str, object] = {
        'owner_id': owner_id,
        'epoch': _EPOCH,
        'device_id': 'D2',
        'device_name': '모의 · Desk 2',
        'os': 'macos',
        'arch': 'arm64',
        'approved_at': START - timedelta(days=1),
        'credential_hash': sha256(credential.encode()).digest(),
        'credential_expires_at': START + timedelta(days=29),
        'first_hello_at': START - timedelta(days=1),
    }
    return DaemonRegistration(**(fields | values))


async def _connected_pc(
    sessions: async_sessionmaker[AsyncSession], owner_id: UUID, credential: str = _CURRENT, **values: object
) -> None:
    async with sessions.begin() as db:
        (await db.get_one(DaemonOwner, owner_id)).last_epoch = _EPOCH
        db.add(_registration(owner_id, credential, **values))


async def _retire(db: AsyncSession, owner_id: UUID) -> None:
    await db.execute(
        update(DaemonRegistration)
        .where(DaemonRegistration.owner_id == owner_id)
        .values(retired_at=START, retire_reason='revoked')
    )


async def _prepare(
    client: httpx.AsyncClient,
    clock: list[datetime],
    owner_id: UUID,
    *,
    authorization: str | None,
    intent: str = 'resume',
    login_method: str = 'browser',
    device_epoch: int = _EPOCH,
) -> httpx.Response:
    """Send what a PC with a stored registration sends; a register or replace carries no registration."""
    payload = prepare_payload(observed_at=clock[0], intent=intent, login_method=login_method)
    if intent == 'resume':
        payload['known_registration'] = {
            'controller_id': 'qarness-web-ci',
            'account_ref': str(owner_id),
            'device_epoch': device_epoch,
        }
    headers = {} if authorization is None else {'Authorization': authorization}
    return await client.post('/v1/registrations/prepare', json=payload, headers=headers)


async def _open(
    client: httpx.AsyncClient, headers: dict[str, str], request_id: str, login_method: str = 'browser'
) -> None:
    """Take the step that lets the person read the request."""
    if login_method == 'browser':
        assert (await authorize(client, request_id)).status_code == 303
        return
    started = await client.post('/v1/auth/device', data=device_form(request_id))
    assert started.status_code == 200, started.text
    entered = await client.post(
        f'{API}/daemon/device-code', headers=headers, json={'userCode': started.json()['user_code']}
    )
    assert entered.status_code == 200, entered.text


async def _view(client: httpx.AsyncClient, headers: dict[str, str], request_id: str) -> dict[str, Any]:
    response = await client.get(f'{API}/daemon/pairings/{request_id}', headers=read_cookie(headers))
    assert response.status_code == 200, response.text
    return response.json()


async def _approve_without_asking(
    client: httpx.AsyncClient, headers: dict[str, str], request_id: str
) -> httpx.Response:
    return await client.post(
        f'{API}/daemon/pairings/{request_id}/approve',
        headers=headers,
        json={'expectedGeneration': _EPOCH, 'automatic': True},
    )


async def _pairing_values(sessions: async_sessionmaker[AsyncSession], request_id: str) -> tuple[object, ...]:
    async with sessions() as db:
        pairing = await db.get_one(DaemonPairing, UUID(request_id))
        return (pairing.state, pairing.owner_id, pairing.approved_at, pairing.code_hash, pairing.fail_reason)


async def _registration_values(sessions: async_sessionmaker[AsyncSession]) -> list[tuple[object, ...]]:
    async with sessions() as db:
        rows = await db.execute(select(DaemonRegistration.__table__).order_by(DaemonRegistration.epoch))
        return [tuple(row) for row in rows]


# The contract device_proof table, and headers that carry no credential at all.
_DEVICE_PROOF = [*_TABLES['device_proof'], ['not_a_bearer', False], ['two_words', False], ['too_long', False]]
_HEADERS = {
    'none': None,
    'current': f'Bearer {_CURRENT}',
    'current_expired': f'Bearer {_CURRENT}',
    'current_retired': f'Bearer {_CURRENT}',
    'reissued_before': f'Bearer {_EARLIER}',
    'other_registration': f'Bearer {_OTHER}',
    'not_a_bearer': f'Basic {_CURRENT}',
    'two_words': f'Bearer {_CURRENT} extra',
    'too_long': f'Bearer {"x" * 257}',
}


@pytest.mark.parametrize(('sent', 'proven'), _DEVICE_PROOF, ids=[sent for sent, _ in _DEVICE_PROOF])
async def test_prepare_proves_the_pc_without_telling_whether_it_did(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    sent: str,
    proven: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
) -> None:
    """Keep only whether the credential of the registration to resume came, and answer every prepare alike."""
    state: dict[str, Any] = {}
    if sent == 'current_expired':
        state = {'credential_expires_at': START - timedelta(seconds=1)}
    elif sent == 'current_retired':
        state = {'retired_at': START - timedelta(hours=1), 'retire_reason': 'revoked'}
    await _connected_pc(isolated_db, administrator, **state)
    async with isolated_db.begin() as db:
        other = await add_human(db, email='relogin-other@example.org', hashed_password='fixture', role='user')
    await _connected_pc(isolated_db, other, _OTHER)

    async with client_for_console() as client:
        answered = await _prepare(client, clock, administrator, authorization=_HEADERS[sent])
        plain = await _prepare(client, clock, administrator, authorization=None)

    assert (answered.status_code, plain.status_code) == (201, 201)
    first, second = answered.json(), plain.json()
    request_id = first.pop('registration_request_id')
    second.pop('registration_request_id')
    assert first == second
    assert answered.headers.get('cache-control') == plain.headers.get('cache-control')
    async with isolated_db() as db:
        assert (await db.get_one(DaemonPairing, UUID(request_id))).device_proven is proven


@pytest.mark.parametrize(('login_method', 'intent', 'proven', 'registration', 'expected'), _TABLES['auto_approve'])
async def test_only_a_proven_browser_resume_is_approved_without_asking(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    login_method: str,
    intent: str,
    proven: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    registration: str,
    expected: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
) -> None:
    """Tell the screen to skip the confirmation only where an approval nobody confirmed is also accepted."""
    await _connected_pc(isolated_db, administrator)
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        prepared = await _prepare(
            client,
            clock,
            administrator,
            authorization=f'Bearer {_CURRENT}' if proven else None,
            intent=intent,
            login_method=login_method,
            device_epoch=99 if registration == 'missing' else _EPOCH,
        )
        assert prepared.status_code == 201, prepared.text
        request_id = prepared.json()['registration_request_id']
        await _open(client, headers, request_id, login_method)
        # A registration that ends after prepare was still proven then, so it is judged again.
        if registration == 'retired':
            async with isolated_db.begin() as db:
                await _retire(db, administrator)

        view = await _view(client, headers, request_id)
        assert view.get('autoApprove', False) is expected
        before = await _pairing_values(isolated_db, request_id)
        response = await _approve_without_asking(client, headers, request_id)

        if expected:
            assert response.status_code == 200, response.text
            assert response.json()['callback']['fields']['code']
            return
        assert_contract_error(response, 409, 'REGISTRATION_CONFLICT')
        assert await _pairing_values(isolated_db, request_id) == before
        assert await _view(client, headers, request_id) == view
        # Where the screen asks, the person's own approval still goes through.
        if view['phase'] == 'awaiting_approval':
            confirmed = await approve(client, headers, request_id, _EPOCH)
            assert confirmed.status_code == 200, confirmed.text


@pytest.mark.parametrize('disconnect', ['before_the_approval', 'while_the_approval_waits'])
async def test_a_disconnect_after_the_screen_was_read_refuses_the_automatic_approval(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    monkeypatch: pytest.MonkeyPatch,
    disconnect: str,
) -> None:
    """Judge the registration again under the owner lock and leave it and the request as they are."""
    await _connected_pc(isolated_db, administrator)
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        prepared = await _prepare(client, clock, administrator, authorization=f'Bearer {_CURRENT}')
        request_id = prepared.json()['registration_request_id']
        await _open(client, headers, request_id)
        assert (await _view(client, headers, request_id))['autoApprove'] is True

        if disconnect == 'before_the_approval':
            revoked = await client.post(
                f'{API}/me/daemon/revoke',
                headers=headers,
                json={'deviceId': 'D2', 'expectedGeneration': _EPOCH},
            )
            assert revoked.status_code == 204, revoked.text
            registrations = await _registration_values(isolated_db)
            response = await _approve_without_asking(client, headers, request_id)
        else:
            entered = asyncio.Event()
            original_read_owner = user_daemon.daemon_crud.read_owner

            async def observed_read_owner(
                db: AsyncSession, owner_id: UUID, *, lock: bool = False
            ) -> DaemonOwner | None:
                if lock:
                    entered.set()
                return await original_read_owner(db, owner_id, lock=lock)

            monkeypatch.setattr(user_daemon.daemon_crud, 'read_owner', observed_read_owner)
            async with isolated_db.begin() as lock_db:
                await lock_db.scalar(select(DaemonOwner).where(DaemonOwner.owner_id == administrator).with_for_update())
                waiting = asyncio.create_task(_approve_without_asking(client, headers, request_id))
                await asyncio.wait_for(entered.wait(), timeout=5)
                await _retire(lock_db, administrator)
            response = await asyncio.wait_for(waiting, timeout=5)
            registrations = await _registration_values(isolated_db)

    assert_contract_error(response, 409, 'REGISTRATION_CONFLICT')
    assert await _registration_values(isolated_db) == registrations
    assert await _pairing_values(isolated_db, request_id) == ('prepared', None, None, None, None)


async def test_the_credential_shown_at_prepare_is_neither_kept_nor_echoed(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Sign in again and find the credential in no row, audit record, log line, address or answer."""
    await _connected_pc(isolated_db, administrator)
    headers = await issue_session_headers(isolated_db, administrator)
    lines: list[str] = []
    sink = log.add(lines.append, level=0)
    caplog.set_level(0)
    responses: list[httpx.Response] = []
    try:
        async with client_for_console() as client:
            prepared = await _prepare(client, clock, administrator, authorization=f'Bearer {_CURRENT}')
            refused = await _prepare(client, clock, administrator, authorization=f'Bearer {_EARLIER}')
            request_id = prepared.json()['registration_request_id']
            authorized = await authorize(client, request_id)
            view = await client.get(f'{API}/daemon/pairings/{request_id}', headers=read_cookie(headers))
            approved = await _approve_without_asking(client, headers, request_id)
            code = approved.json()['callback']['fields']['code']
            exchanged = await client.post('/v1/auth/token', data=token_form(code))
            responses = [prepared, refused, authorized, view, approved, exchanged]
    finally:
        log.remove(sink)

    assert [response.status_code for response in responses] == [201, 201, 303, 200, 200, 200]
    assert exchanged.json()['device_epoch'] == _EPOCH
    async with isolated_db() as db:
        rows = {table.name: repr((await db.execute(select(table))).all()) for table in Base.metadata.sorted_tables}
        assert await db.scalar(select(Audit.event)) == 'daemon_approved'
    echoed = ''.join([f'{response.request.url} {response.headers} {response.text}' for response in responses])
    logged = ''.join(lines) + caplog.text
    assert logged, 'the flow is expected to log its requests'
    for credential in (_CURRENT, _EARLIER):
        assert credential not in echoed
        assert credential not in logged
        assert all(credential not in text for text in rows.values())
        digest = sha256(credential.encode()).digest()
        assert repr(digest) not in rows['daemon_pairing']


@pytest.mark.parametrize(
    ('seconds_since_sign_in', 'greeted', 'connection', 'reason'),
    [
        (59, False, 'unconfirmed', None),
        (60, False, 'reconnect_required', 'no_first_hello'),
        (30 * 86_400, True, 'reconnect_required', 'credential_expired'),
        (30 * 86_400, False, 'reconnect_required', 'credential_expired'),
        (90, True, 'unconfirmed', None),
    ],
)
async def test_the_environment_says_why_the_pc_must_be_looked_at_again(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    seconds_since_sign_in: int,
    greeted: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    connection: str,
    reason: str | None,
) -> None:
    """Send the reason only with reconnect_required, the expired credential first."""
    await _connected_pc(
        isolated_db,
        administrator,
        approved_at=START,
        credential_expires_at=START + timedelta(days=30),
        first_hello_at=START if greeted else None,
    )
    headers = await issue_session_headers(isolated_db, administrator)
    clock[0] = START + timedelta(seconds=seconds_since_sign_in)

    async with client_for_console() as client:
        response = await client.get(f'{API}/me/daemon', headers=read_cookie(headers))

    assert response.status_code == 200, response.text
    VIEW.validate(response.json())
    assert (response.json()['connection'], response.json()['reconnectReason']) == (connection, reason)


@pytest.mark.parametrize('automatic', ['true', None, 1])
async def test_the_approval_flag_must_be_a_boolean(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], automatic: object
) -> None:
    """Refuse a flag that could read as a confirmation the person never gave."""
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.post(
            f'{API}/daemon/pairings/{uuid4()}/approve',
            headers=headers,
            json={'expectedGeneration': 0, 'automatic': automatic},
        )

    assert_contract_error(response, 422, 'INVALID_PAYLOAD')
