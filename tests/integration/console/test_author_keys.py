import asyncio
import math

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from backend.app.console.schema.author_keys import Issued, KeyStatus
from backend.app.console.service import author_keys as console_keys
from backend.app.system.model import Audit
from backend.app.user.domain.generated_secrets import GENERATION_ALPHABET
from backend.app.user.model import Account, AccountRole, AuthorKey
from backend.app.user.service import add_human, sessions
from tests.support.console_accounts import (
    API,
    actor_headers,
    assert_contract_error,
    client_for_console,
    issue_session_headers,
)

if TYPE_CHECKING:
    from httpx import Response
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration
_ROUTE = f'{API}/me/author-key'
_FIXTURES = Path(__file__).parents[2] / 'fixtures' / 'contracts'
_KEY_VECTORS = yaml.safe_load((_FIXTURES / 'author_keys.yaml').read_text(encoding='utf-8'))
_RESTRICTED_POST = next(
    row
    for row in yaml.safe_load((_FIXTURES / 'account_review.yaml').read_text(encoding='utf-8'))['restricted_session']
    if row[0] == f'POST {_ROUTE}'
)


async def _send_author_key_request(
    isolated_db: async_sessionmaker[AsyncSession],
    owner: UUID,
    administrator: UUID,
    method: str,
    request_state: str,
    key_match: str,
    current_id: UUID | None,
) -> Response:
    headers = actor_headers(owner) if request_state == 'no_session' else await issue_session_headers(isolated_db, owner)
    if request_state == 'inactive_human':
        async with isolated_db.begin() as db:
            (await db.get_one(Account, owner)).status = 'disabled'
    elif request_state == 'tab_mismatch':
        headers['X-QA-User'] = str(administrator)
    elif request_state == 'wrong_origin':
        headers['Origin'] = 'https://other.example.org'

    body = None
    if method in ('PUT', 'DELETE'):
        body = {'keyId': str(current_id if key_match == 'current' else uuid4())}
        if key_match == 'invalid_body':
            body = {'keyId': 'invalid'}

    async with client_for_console() as client:
        return await client.request(method, _ROUTE, headers=headers, json=body)


def _assert_author_key_response(
    response: Response, status: int, code: str | None, outcome: str, current: KeyStatus | None
) -> Issued | None:
    assert response.status_code == status
    assert response.headers['cache-control'] == 'no-store'
    if code is not None:
        assert_contract_error(response, status, code)
    elif outcome == 'empty':
        assert response.json() is None
    elif outcome == 'status':
        assert current is not None
        assert response.json() == current.model_dump(by_alias=True, mode='json')
    elif outcome == 'issued':
        return Issued.model_validate(response.json())
    elif outcome == 'revoked':
        assert not response.content
    return None


@pytest.mark.parametrize(
    ('method', 'request_state', 'personal_state', 'key_match', 'status', 'code', 'outcome'),
    _KEY_VECTORS['author_key_requests'],
)
async def test_author_key_request_contract(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    method: str,
    request_state: str,
    personal_state: str,
    key_match: str,
    status: int,
    code: str | None,
    outcome: str,
) -> None:
    """Exercise each contract row through HTTP and check the persisted result."""
    now = datetime.now(UTC)
    personal_id = uuid4()
    current_id = uuid4() if key_match in ('current', 'other') else None
    prior_digest = sha256(b'fixture existing author key').digest()

    async with isolated_db.begin() as db:
        owner = await add_human(
            db,
            email='contract-writer@example.org',
            hashed_password='fixture',
            role='user',
            temporary_until=now + timedelta(hours=1) if request_state == 'restricted' else None,
        )
        if personal_state != 'absent':
            db.add(Account(id=personal_id, kind='author', owner_id=owner))
            await db.flush()
        if current_id is not None:
            db.add(AuthorKey(id=current_id, account_id=personal_id, digest=prior_digest, issued_at=now))

    response = await _send_author_key_request(
        isolated_db, owner, administrator, method, request_state, key_match, current_id
    )
    current = KeyStatus(key_id=current_id, issued_at=now) if current_id is not None else None
    issued = _assert_author_key_response(response, status, code, outcome, current)

    async with isolated_db() as db:
        account = await db.scalar(select(Account).where(Account.owner_id == owner, Account.kind == 'author'))
        keys = {key.id: key for key in await db.scalars(select(AuthorKey))}
        expected_ids = set()
        if issued is not None:
            expected_ids.add(issued.key_id)
            assert issued.key_id != current_id
            assert account and account.status is None
            key = keys[issued.key_id]
            assert (key.account_id, key.digest, key.revoked_at) == (
                account.id,
                sha256(issued.secret.encode('ascii')).digest(),
                None,
            )
        elif personal_state == 'absent':
            assert account is None
        else:
            assert account and (account.id, account.status) == (personal_id, None)

        if current_id is not None:
            expected_ids.add(current_id)
            prior = keys[current_id]
            assert (prior.account_id, prior.digest, prior.issued_at) == (personal_id, prior_digest, now)
            assert (prior.revoked_at is not None) == (outcome in ('issued', 'revoked'))
        assert set(keys) == expected_ids
        if code is not None:
            event = await db.scalar(select(Audit.id).where(Audit.request_id == UUID(response.headers['x-request-id'])))
            assert event is None


@pytest.mark.parametrize(('kind', 'schema', 'field', 'random_length', 'entropy'), _KEY_VECTORS['web_generated_secrets'])
@pytest.mark.parametrize('role', ['user', 'admin'])
async def test_author_key_lifecycle(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    kind: str,
    schema: str,
    field: str,
    random_length: int,
    entropy: int,
    role: str,
) -> None:
    """Keep the digest, audit and personal account consistent through issue, rotate and revoke."""
    assert (kind, schema, field) == ('author_key', 'Issued', 'secret')
    assert len(set(GENERATION_ALPHABET)) == len(GENERATION_ALPHABET) == 59
    assert random_length * math.log2(len(GENERATION_ALPHABET)) >= entropy
    async with isolated_db.begin() as db:
        owner = (
            administrator
            if role == 'admin'
            else await add_human(db, email='writer@example.org', hashed_password='fixture', role=role)
        )
        daemon_id = uuid4()
        db.add(Account(id=daemon_id, kind='daemon', owner_id=owner, status='active', session_epoch=7))
    headers = await issue_session_headers(isolated_db, owner)

    async with client_for_console() as client:
        initial = await client.get(_ROUTE, headers=headers)
        assert initial.status_code == 200 and initial.json() is None
        created = await client.post(_ROUTE, headers=headers)
        assert created.status_code == 201
        first = Issued.model_validate(created.json())
        assert_contract_error(await client.post(_ROUTE, headers=headers), 409, 'STALE_REVISION')
        status = await client.get(_ROUTE, headers=headers)
        assert status.status_code == 200
        assert status.json() == KeyStatus(key_id=first.key_id, issued_at=first.issued_at).model_dump(
            by_alias=True, mode='json'
        )
        stale = await client.put(_ROUTE, headers=headers, json={'keyId': str(uuid4())})
        assert_contract_error(stale, 409, 'STALE_REVISION')
        rotated = await client.put(_ROUTE, headers=headers, json={'keyId': str(first.key_id)})
        assert rotated.status_code == 200
        second = Issued.model_validate(rotated.json())
        assert first.key_id != second.key_id and first.secret != second.secret
        stale = await client.request('DELETE', _ROUTE, headers=headers, json={'keyId': str(first.key_id)})
        assert_contract_error(stale, 409, 'STALE_REVISION')
        revoked = await client.request('DELETE', _ROUTE, headers=headers, json={'keyId': str(second.key_id)})
        assert revoked.status_code == 204 and not revoked.content
        cleared = await client.get(_ROUTE, headers=headers)
        assert cleared.status_code == 200 and cleared.json() is None
        for response in (initial, created, status, rotated, revoked, cleared):
            assert response.headers['cache-control'] == 'no-store'

    for issue in (first, second):
        prefix, random_part = issue.secret.split('_', 1)
        assert prefix == 'qwa' and len(random_part) == random_length
        assert set(random_part) <= set(GENERATION_ALPHABET)
        assert set(random_part).isdisjoint(_KEY_VECTORS['web_secret_rejections'])

    async with isolated_db() as db:
        personal = (await db.scalars(select(Account).where(Account.owner_id == owner, Account.kind == 'author'))).one()
        assert (await db.get_one(AccountRole, (personal.id, 'agent'))).role == 'agent'
        rows = {key.id: key for key in await db.scalars(select(AuthorKey))}
        assert set(rows) == {first.key_id, second.key_id}
        for issue in (first, second):
            row = rows[issue.key_id]
            assert (row.account_id, row.digest) == (personal.id, sha256(issue.secret.encode('ascii')).digest())
            assert row.revoked_at is not None
        daemon = await db.get_one(Account, daemon_id)
        assert (daemon.status, daemon.session_epoch) == ('active', 7)
        assert await sessions.authenticate(db, headers['Cookie'].partition('=')[2])
        for response, event, key_id in [
            (created, 'author_key_issued', first.key_id),
            (rotated, 'author_key_rotated', second.key_id),
            (revoked, 'author_key_revoked', second.key_id),
        ]:
            entry = (
                await db.scalars(select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id'])))
            ).one()
            assert (entry.event, entry.source, entry.actor_id, entry.subject_type, entry.subject_id, entry.outcome) == (
                event,
                'web',
                owner,
                'author_key',
                key_id,
                'success',
            )
            assert entry.details == {'actorRole': role}


@pytest.mark.parametrize(
    ('method_path', 'current', 'status', 'code'),
    [
        _RESTRICTED_POST,
        [f'GET {_ROUTE}', True, 403, 'PASSWORD_CHANGE_REQUIRED'],
        [f'PUT {_ROUTE}', True, 403, 'PASSWORD_CHANGE_REQUIRED'],
        [f'DELETE {_ROUTE}', True, 403, 'PASSWORD_CHANGE_REQUIRED'],
    ],
)
async def test_restricted_sessions_cannot_manage_author_keys(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    method_path: str,
    *,
    current: bool,
    status: int,
    code: str,
) -> None:
    """Apply the restricted-session contract to the actual key routes."""
    async with isolated_db.begin() as db:
        owner = await add_human(
            db,
            email='temporary-writer@example.org',
            hashed_password='fixture',
            role='user',
            temporary_until=datetime.now(UTC) + timedelta(hours=1),
        )
    headers = await issue_session_headers(isolated_db, owner if current else administrator)
    method, path = method_path.split()
    payload = {'keyId': str(uuid4())} if method in ('PUT', 'DELETE') else None
    async with client_for_console() as client:
        response = await client.request(method, path, headers=headers, json=payload)
    assert_contract_error(response, status, code)


@pytest.mark.parametrize('method', ['POST', 'PUT', 'DELETE'])
@pytest.mark.parametrize(
    ('boundary', 'code'),
    [('foreign-tab', 'FORBIDDEN'), ('missing-tab', 'FORBIDDEN'), ('foreign-origin', 'ORIGIN_MISMATCH')],
)
async def test_admin_cannot_write_keys_for_another_tab(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    method: str,
    boundary: str,
    code: str,
) -> None:
    """Check the Origin and the tab account before applying any key mutation."""
    headers = await issue_session_headers(isolated_db, administrator)
    if boundary == 'foreign-tab':
        headers['X-QA-User'] = str(uuid4())
    elif boundary == 'missing-tab':
        headers.pop('X-QA-User')
    else:
        headers['Origin'] = 'https://other.example.org'
    body = {'keyId': str(uuid4())} if method != 'POST' else None
    async with client_for_console() as client:
        response = await client.request(method, _ROUTE, headers=headers, json=body)
    assert_contract_error(response, 403, code)


async def test_administrator_cannot_manage_another_owners_key(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Keep each key owner-scoped even when another caller is an administrator."""
    async with isolated_db.begin() as db:
        owner = await add_human(db, email='other-writer@example.org', hashed_password='fixture', role='user')
    owner_headers = await issue_session_headers(isolated_db, owner)
    admin_headers = await issue_session_headers(isolated_db, administrator)

    async with client_for_console() as client:
        issued = await client.post(_ROUTE, headers=owner_headers)
        assert issued.status_code == 201
        owner_key_id = issued.json()['keyId']
        forbidden = await client.post(_ROUTE, headers=admin_headers, json={'userId': str(owner)})
        assert_contract_error(forbidden, 403, 'FORBIDDEN')
        issued = await client.post(_ROUTE, headers=admin_headers)
        assert issued.status_code == 201
        admin_key_id = issued.json()['keyId']
        for method in ('PUT', 'DELETE'):
            response = await client.request(method, _ROUTE, headers=admin_headers, json={'keyId': owner_key_id})
            assert_contract_error(response, 409, 'STALE_REVISION')
        for headers, expected in ((owner_headers, owner_key_id), (admin_headers, admin_key_id)):
            status = await client.get(_ROUTE, headers=headers)
            assert status.status_code == 200 and status.json()['keyId'] == expected


async def test_author_key_access_tracks_owner_status(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """An issued key authenticates only while its human owner is active."""
    async with isolated_db.begin() as db:
        owner = await add_human(db, email='author-owner@example.org', hashed_password='fixture', role='user')
    headers = await issue_session_headers(isolated_db, owner)
    async with client_for_console() as client:
        issued = await client.post(_ROUTE, headers=headers)
        assert issued.status_code == 201
        bearer = {'Authorization': f'Bearer {Issued.model_validate(issued.json()).secret}'}
        route = '/api/v1/author/tools/guide_get'
        assert (await client.post(route, headers=bearer, json={})).status_code == 200
        async with isolated_db.begin() as db:
            (await db.get_one(Account, owner)).status = 'disabled'
        assert_contract_error(await client.post(route, headers=bearer, json={}), 401, 'INVALID_CREDENTIALS')
        assert_contract_error(await client.get(_ROUTE, headers=headers), 401, 'SESSION_EXPIRED')
        async with isolated_db.begin() as db:
            (await db.get_one(Account, owner)).status = 'active'
        assert (await client.post(route, headers=bearer, json={})).status_code == 200


@pytest.mark.parametrize('status', ['active', 'disabled'])
async def test_author_account_rejects_a_status(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], status: str
) -> None:
    """Reject either non-null status for a personal author identity at the database boundary."""
    with pytest.raises(DBAPIError) as rejected:
        async with isolated_db.begin() as db:
            db.add(Account(id=uuid4(), kind='author', owner_id=administrator, status=status))
    assert getattr(rejected.value.orig, 'sqlstate', None) == '23514'
    assert 'ck_account_status' in str(rejected.value.orig)


@pytest.mark.parametrize('change', ['revoke-session', 'disable-account'])
async def test_key_write_rechecks_session_after_dependency(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """Apply a session or account change between the dependency and the write transaction."""
    issue = console_keys.issue

    async def change_then_issue(
        identity: sessions.SessionIdentity, factory: async_sessionmaker[AsyncSession], request_id: UUID
    ) -> Issued:
        async with isolated_db.begin() as db:
            if change == 'revoke-session':
                await sessions.revoke_session(db, identity.session_id, now=datetime.now(UTC))
            else:
                (await db.get_one(Account, administrator)).status = 'disabled'
        return await issue(identity, factory, request_id)

    monkeypatch.setattr(console_keys, 'issue', change_then_issue)
    async with client_for_console() as client:
        response = await client.post(_ROUTE, headers=await issue_session_headers(isolated_db, administrator))
    assert_contract_error(response, 401, 'SESSION_EXPIRED')
    async with isolated_db() as db:
        assert not (await db.scalars(select(AuthorKey))).all()


async def _wait_for_lock_waiter(db: AsyncSession, blocker: int) -> int:
    async with asyncio.timeout(5):
        while True:
            waiter = await db.scalar(
                text('SELECT pid FROM pg_locks WHERE NOT granted AND :blocker = ANY(pg_blocking_pids(pid))'),
                {'blocker': blocker},
            )
            if waiter is not None:
                return waiter
            await asyncio.sleep(0.01)  # Give PostgreSQL time to establish the lock wait.


async def test_concurrent_rotations_have_one_winner(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Prove human-then-personal row locking and allow only the first rotation to commit."""
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as first, client_for_console() as second:
        issued = await first.post(_ROUTE, headers=headers)
        assert issued.status_code == 201
        key = {'keyId': issued.json()['keyId']}
        async with asyncio.TaskGroup() as rotations:
            async with isolated_db.begin() as blocker:
                personal_id = await blocker.scalar(
                    select(Account.id)
                    .where(Account.owner_id == administrator, Account.kind == 'author')
                    .with_for_update()
                )
                assert personal_id is not None
                blocker_pid = await blocker.scalar(text('SELECT pg_backend_pid()'))
                assert blocker_pid is not None

                winner = rotations.create_task(first.put(_ROUTE, headers=headers, json=key))
                async with isolated_db() as observer:
                    first_pid = await _wait_for_lock_waiter(observer, blocker_pid)
                    # The first rotation is waiting for the personal row and must already hold the human row.
                    human_lock = select(Account.id).where(Account.id == administrator).with_for_update(nowait=True)
                    with pytest.raises(DBAPIError) as busy:
                        async with isolated_db.begin() as probe:
                            await probe.execute(human_lock)
                    assert getattr(busy.value.orig, 'sqlstate', None) == '55P03'
                    # Waiting for the personal lock must precede any change to the current key.
                    key_id = UUID(key['keyId'])
                    async with isolated_db.begin() as probe:
                        available = select(AuthorKey.id).where(AuthorKey.id == key_id).with_for_update(nowait=True)
                        assert await probe.scalar(available) == key_id

                    loser = rotations.create_task(second.put(_ROUTE, headers=headers, json=key))
                    await _wait_for_lock_waiter(observer, first_pid)

        assert winner.result().status_code == 200
        assert_contract_error(loser.result(), 409, 'STALE_REVISION')
        assert (await first.get(_ROUTE, headers=headers)).json()['keyId'] == winner.result().json()['keyId']


@pytest.mark.parametrize(('method', 'expected'), [('POST', 201), ('DELETE', 204)])
async def test_issue_and_revoke_lock_human_before_personal_account(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], method: str, expected: int
) -> None:
    """Hold the personal row and prove the writer already holds the human row when it waits."""
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        first = await client.post(_ROUTE, headers=headers)
        assert first.status_code == 201
        key = {'keyId': first.json()['keyId']}
        if method == 'POST':
            assert (await client.request('DELETE', _ROUTE, headers=headers, json=key)).status_code == 204
        async with asyncio.TaskGroup() as group:
            async with isolated_db.begin() as blocker:
                personal_lock = (
                    select(Account.id)
                    .where(Account.owner_id == administrator, Account.kind == 'author')
                    .with_for_update()
                )
                assert await blocker.scalar(personal_lock) is not None
                blocker_pid = await blocker.scalar(text('SELECT pg_backend_pid()'))
                assert blocker_pid is not None
                writer = group.create_task(
                    client.request(method, _ROUTE, headers=headers, json=key if method == 'DELETE' else None)
                )
                async with isolated_db() as observer:
                    await _wait_for_lock_waiter(observer, blocker_pid)
                human_lock = select(Account.id).where(Account.id == administrator).with_for_update(nowait=True)
                with pytest.raises(DBAPIError) as busy:
                    async with isolated_db.begin() as probe:
                        await probe.scalar(human_lock)
                assert getattr(busy.value.orig, 'sqlstate', None) == '55P03'
        assert writer.result().status_code == expected


@pytest.mark.fresh_db
async def test_rotation_rolls_back_if_audit_cannot_commit(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Keep the old key active when the required rotation audit cannot be stored."""
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        created = await client.post(_ROUTE, headers=headers)
        assert created.status_code == 201
        key = {'keyId': created.json()['keyId']}
        async with isolated_db.begin() as db:
            await db.execute(text("ALTER TABLE audit ADD CHECK (event <> 'author_key_rotated')"))
        response = await client.put(_ROUTE, headers=headers, json=key)
        assert_contract_error(response, 503, 'UNAVAILABLE')
        assert (await client.get(_ROUTE, headers=headers)).json()['keyId'] == key['keyId']
