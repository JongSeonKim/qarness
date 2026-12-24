"""Open PC control WebSockets and the cancel requests sent to them."""

import asyncio
import json

from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from backend.common.daemon_contract import SUPPORTED_PROTOCOL_VERSION
from backend.common.log import log

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

CANCEL_SEND_TIMEOUT_SECONDS = 2.0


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
class CancelAck:
    """A PC's acknowledgement of one tasks.cancel request."""

    owner_id: UUID
    generation: int
    device_id: str
    job_id: UUID
    run_id: UUID
    assignment_no: int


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

    def __init__(self) -> None:
        self._current: dict[tuple[UUID, int], ControlConnection] = {}
        self._pending: OrderedDict[str, tuple[ControlConnection, CancelNotice]] = OrderedDict()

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

    def take_cancel_response(self, connection: ControlConnection, payload: dict[str, Any]) -> CancelAck | None:
        """Match a response frame to a cancel request sent on this connection."""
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
        return CancelAck(
            owner_id=notice.owner_id,
            generation=notice.generation,
            device_id=notice.device_id,
            job_id=notice.job_id,
            run_id=notice.run_id,
            assignment_no=notice.assignment_no,
        )
