"""Let a step that has started reach its end even when the caller is cancelled.

Some steps decide what cleanup is correct: a database commit that may already have committed, or a worker
thread that keeps uploading an object after its caller stopped waiting. Abandoning them on cancellation would make
the cleanup guess. Here the caller still receives the cancellation, but only once the step has ended.

Cancellation arrives two ways and both are covered. An asyncio ``Task.cancel`` interrupts any await, even
inside an AnyIO shielded scope, so the step runs in a task of its own that the cancellation does not reach. An
AnyIO cancel scope cancels again at every await until the task leaves the scope, so the wait for the step is
shielded.
"""

import asyncio

from contextlib import suppress
from typing import TYPE_CHECKING, Any

import anyio

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


async def run_to_completion[T](step: Awaitable[T], *, on_cancelled: Callable[[T], None] | None = None) -> T:
    """Await ``step`` in its own task and return its result or raise its error.

    If the caller is cancelled first, ``step`` goes on to its end; a further cancellation does not stop the
    wait. ``on_cancelled`` then receives the result of a step that succeeded, so the caller can undo what it no
    longer takes, and the cancellation propagates. The error of a step that failed is retrieved and dropped in
    favour of the cancellation.
    """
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
