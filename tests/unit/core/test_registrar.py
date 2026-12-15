from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock

import pytest

from backend.core import registrar
from backend.database import db

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    from fastapi import FastAPI

pytestmark = pytest.mark.unit


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Build the production app without resetting the test runner's log handlers."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    return registrar.register_app()


async def test_lifespan_disposes_the_database_pool(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dispose of the pool when the assembled application's lifespan exits."""
    dispose = AsyncMock()
    monkeypatch.setattr(db, 'async_engine', SimpleNamespace(dispose=dispose))
    lifespan = cast('AbstractAsyncContextManager[dict[str, Any] | None]', app.router.lifespan_context(app))
    async with lifespan:
        dispose.assert_not_awaited()

    dispose.assert_awaited_once_with()
