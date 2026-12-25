import asyncio

from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import text

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def until_blocked_by(
    isolated_db: async_sessionmaker[AsyncSession], pid: int, waiter: asyncio.Future[Any]
) -> None:
    """Return once a backend waits for a lock that ``pid`` holds; fail if ``waiter`` finishes without that."""
    blocked = text('SELECT exists(SELECT FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid)))')
    async with asyncio.timeout(10), isolated_db() as watch:
        while not await watch.scalar(blocked, {'pid': pid}):
            assert not waiter.done(), 'finished without waiting for the lock'
            await asyncio.sleep(0.01)
            await watch.rollback()


async def ordered_behind_row_lock[T](
    isolated_db: async_sessionmaker[AsyncSession],
    table: str,
    row_id: UUID,
    first: Callable[[], Coroutine[Any, Any, T]],
    second: Callable[[], Coroutine[Any, Any, T]],
) -> tuple[T, T]:
    """Queue two writers on one row in a known order, then let them commit."""
    async with asyncio.timeout(20), asyncio.TaskGroup() as group:
        async with isolated_db.begin() as lock:
            await lock.execute(text(f'SELECT id FROM {table} WHERE id = :id FOR UPDATE'), {'id': row_id})
            tasks = []
            for waiting, send in enumerate((first, second), 1):
                tasks.append(group.create_task(send()))
                async with isolated_db() as watch:
                    while (
                        await watch.scalar(
                            text(
                                'SELECT count(*) FROM pg_stat_activity '
                                'WHERE datname = current_database() AND cardinality(pg_blocking_pids(pid)) > 0'
                            )
                        )
                        < waiting
                    ):
                        await asyncio.sleep(0.01)
                        await watch.rollback()
    return tasks[0].result(), tasks[1].result()


async def ordered_behind_project_lock(
    isolated_db: async_sessionmaker[AsyncSession],
    project_id: str,
    first: Callable[[], Coroutine[Any, Any, httpx.Response]],
    second: Callable[[], Coroutine[Any, Any, httpx.Response]],
) -> tuple[httpx.Response, httpx.Response]:
    """Queue two writers on the project row in a known order, then let them commit."""
    return await ordered_behind_row_lock(isolated_db, 'project', UUID(project_id), first, second)
