import secrets

from typing import TYPE_CHECKING

import pytest

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pydantic import SecretStr

from backend.app.user.service import add_human, bootstrap, passwords
from backend.app.user.service import daemon as user_daemon
from backend.core import entry_gate, registrar
from tests.support import console_accounts
from tests.support.console_accounts import ADMIN_EMAIL, ORIGIN, PASSWORD
from tests.support.daemon_pairing import START

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.fixtures.web import WorkerConsoleApp


@pytest.fixture(scope='session')
def integration_hashes() -> tuple[PasswordHash, str, str]:
    """Use real Argon2 with a small cost and salt the reusable test hashes once per worker."""
    hasher = PasswordHash((Argon2Hasher(time_cost=1, memory_cost=8, parallelism=1),))
    return hasher, hasher.hash(PASSWORD), hasher.hash(secrets.token_urlsafe(32))


@pytest.fixture(autouse=True)
def configure_integration_worker(
    integration_hashes: tuple[PasswordHash, str, str],
    worker_console_app: WorkerConsoleApp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inject test-only dependencies without changing CLI subprocesses or production settings."""
    hasher, _, dummy_hash = integration_hashes
    monkeypatch.setattr(bootstrap, 'password_hash', hasher)
    monkeypatch.setattr(passwords, 'password_hash', hasher)
    monkeypatch.setattr(passwords, '_DUMMY_HASH', dummy_hash)
    monkeypatch.setattr(entry_gate, '_warned_resources', set())
    monkeypatch.setattr(console_accounts, 'console_app', worker_console_app.borrow)


@pytest.fixture
async def administrator(
    isolated_db: async_sessionmaker[AsyncSession],
    integration_hashes: tuple[PasswordHash, str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> UUID:
    """Install one active administrator and use a dedicated signing key for this test."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'PUBLIC_ORIGIN', ORIGIN)
    monkeypatch.setattr(registrar.settings, 'JWT_SIGNING_KEY', SecretStr(secrets.token_urlsafe(48)))
    monkeypatch.setattr(registrar.settings, 'JWT_PREVIOUS_SIGNING_KEY', None)
    _, hashed, _ = integration_hashes
    async with isolated_db.begin() as db:
        return await add_human(db, email=ADMIN_EMAIL, hashed_password=hashed, role='admin')


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Freeze the daemon service clock; a test moves it by assigning ``clock[0]``."""
    now = [START]
    monkeypatch.setattr(user_daemon, 'now_utc', lambda: now[0])
    return now
