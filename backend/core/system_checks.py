import asyncio

from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError
from sqlalchemy.exc import DBAPIError

from backend.app.system.service import DatabaseVersion, read_database_version
from backend.common.log import log
from backend.core.conf import settings
from backend.core.installation import evidence_client
from backend.database.db import async_db_session, begin_read_snapshot

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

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
    if isinstance(exc, ClientError):
        response = exc.response
        if response.get('ResponseMetadata', {}).get('HTTPStatusCode') in (401, 403):
            return 'access_denied'
    if isinstance(exc, DBAPIError):
        sqlstate = getattr(exc.orig, 'sqlstate', '') or ''
        if sqlstate.startswith('28') or sqlstate == '42501':
            return 'access_denied'
        if sqlstate.startswith('08'):
            return 'unreachable'
    if isinstance(exc, (OSError, EndpointConnectionError)):
        return 'unreachable'
    return 'check_failed'


async def check_storage() -> None:
    storage = evidence_client()
    await asyncio.to_thread(storage.head_bucket, Bucket=settings.S3_BUCKET)


async def check_database() -> DatabaseVersion:
    async with async_db_session.begin() as db:
        await begin_read_snapshot(db)
        return await read_database_version(db)


class SystemChecks:
    def __init__(self, *, interval: float = _INTERVAL, timeout: float = _TIMEOUT) -> None:
        self.storage: CheckResult[None] | None = None
        self.database: CheckResult[DatabaseVersion] | None = None
        self._interval = interval
        self._timeout = timeout

    async def run(self) -> None:
        async with asyncio.TaskGroup() as workers:
            workers.create_task(self._repeat('evidenceStorage', check_storage, self._store_storage, threaded=True))
            workers.create_task(self._repeat('database', check_database, self._store_database))

    def _store_storage(self, result: CheckResult[None]) -> None:
        self.storage = result

    def _store_database(self, result: CheckResult[DatabaseVersion]) -> None:
        self.database = result

    async def _repeat[T](
        self,
        name: str,
        check: Callable[[], Awaitable[T]],
        publish: Callable[[CheckResult[T]], None],
        *,
        threaded: bool = False,
    ) -> None:
        loop = asyncio.get_running_loop()
        while True:
            next_start = loop.time() + self._interval
            await self._run_once(name, check, publish, threaded=threaded)
            await asyncio.sleep(max(0, next_start - loop.time()))

    async def _run_once[T](
        self,
        name: str,
        check: Callable[[], Awaitable[T]],
        publish: Callable[[CheckResult[T]], None],
        *,
        threaded: bool,
    ) -> None:
        task = asyncio.ensure_future(check())
        try:
            try:
                async with asyncio.timeout(self._timeout):
                    value = await asyncio.shield(task)
            except Exception as exc:
                error = _error_code(exc)
                checked_at = datetime.now(UTC)
                publish(CheckResult(checked_at, None, error))
                log.warning('System check {} at {}: {}', name, checked_at, error)
                # Wait for the synchronous SDK call to finish before starting another storage check.
                if not threaded and not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            else:
                publish(CheckResult(datetime.now(UTC), value, None))
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
