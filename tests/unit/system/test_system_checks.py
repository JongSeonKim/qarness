import asyncio

from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml

from backend.app.console.service import operations
from backend.core import system_checks

_VECTORS = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'e05_operations.yaml').read_text(encoding='utf-8')
)['web_system_checks']
_AS_OF = datetime(2026, 12, 17, tzinfo=UTC)
_VERSION = system_checks.DatabaseVersion('18.1', '0001')


@pytest.mark.parametrize(('age', 'error', 'status', 'reported_error'), _VECTORS)
def test_check_status_vectors(
    monkeypatch: pytest.MonkeyPatch,
    age: int | None,
    error: system_checks.CheckError | None,
    status: str,
    reported_error: str | None,
) -> None:
    """Present both diagnostics at the contract's exact freshness boundary."""

    monkeypatch.setattr(operations, 'datetime', SimpleNamespace(now=lambda tz: _AS_OF.astimezone(tz)))
    checks = system_checks.SystemChecks()
    checked_at = None if age is None else _AS_OF - timedelta(seconds=age)
    if checked_at is not None:
        checks.storage = system_checks.CheckResult(checked_at, None, error)
        checks.database = system_checks.CheckResult(checked_at, _VERSION if error is None else None, error)

    result = operations.read_system_info(checks)
    assert result.as_of == _AS_OF
    for diagnostic in (result.evidence_storage, result.database):
        assert (diagnostic.status, diagnostic.checked_at, diagnostic.error_code) == (status, checked_at, reported_error)
    assert result.database.engine_version == (_VERSION.engine_version if status == 'connected' else None)
    assert result.database.schema_revision == (_VERSION.schema_revision if status == 'connected' else None)


async def test_timed_out_storage_does_not_overlap_or_delay_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Publish the storage timeout while its SDK call is in progress and keep checking PostgreSQL."""
    resume_storage, storage_timeout, stored_database_again, storage_recovered = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )
    storage_calls = 0
    database_calls = 0

    async def storage() -> None:
        nonlocal storage_calls
        storage_calls += 1
        await resume_storage.wait()

    class ObservedChecks(system_checks.SystemChecks):
        def _store_storage(self, result: system_checks.CheckResult[None]) -> None:
            super()._store_storage(result)
            (storage_timeout if result.error == 'timeout' else storage_recovered).set()

        def _store_database(self, result: system_checks.CheckResult[system_checks.DatabaseVersion]) -> None:
            nonlocal database_calls
            super()._store_database(result)
            database_calls += 1
            if storage_timeout.is_set():
                stored_database_again.set()

    monkeypatch.setattr(system_checks, 'check_storage', storage)
    monkeypatch.setattr(system_checks, 'check_database', AsyncMock(return_value=_VERSION))
    checks = ObservedChecks(interval=0.01, timeout=0.04)
    task = asyncio.create_task(checks.run())
    try:
        async with asyncio.timeout(3):
            await stored_database_again.wait()
            assert checks.storage is not None and checks.storage.error == 'timeout'
            assert checks.database is not None and checks.database.value == _VERSION
            assert storage_calls == 1
            assert database_calls >= 2

            resume_storage.set()
            await storage_recovered.wait()
            assert storage_calls >= 2
    finally:
        resume_storage.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
