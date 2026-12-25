import asyncio

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Annotated, Literal

from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError
from fastapi import Depends, Request

from backend.app.execution.service import artifacts
from backend.app.system.service import database as database_service
from backend.common.log import log
from backend.core.storage import EvidenceBucketOwnerMismatchError
from backend.database.db import begin_read_snapshot
from backend.database.errors import classify_probe_failure
from backend.utils.concurrency import run_to_completion

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.database import AsyncSession

type CheckError = Literal['timeout', 'unreachable', 'access_denied', 'check_failed']

_INTERVAL = 30
_TIMEOUT = 3


@dataclass(frozen=True, slots=True)
class CheckResult[T]:
    checked_at: datetime
    value: T | None
    error: CheckError | None


def _error_code(exc: Exception) -> CheckError:
    if isinstance(exc, (TimeoutError, ConnectTimeoutError, ReadTimeoutError)):
        return 'timeout'
    if isinstance(exc, EvidenceBucketOwnerMismatchError):
        return 'access_denied'
    if isinstance(exc, ClientError):
        response = exc.response
        if response.get('ResponseMetadata', {}).get('HTTPStatusCode') in (401, 403):
            return 'access_denied'
    database_error = classify_probe_failure(exc)
    if database_error is not None:
        return database_error
    if isinstance(exc, (OSError, EndpointConnectionError)):
        return 'unreachable'
    return 'check_failed'


async def check_database(sessions: async_sessionmaker[AsyncSession]) -> database_service.DatabaseVersion:
    async with sessions.begin() as db:
        await begin_read_snapshot(db)
        return await database_service.read_database_version(db)


async def check_evidence_usage(sessions: async_sessionmaker[AsyncSession]) -> artifacts.EvidenceUsage:
    async with sessions.begin() as db:
        await begin_read_snapshot(db)
        return await artifacts.read_evidence_usage(db)


@dataclass(slots=True)
class SystemChecks:
    storage: CheckResult[artifacts.EvidenceUsage] | None = None
    database: CheckResult[database_service.DatabaseVersion] | None = None


@dataclass(frozen=True, slots=True)
class SystemContext:
    checks: SystemChecks
    channel: Literal['test', 'production']


def _system_context(request: Request) -> SystemContext:
    return request.app.state.system_context


CurrentSystemContext = Annotated[SystemContext, Depends(_system_context)]


async def run_checks(
    results: SystemChecks,
    *,
    check_storage: Callable[[], Awaitable[None]],
    check_usage: Callable[[], Awaitable[artifacts.EvidenceUsage]],
    check_database: Callable[[], Awaitable[database_service.DatabaseVersion]],
    now: Callable[[], datetime],
    interval: float = _INTERVAL,
    timeout: float = _TIMEOUT,
) -> None:
    storage_cycle = partial(_run_storage_cycle, results, check_storage, check_usage, now=now, timeout=timeout)
    database_cycle = partial(
        _run_once,
        'database',
        check_database,
        partial(setattr, results, 'database'),
        now=now,
        timeout=timeout,
    )
    async with asyncio.TaskGroup() as workers:
        workers.create_task(_repeat(storage_cycle, interval))
        workers.create_task(_repeat(database_cycle, interval))


async def _run_storage_cycle(
    results: SystemChecks,
    check_storage: Callable[[], Awaitable[None]],
    check_usage: Callable[[], Awaitable[artifacts.EvidenceUsage]],
    *,
    now: Callable[[], datetime],
    timeout: float,
) -> None:
    access: CheckResult[None] | None = None
    usage: CheckResult[artifacts.EvidenceUsage] | None = None

    def publish() -> None:
        if access is not None and usage is not None:
            results.storage = CheckResult(now(), usage.value if access.error is None else None, access.error)

    def record_access(result: CheckResult[None]) -> None:
        nonlocal access
        access = result
        publish()

    def record_usage(result: CheckResult[artifacts.EvidenceUsage]) -> None:
        nonlocal usage
        usage = result
        publish()

    async with asyncio.TaskGroup() as probes:
        probes.create_task(
            _run_once('evidenceStorage', check_storage, record_access, now=now, timeout=timeout, threaded=True)
        )
        probes.create_task(_run_once('evidenceUsage', check_usage, record_usage, now=now, timeout=timeout))


async def _repeat(check: Callable[[], Awaitable[None]], interval: float) -> None:
    loop = asyncio.get_running_loop()
    while True:
        next_start = loop.time() + interval
        await check()
        await asyncio.sleep(max(0, next_start - loop.time()))


async def _run_once[T](
    name: str,
    check: Callable[[], Awaitable[T]],
    publish: Callable[[CheckResult[T]], None],
    *,
    now: Callable[[], datetime],
    timeout: float,
    threaded: bool = False,
) -> None:
    task = asyncio.ensure_future(check())
    try:
        try:
            async with asyncio.timeout(timeout):
                value = await asyncio.shield(task)
        except Exception as exc:
            error = _error_code(exc)
            checked_at = now()
            publish(CheckResult(checked_at, None, error))
            log.warning('System check {} at {}: {}', name, checked_at, error)
        else:
            publish(CheckResult(now(), value, None))
    finally:
        # Let the synchronous SDK call finish before the next check or client shutdown.
        if not threaded and not task.done():
            task.cancel()
        await run_to_completion(asyncio.gather(task, return_exceptions=True))
