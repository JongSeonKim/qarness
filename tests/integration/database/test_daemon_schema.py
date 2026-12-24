from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from backend.app.user.model import DaemonOwner, DaemonPairing, DaemonRegistration, DaemonSession
from backend.app.user.service import add_human

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


async def _owner(db: AsyncSession) -> tuple[object, object]:
    owner_id = await add_human(db, email=f'{uuid4()}@example.org', hashed_password='fixture', role='user')
    owner = await db.get_one(DaemonOwner, owner_id)
    return owner_id, owner


async def test_account_creation_inserts_the_daemon_owner_row(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Create the daemon owner in the same transaction as a human account."""
    async with isolated_db.begin() as db:
        owner_id = await add_human(db, email='owner-row@example.org', hashed_password='fixture', role='admin')
    async with isolated_db() as db:
        row = await db.get_one(DaemonOwner, owner_id)
        assert (row.last_epoch, row.view_version, row.setup_completed_at) == (0, 1, None)


async def test_daemon_owner_epoch_cannot_be_negative(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Reject a negative owner generation counter."""
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            (await db.get_one(DaemonOwner, owner_id)).last_epoch = -1


async def test_pairing_state_and_failure_reason_constraints(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Accept a failed pairing with a reason and reject a mismatched failure record."""
    now = datetime.now(UTC)
    pairing = DaemonPairing(
        id=uuid4(),
        intent='register',
        login_method='browser',
        device_id='D-1',
        device_name='모의 · Test',
        os='macos',
        arch='arm64',
        checked_at=now,
        expires_at=now,
        state='failed',
        fail_reason='expired',
    )
    async with isolated_db.begin() as db:
        db.add(pairing)

    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(
                DaemonPairing(
                    id=uuid4(),
                    intent='register',
                    login_method='browser',
                    device_id='D-2',
                    device_name='모의 · Test',
                    os='macos',
                    arch='arm64',
                    checked_at=now,
                    expires_at=now,
                    state='prepared',
                    fail_reason='changed',
                )
            )


async def test_pairing_resume_reference_requires_a_positive_epoch(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Accept a resume owner and generation and reject a non-positive resume epoch."""
    now = datetime.now(UTC)
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
    base = {
        'intent': 'resume',
        'login_method': 'browser',
        'device_id': 'D-resume',
        'device_name': '모의 · Resume',
        'os': 'macos',
        'arch': 'arm64',
        'checked_at': now,
        'expires_at': now,
        'resume_owner_id': owner_id,
    }
    async with isolated_db.begin() as db:
        db.add(DaemonPairing(id=uuid4(), state='prepared', resume_epoch=1, **base))
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(DaemonPairing(id=uuid4(), state='prepared', resume_epoch=0, **base))


async def test_pairing_resume_reference_is_a_pair_on_resume_requests_only(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Reject a lone resume owner or epoch and a resume reference on another intent."""
    now = datetime.now(UTC)
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
    base = {
        'login_method': 'browser',
        'device_id': 'D-pair',
        'device_name': '모의 · Pair',
        'os': 'macos',
        'arch': 'arm64',
        'checked_at': now,
        'expires_at': now,
        'state': 'prepared',
    }
    async with isolated_db.begin() as db:
        db.add(DaemonPairing(id=uuid4(), intent='resume', **base))
    for values in (
        {'intent': 'resume', 'resume_owner_id': owner_id},
        {'intent': 'resume', 'resume_epoch': 1},
        {'intent': 'register', 'resume_owner_id': owner_id, 'resume_epoch': 1},
    ):
        with pytest.raises(IntegrityError):
            async with isolated_db.begin() as db:
                db.add(DaemonPairing(id=uuid4(), **base, **values))


async def test_pairing_code_hashes_are_unique_when_present(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Reject duplicate code, device-code and user-code hashes across pairings."""
    now = datetime.now(UTC)
    base = {
        'intent': 'register',
        'login_method': 'device_code',
        'device_id': 'D-hash',
        'device_name': '모의 · Hash',
        'os': 'macos',
        'arch': 'arm64',
        'checked_at': now,
        'expires_at': now,
        'state': 'prepared',
    }
    for field in ('code_hash', 'device_code_hash', 'user_code_hash'):
        digest = sha256(field.encode()).digest()
        async with isolated_db.begin() as db:
            db.add(DaemonPairing(id=uuid4(), **base, **{field: digest}))
        with pytest.raises(IntegrityError):
            async with isolated_db.begin() as db:
                db.add(DaemonPairing(id=uuid4(), **base, **{field: digest}))


async def test_active_registration_is_unique_per_owner(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Allow one active registration while retaining retired generation history."""
    now = datetime.now(UTC)
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)

    base = {
        'owner_id': owner_id,
        'device_id': 'D-1',
        'device_name': '모의 · Test',
        'os': 'macos',
        'arch': 'arm64',
        'approved_at': now,
        'credential_expires_at': now,
    }
    async with isolated_db.begin() as db:
        db.add(
            DaemonRegistration(
                epoch=1,
                credential_hash=sha256(b'credential-1').digest(),
                **base,
            )
        )

    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(
                DaemonRegistration(
                    epoch=2,
                    credential_hash=sha256(b'credential-2').digest(),
                    **base,
                )
            )

    async with isolated_db.begin() as db:
        db.add(
            DaemonRegistration(
                epoch=2,
                credential_hash=sha256(b'credential-2').digest(),
                retired_at=now,
                retire_reason='replaced',
                **base,
            )
        )
    async with isolated_db() as db:
        active = await db.scalar(
            select(func.count()).select_from(DaemonRegistration).where(DaemonRegistration.owner_id == owner_id)
        )
        assert active == 2


async def test_daemon_session_requires_its_registration(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Enforce the registration foreign key and unique session identifier."""
    now = datetime.now(UTC)
    async with isolated_db() as db:
        assert await db.scalar(select(func.count()).select_from(DaemonSession)) == 0

    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(
                DaemonSession(
                    owner_id=uuid4(),
                    epoch=1,
                    session_id='session-1',
                    daemon_version='0.1.0+mock',
                    capabilities=[],
                    compatible=True,
                    started_at=now,
                )
            )
