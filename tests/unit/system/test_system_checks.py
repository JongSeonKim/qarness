import asyncio

from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import yaml

from backend.app.console.service import system
from backend.app.execution.service.artifacts import EvidenceUsage
from backend.app.system.service import database as database_service
from backend.core import system_checks

pytestmark = pytest.mark.unit

_VECTORS = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'operations.yaml').read_text(encoding='utf-8')
)['web_system_checks']
_AS_OF = datetime(2026, 12, 17, tzinfo=UTC)
_VERSION = database_service.DatabaseVersion('18.1', '0001')
_USAGE = EvidenceUsage(12, _AS_OF - timedelta(seconds=90))


@pytest.mark.parametrize(('age', 'error', 'status', 'reported_error'), _VECTORS)
def test_check_status_vectors(
    age: int | None,
    error: system_checks.CheckError | None,
    status: str,
    reported_error: str | None,
) -> None:
    """Present both diagnostics at the contract's exact freshness boundary."""

    checks = system_checks.SystemChecks()
    checked_at = None if age is None else _AS_OF - timedelta(seconds=age)
    if checked_at is not None:
        checks.storage = system_checks.CheckResult(checked_at, _USAGE, error)
        checks.database = system_checks.CheckResult(checked_at, _VERSION if error is None else None, error)

    result = system.read_system_info(checks, as_of=_AS_OF, channel='test')
    assert result.as_of == _AS_OF
    for diagnostic in (result.evidence_storage, result.database):
        assert (diagnostic.status, diagnostic.checked_at, diagnostic.error_code) == (status, checked_at, reported_error)
    assert result.database.engine_version == (_VERSION.engine_version if status == 'connected' else None)
    assert result.database.schema_revision == (_VERSION.schema_revision if status == 'connected' else None)
    assert result.evidence_storage.used_bytes == (_USAGE.used_bytes if status == 'connected' else None)
    assert result.evidence_storage.last_write_at == (_USAGE.last_registered_at if status == 'connected' else None)


def test_usage_above_safe_integer_range_is_unavailable() -> None:
    """Hide both usage fields when the byte count exceeds the wire format's safe range."""
    usage = EvidenceUsage(2**53, _AS_OF)
    checks = system_checks.SystemChecks(storage=system_checks.CheckResult(_AS_OF, usage, None))

    result = system.read_system_info(checks, as_of=_AS_OF, channel='test')

    assert result.evidence_storage.status == 'connected'
    assert result.evidence_storage.used_bytes is None
    assert result.evidence_storage.last_write_at is None


async def test_timed_out_storage_does_not_overlap_or_delay_database() -> None:
    """Publish the storage timeout while its SDK call is in progress and keep checking PostgreSQL."""
    resume_storage = asyncio.Event()
    checked_during_timeout, checked_after_recovery = asyncio.Event(), asyncio.Event()
    storage_calls = 0

    async def storage() -> None:
        nonlocal storage_calls
        storage_calls += 1
        await resume_storage.wait()

    checks = system_checks.SystemChecks()

    def database() -> database_service.DatabaseVersion:
        if checks.storage is not None:
            event = checked_during_timeout if checks.storage.error == 'timeout' else checked_after_recovery
            event.set()
        return _VERSION

    task = asyncio.create_task(
        system_checks.run_checks(
            checks,
            check_storage=storage,
            check_usage=AsyncMock(return_value=_USAGE),
            check_database=AsyncMock(side_effect=database),
            now=lambda: _AS_OF,
            interval=0.01,
            timeout=0.04,
        )
    )
    try:
        async with asyncio.timeout(3):
            await checked_during_timeout.wait()
            assert checks.storage is not None and checks.storage.error == 'timeout'
            assert checks.database is not None and checks.database.value == _VERSION
            assert storage_calls == 1

            resume_storage.set()
            await checked_after_recovery.wait()
            assert storage_calls >= 2
    finally:
        resume_storage.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def test_default_check_schedule_and_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Time out usage independently and publish it only with storage access from the same cycle."""
    loop = asyncio.get_running_loop()
    clock = loop.time()
    monkeypatch.setattr(loop, 'time', lambda: clock)
    can_finish = asyncio.Event()
    storage_starts: list[float] = []
    usage_starts: list[float] = []

    async def storage() -> None:
        storage_starts.append(clock)
        await asyncio.sleep(0)

    async def usage() -> EvidenceUsage:
        usage_starts.append(clock)
        await can_finish.wait()
        return _USAGE

    async def process_ready_callbacks() -> None:
        for _ in range(15):
            await asyncio.sleep(0)

    checks = system_checks.SystemChecks()
    started = clock
    task = asyncio.create_task(
        system_checks.run_checks(
            checks,
            check_storage=storage,
            check_usage=usage,
            check_database=AsyncMock(return_value=_VERSION),
            now=lambda: _AS_OF,
        )
    )
    try:
        await process_ready_callbacks()
        assert storage_starts == usage_starts == [started]
        assert checks.storage is None
        assert checks.database is not None and checks.database.value == _VERSION

        clock = started + 2.99
        await process_ready_callbacks()
        assert checks.storage is None
        clock = started + 3
        await process_ready_callbacks()
        assert checks.storage is not None and checks.storage.error is None and checks.storage.value is None

        can_finish.set()
        clock = started + 29.99
        await process_ready_callbacks()
        assert storage_starts == usage_starts == [started]
        clock = started + 30
        await process_ready_callbacks()
        assert storage_starts == usage_starts == [started, started + 30]
        assert checks.storage is not None and checks.storage.value == _USAGE
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
