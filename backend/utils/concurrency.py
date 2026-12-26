# A cancelled caller still needs the outcome of a commit or upload to decide what to undo.

import asyncio

from contextlib import suppress
from typing import TYPE_CHECKING, Any

import anyio

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


async def run_to_completion[T](step: Awaitable[T], *, on_cancelled: Callable[[T], None] | None = None) -> T:
    # Run the step separately because Task.cancel() can interrupt an AnyIO shield. Shield the wait too
    # because AnyIO repeats cancellation at every await.
    task = asyncio.ensure_future(step)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await _wait_out(task)
        if not task.cancelled() and task.exception() is None and on_cancelled is not None:
            on_cancelled(task.result())
        raise


async def _wait_out(task: asyncio.Future[Any]) -> None:
    with anyio.CancelScope(shield=True):
        while not task.done():
            with suppress(asyncio.CancelledError):
                await asyncio.wait({task})
