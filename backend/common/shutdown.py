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
    # Relay the signal to the server as well so it can finish shutdown after streams close.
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
