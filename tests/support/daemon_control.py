"""Helpers for driving /v1/control over HTTPS and an in-process WebSocket."""

import asyncio
import json

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Self

if TYPE_CHECKING:
    from fastapi import FastAPI
    from starlette.types import Message, Scope


@dataclass(frozen=True, slots=True)
class WebSocketRejected:
    status: int
    headers: dict[bytes, bytes]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


@dataclass(frozen=True, slots=True)
class WebSocketClosed:
    code: int


class WebSocketClient:
    """Run the ASGI app for one WebSocket connection on the test event loop."""

    def __init__(self, app: FastAPI, *, headers: dict[str, str] | None = None) -> None:
        path = '/v1/control'
        header_pairs = [(name.lower().encode(), value.encode()) for name, value in (headers or {}).items()]
        self.scope: Scope = {
            'type': 'websocket',
            'asgi': {'version': '3.0'},
            'http_version': '1.1',
            'scheme': 'ws',
            'server': ('test', 80),
            'client': ('127.0.0.1', 12345),
            'root_path': '',
            'path': path,
            'raw_path': path.encode(),
            'query_string': b'',
            'headers': header_pairs,
            'subprotocols': [],
            'extensions': {'websocket.http.response': {}},
            'app': app,
            'state': {},
        }
        self._incoming: asyncio.Queue[Message] = asyncio.Queue()
        self._outgoing: asyncio.Queue[Message] = asyncio.Queue()
        self._incoming.put_nowait({'type': 'websocket.connect'})
        self._task = asyncio.create_task(app(self.scope, self._receive, self._send))
        self._closed = False

    async def _receive(self) -> Message:
        return await self._incoming.get()

    async def _send(self, message: Message) -> None:
        await self._outgoing.put(message)

    async def _next(self, timeout: float = 5.0) -> Message:
        outgoing = asyncio.create_task(self._outgoing.get())
        try:
            done, _pending = await asyncio.wait(
                {outgoing, self._task}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
            if outgoing in done:
                return outgoing.result()
            if self._task in done:
                exception = self._task.exception()
                if exception is not None:
                    raise exception
                if not self._outgoing.empty():
                    return self._outgoing.get_nowait()
                raise AssertionError('the WebSocket handler ended without another message')
            raise TimeoutError('the WebSocket handler did not answer in time')
        finally:
            if not outgoing.done():
                outgoing.cancel()
            try:
                await outgoing
            except asyncio.CancelledError:
                pass

    @classmethod
    async def connect(
        cls, app: FastAPI, *, headers: dict[str, str] | None = None
    ) -> Self | WebSocketRejected | WebSocketClosed:
        client = cls(app, headers=headers)
        first = await client._next()
        if first['type'] == 'websocket.accept':
            return client
        if first['type'] == 'websocket.http.response.start':
            body_message = await client._next()
            for _ in range(100):
                if client._task.done():
                    break
                await asyncio.sleep(0.01)
            if not client._task.done():
                client._task.cancel()
            return WebSocketRejected(
                status=first['status'],
                headers=dict(first['headers']),
                body=body_message.get('body', b''),
            )
        if first['type'] == 'websocket.close':
            await client._finish()
            return WebSocketClosed(first['code'])
        raise AssertionError(f'unexpected WebSocket event {first["type"]}')

    async def _finish(self) -> None:
        if not self._task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=1.0)
            except TimeoutError, asyncio.CancelledError:
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass

    async def close(self, code: int = 1000) -> None:
        if self._closed:
            return
        self._closed = True
        if not self._task.done():
            self._incoming.put_nowait({'type': 'websocket.disconnect', 'code': code})
        await self._finish()

    async def drop(self) -> None:
        """Lose the connection without a close frame."""
        await self.close(1006)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc_info: object) -> None:
        await self.close()

    async def send_raw(self, text: str) -> Message:
        self._incoming.put_nowait({'type': 'websocket.receive', 'text': text})
        return await self._next()

    async def request(self, payload: dict[str, object]) -> dict[str, object] | WebSocketClosed:
        message = await self.send_raw(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
        if message['type'] == 'websocket.send':
            return json.loads(message['text'])
        if message['type'] == 'websocket.close':
            self._closed = True
            await self._finish()
            return WebSocketClosed(message['code'])
        return WebSocketClosed(1006)

    async def receive(self, timeout: float = 5.0) -> dict[str, object]:
        """Read the next server-initiated control frame."""
        message = await self._next(timeout=timeout)
        if message['type'] == 'websocket.send':
            return json.loads(message['text'])
        if message['type'] == 'websocket.close':
            self._closed = True
            await self._finish()
            return {'closed': message['code']}
        raise AssertionError(f'unexpected WebSocket event {message["type"]}')

    def reply(self, payload: dict[str, object]) -> None:
        """Send a control frame that expects no answer, such as a response to tasks.cancel."""
        self._incoming.put_nowait({
            'type': 'websocket.receive',
            'text': json.dumps(payload, ensure_ascii=False, separators=(',', ':')),
        })

    def bearer_headers(self, token: str) -> dict[str, str]:
        return {'Authorization': f'Bearer {token}'}


def request_payload(
    *,
    op: str,
    body: dict[str, object],
    request_id: str,
    device_id: str = 'D2',
    device_epoch: int = 8,
    session_id: str | None = None,
    protocol_version: int = 1,
) -> dict[str, object]:
    """Build one PC control request envelope."""
    payload: dict[str, object] = {
        'protocol_version': protocol_version,
        'op': op,
        'request_id': request_id,
        'device_id': device_id,
        'device_epoch': device_epoch,
        'body': body,
    }
    if session_id is not None:
        payload['session_id'] = session_id
    return payload
