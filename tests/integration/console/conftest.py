import secrets

from typing import TYPE_CHECKING

import pytest

from pydantic import SecretStr

from backend.app.user.service import add_human, prepare_account
from backend.core import registrar
from tests.support.console_accounts import ADMIN_EMAIL, ORIGIN, PASSWORD

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@pytest.fixture
async def administrator(isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch) -> UUID:
    """Install one active administrator and use a dedicated signing key for this test."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'PUBLIC_ORIGIN', ORIGIN)
    monkeypatch.setattr(registrar.settings, 'JWT_SIGNING_KEY', SecretStr(secrets.token_urlsafe(48)))
    monkeypatch.setattr(registrar.settings, 'JWT_PREVIOUS_SIGNING_KEY', None)
    email, hashed = prepare_account(ADMIN_EMAIL, PASSWORD)
    async with isolated_db.begin() as db:
        return await add_human(db, email=email, hashed_password=hashed, role='admin')
