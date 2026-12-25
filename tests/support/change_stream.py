"""A manual clock and a reader for testing change streams without waiting."""

import asyncio

from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from jsonschema import Draft202012Validator, FormatChecker

from backend.app.console.schema.stream import Change, Reset

if TYPE_CHECKING:
    from backend.app.console.schema.stream import Message
    from backend.app.console.service.stream import Stream

_CONTRACT = yaml.safe_load(
    (Path(__file__).resolve().parents[1] / 'fixtures/contracts/change_stream.yaml').read_text(encoding='utf-8')
)
_TYPES = {'change': 'Change', 'heartbeat': 'Ping', 'reset': 'Reset'}
END = 'end'


class ManualClock:
    """Time that passes only when a test advances it."""

    def __init__(self) -> None:
        self._start = datetime.now(UTC)
        self._elapsed = 0.0
        self._waits: list[tuple[float, asyncio.Future[None], asyncio.Event]] = []
        self._slept = asyncio.Event()

    def now(self) -> datetime:
        return self._start + timedelta(seconds=self._elapsed)

    def monotonic(self) -> float:
        return self._elapsed

    async def wait(self, event: asyncio.Event, seconds: float) -> None:
        due = asyncio.get_running_loop().create_future()
        entry = (self._elapsed + seconds, due, event)
        self._waits.append(entry)
        self._slept.set()
        woken = asyncio.create_task(event.wait())
        try:
            await asyncio.wait({woken, due}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            woken.cancel()
            self._waits.remove(entry)

    def advance(self, seconds: float) -> None:
        self._elapsed += seconds
        for deadline, due, _ in self._waits:
            if deadline <= self._elapsed and not due.done():
                due.set_result(None)

    async def waiting(self, seconds: float) -> None:
        """Return once somebody sleeps until ``seconds`` from now and has nothing to wake it."""
        deadline = self._elapsed + seconds
        async with asyncio.timeout(5):
            while not any(at == deadline and not event.is_set() for at, _, event in self._waits):
                self._slept.clear()
                await self._slept.wait()


class Reader:
    """Take messages from a stream and tell when none is coming."""

    def __init__(self, stream: Stream) -> None:
        self.stream = stream
        self._messages = stream.messages()
        self._pending: asyncio.Task | None = None

    async def next(self, patience: float = 5.0) -> Message | str | None:
        """Return the next message, ``END`` once the stream finished, or ``None`` if nothing came.

        ``patience`` bounds real waiting; a passing test only reaches it when it expects nothing.
        """
        task = self._pending or asyncio.create_task(anext(self._messages, END))
        self._pending = None
        done, _ = await asyncio.wait({task}, timeout=patience)
        if not done:
            self._pending = task
            return None
        message = task.result()
        if message != END:
            check_against_contract(message)
        return message

    async def message(self) -> Message:
        message = await self.next()
        assert message is not None and not isinstance(message, str), 'no message came'
        return message

    async def change(self) -> tuple[Change, str]:
        """The next message, which has to be a change, and its event ID."""
        message = await self.message()
        assert isinstance(message.data, Change) and message.id is not None, message
        return message.data, message.id

    async def changes(self, count: int) -> list[Change]:
        return [(await self.change())[0] for _ in range(count)]

    async def nothing(self) -> bool:
        return await self.next(patience=0.3) is None

    async def rest(self) -> list[Message]:
        """Everything up to the end of the stream."""
        messages: list[Message] = []
        while (message := await self.next()) != END:
            assert message is not None and not isinstance(message, str), 'the stream stayed open'
            messages.append(message)
        return messages

    async def close(self) -> None:
        if self._pending is not None:
            self._pending.cancel()
            with suppress(asyncio.CancelledError):
                await self._pending


def resets(messages: list[Message]) -> list[str]:
    """The reasons of the given messages, which all have to be resets without an event ID."""
    reasons = []
    for message in messages:
        assert isinstance(message.data, Reset) and message.id is None, message
        reasons.append(message.data.reason)
    return reasons


def check_against_contract(message: Message) -> None:
    """Fail on event data that the contract's type for that event refuses."""
    schema = {'$ref': f'#/$defs/{_TYPES[message.event]}', '$defs': _CONTRACT['$defs']}
    data = message.data.model_dump(mode='json', by_alias=True, exclude_none=True)
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(data)
