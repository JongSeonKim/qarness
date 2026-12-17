import asyncio

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Literal

from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError
from fastapi import Depends, Request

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


@dataclass(slots=True)
class SystemChecks:
    storage: CheckResult[None] | None = None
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
    check_database: Callable[[], Awaitable[database_service.DatabaseVersion]],
    now: Callable[[], datetime],
    interval: float = _INTERVAL,
    timeout: float = _TIMEOUT,
) -> None:
    def store_storage(result: CheckResult[None]) -> None:
        results.storage = result

    def store_database(result: CheckResult[database_service.DatabaseVersion]) -> None:
        results.database = result

    async with asyncio.TaskGroup() as workers:
        workers.create_task(
            _repeat(
                'evidenceStorage',
                check_storage,
                store_storage,
                now=now,
                interval=interval,
                timeout=timeout,
                threaded=True,
            )
        )
        workers.create_task(
            _repeat(
                'database', check_database, store_database, now=now, interval=interval, timeout=timeout, threaded=False
            )
        )


async def _repeat[T](
    name: str,
    check: Callable[[], Awaitable[T]],
    publish: Callable[[CheckResult[T]], None],
    *,
    now: Callable[[], datetime],
    interval: float,
    timeout: float,
    threaded: bool,
) -> None:
    loop = asyncio.get_running_loop()
    while True:
        next_start = loop.time() + interval
        await _run_once(name, check, publish, now=now, timeout=timeout, threaded=threaded)
        await asyncio.sleep(max(0, next_start - loop.time()))


async def _run_once[T](
    name: str,
    check: Callable[[], Awaitable[T]],
    publish: Callable[[CheckResult[T]], None],
    *,
    now: Callable[[], datetime],
    timeout: float,
    threaded: bool,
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
