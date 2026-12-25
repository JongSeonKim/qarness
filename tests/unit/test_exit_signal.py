import asyncio
import signal

import pytest

from backend.common.shutdown import on_exit_signal

pytestmark = pytest.mark.unit


async def test_an_exit_signal_reaches_the_callback_and_still_the_server() -> None:
    """The streams close on the signal that the server handles, and the server's handler comes back afterwards."""
    handled: list[int] = []
    closed = asyncio.Event()

    def server_handler(number: int, _frame: object) -> None:
        handled.append(number)

    before = signal.signal(signal.SIGTERM, server_handler)
    try:
        with on_exit_signal(closed.set):
            signal.raise_signal(signal.SIGTERM)
            await asyncio.wait_for(closed.wait(), 1)
        assert handled == [signal.SIGTERM]
        assert signal.getsignal(signal.SIGTERM) is server_handler
    finally:
        signal.signal(signal.SIGTERM, before)
