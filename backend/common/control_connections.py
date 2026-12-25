"""Open PC control WebSockets and what the server sends to them on its own: cancel requests and wake notices."""

import asyncio
import json
import time

from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from backend.common.daemon_contract import SUPPORTED_PROTOCOL_VERSION
from backend.common.log import log

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

CANCEL_SEND_TIMEOUT_SECONDS = 2.0
WAKE_SEND_TIMEOUT_SECONDS = 2.0
WAKE_MIN_INTERVAL_SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class CancelNotice:
    """The PC and task the server tells to cancel after an action commits."""

    owner_id: UUID
    device_id: str
    generation: int
    job_id: UUID
    run_id: UUID
    assignment_no: int


@dataclass(frozen=True, slots=True)
class WakeTarget:
    """A PC session that negotiated being told that new work may be waiting for it."""

    owner_id: UUID
    generation: int
    session_id: str


class ControlConnection:
    """One accepted control WebSocket, authenticated for a registration generation."""

    def __init__(
        self,
        *,
        owner_id: UUID,
        epoch: int,
        device_id: str,
        send: Callable[[str], Awaitable[None]],
    ) -> None:
        self.owner_id = owner_id
        self.epoch = epoch
        self.device_id = device_id
        self.session_id: str | None = None
        self._send = send
        self._lock = asyncio.Lock()

    async def send_text(self, text: str) -> None:
        async with self._lock:
            await self._send(text)


class ControlConnections:
    """The current control connection of each registration generation in this process."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._current: dict[tuple[UUID, int], ControlConnection] = {}
        self._pending: OrderedDict[str, tuple[ControlConnection, CancelNotice]] = OrderedDict()
        self._clock = clock
        self._sleep = sleep
        # Per PC: the earliest time of its next wake notice, the one waiting for that time and the session it is for.
        self._wake_after: dict[tuple[UUID, int], float] = {}
        self._waking: dict[tuple[UUID, int], asyncio.Task[None]] = {}
        self._wake_sessions: dict[tuple[UUID, int], str] = {}
        self._sending: set[asyncio.Task[None]] = set()

    def open(
        self, *, owner_id: UUID, epoch: int, device_id: str, send: Callable[[str], Awaitable[None]]
    ) -> ControlConnection:
        return ControlConnection(owner_id=owner_id, epoch=epoch, device_id=device_id, send=send)

    def attach_session(self, connection: ControlConnection, session_id: str) -> None:
        connection.session_id = session_id
        self._current[connection.owner_id, connection.epoch] = connection

    def close(self, connection: ControlConnection) -> None:
        key = (connection.owner_id, connection.epoch)
        if self._current.get(key) is connection:
            del self._current[key]
            self._wake_sessions.pop(key, None)
            if waiting := self._waking.pop(key, None):
                waiting.cancel()
        self._forget_passed_intervals()
        for request_id in [request for request, (owner, _) in self._pending.items() if owner is connection]:
            self._pending.pop(request_id, None)

    async def notify_cancel(self, notice: CancelNotice) -> bool:
        """Send tasks.cancel once over the PC's open connection, without retrying a failure."""
        connection = self._current.get((notice.owner_id, notice.generation))
        if connection is None or connection.device_id != notice.device_id or connection.session_id is None:
            return False
        request_id = f'cancel-{uuid4().hex}'
        payload: dict[str, object] = {
            'protocol_version': SUPPORTED_PROTOCOL_VERSION,
            'op': 'tasks.cancel',
            'request_id': request_id,
            'device_id': notice.device_id,
            'device_epoch': notice.generation,
            'session_id': connection.session_id,
            'body': {
                'task_id': str(notice.job_id),
                'attempt_id': str(notice.run_id),
                'dispatch_gen': notice.assignment_no,
            },
        }
        self._pending[request_id] = (connection, notice)
        while len(self._pending) > 1024:
            self._pending.popitem(last=False)
        try:
            await asyncio.wait_for(
                connection.send_text(json.dumps(payload, ensure_ascii=False, separators=(',', ':'))),
                timeout=CANCEL_SEND_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            self._pending.pop(request_id, None)
            log.warning('Could not send tasks.cancel over the PC connection ({})', type(exc).__name__)
            return False
        return True

    def wake(self, targets: Iterable[WakeTarget]) -> None:
        """Send tasks.wake to each PC without waiting for it, at most once per interval and without retrying.

        What is signalled while a notice waits for its interval to end is covered by that notice.
        """
        self._forget_passed_intervals()
        for target in targets:
            key = (target.owner_id, target.generation)
            connection = self._current.get(key)
            if connection is None or connection.session_id != target.session_id:
                continue
            self._wake_sessions[key] = target.session_id
            if key in self._waking:
                continue
            delay = max(0.0, self._wake_after.get(key, 0.0) - self._clock())
            task = asyncio.create_task(self._send_wake(key, delay))
            self._waking[key] = task
            self._sending.add(task)
            task.add_done_callback(self._sending.discard)

    def _forget_passed_intervals(self) -> None:
        """Drop the times that no longer delay anything; one still ahead also holds for a PC that reconnects."""
        now = self._clock()
        for key in [key for key, after in self._wake_after.items() if after <= now]:
            del self._wake_after[key]

    async def _send_wake(self, key: tuple[UUID, int], delay: float) -> None:
        if delay:
            await self._sleep(delay)
        del self._waking[key]
        session_id = self._wake_sessions.pop(key)
        connection = self._current.get(key)
        if connection is None or connection.session_id != session_id:
            return
        self._wake_after[key] = self._clock() + WAKE_MIN_INTERVAL_SECONDS
        payload: dict[str, object] = {
            'protocol_version': SUPPORTED_PROTOCOL_VERSION,
            'op': 'tasks.wake',
            'request_id': f'wake-{uuid4().hex}',
            'device_id': connection.device_id,
            'device_epoch': connection.epoch,
            'session_id': session_id,
            'body': {},
        }
        try:
            await asyncio.wait_for(
                connection.send_text(json.dumps(payload, ensure_ascii=False, separators=(',', ':'))),
                timeout=WAKE_SEND_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            log.warning('Could not send tasks.wake over the PC connection ({})', type(exc).__name__)

    def take_cancel_response(self, connection: ControlConnection, payload: dict[str, Any]) -> CancelNotice | None:
        """The notice a response frame on this connection acknowledges as received."""
        if payload.get('protocol_version') != SUPPORTED_PROTOCOL_VERSION or payload.get('op') != 'tasks.cancel':
            return None
        request_id = payload.get('request_id')
        if not isinstance(request_id, str):
            return None
        pending = self._pending.get(request_id)
        if pending is None:
            return None
        owner, notice = pending
        if (
            owner is not connection
            or payload.get('device_id') != notice.device_id
            or payload.get('device_epoch') != notice.generation
            or payload.get('session_id') != connection.session_id
        ):
            return None
        self._pending.pop(request_id, None)
        body = payload.get('body')
        if payload.get('ok') is not True or not isinstance(body, dict) or body.get('received') is not True:
            return None
        return notice
