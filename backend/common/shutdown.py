"""Learn that the server was told to stop while it still serves its open responses."""

import asyncio
import signal
import threading

from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from types import FrameType


@contextmanager
def on_exit_signal(callback: Callable[[], None]) -> Generator[None]:
    """Call ``callback`` on the running loop when SIGINT or SIGTERM arrives, then let the server handle it.

    A signal the server left at its default keeps it, and nothing is installed outside the main thread.
    """
    previous = {}
    if threading.current_thread() is threading.main_thread():
        loop = asyncio.get_running_loop()
        for name in (signal.SIGINT, signal.SIGTERM):
            handler = signal.getsignal(name)
            if not callable(handler):
                continue

            def relay(number: int, frame: FrameType | None, *, handle: Callable = handler) -> None:
                loop.call_soon_threadsafe(callback)
                handle(number, frame)

            previous[name] = handler
            signal.signal(name, relay)
    try:
        yield
    finally:
        for name, handler in previous.items():
            signal.signal(name, handler)
