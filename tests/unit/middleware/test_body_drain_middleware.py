"""ASGI contracts for draining unread request bodies before a response starts."""

from typing import TYPE_CHECKING

import pytest

pytestmark = pytest.mark.unit

if TYPE_CHECKING:
    from starlette.types import Message, Receive, Scope, Send

_WITH_BODY = {'type': 'http', 'headers': [(b'content-length', b'3')]}


async def test_a_refusal_starts_only_after_the_unread_body_is_drained() -> None:
    """Verify a response sent before the body was read reaches the server with the body consumed."""
    from backend.middleware.body_drain_middleware import RequestBodyDrainMiddleware

    chunks = [b'a', b'b', b'c']
    sent = []

    async def receive() -> Message:  # ruff:ignore[unused-async]
        return {'type': 'http.request', 'body': chunks.pop(0), 'more_body': bool(chunks)}

    async def send(message: Message) -> None:  # ruff:ignore[unused-async]
        assert not chunks
        sent.append(message)

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await send({'type': 'http.response.start', 'status': 401, 'headers': []})

    await RequestBodyDrainMiddleware(app)(_WITH_BODY, receive, send)

    assert sent[0]['status'] == 401


async def test_an_unhandled_error_drains_before_the_server_error_response() -> None:
    """Verify the body is consumed before the error reaches the handler that answers outside this middleware."""
    from backend.middleware.body_drain_middleware import RequestBodyDrainMiddleware

    chunks = [b'a', b'b', b'c']

    async def receive() -> Message:  # ruff:ignore[unused-async]
        return {'type': 'http.request', 'body': chunks.pop(0), 'more_body': bool(chunks)}

    async def send(message: Message) -> None:  # ruff:ignore[unused-async]
        raise AssertionError(message)

    async def app(scope: Scope, receive: Receive, send: Send) -> None:  # ruff:ignore[unused-async]
        raise RuntimeError

    with pytest.raises(RuntimeError):
        await RequestBodyDrainMiddleware(app)(_WITH_BODY, receive, send)

    assert not chunks


@pytest.mark.parametrize('stop', ['disconnect', 'timeout'])
async def test_an_unfinished_sender_cannot_prevent_the_response(stop: str) -> None:
    """Verify disconnected and stalled senders release the pending response."""
    import asyncio

    from backend.middleware.body_drain_middleware import RequestBodyDrainMiddleware

    sent = []

    async def receive() -> Message:
        if stop == 'timeout':
            await asyncio.Future()
        return {'type': 'http.disconnect'}

    async def send(message: Message) -> None:  # ruff:ignore[unused-async]
        sent.append(message)

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await send({'type': 'http.response.start', 'status': 401, 'headers': []})

    await RequestBodyDrainMiddleware(app, timeout=0.01)(_WITH_BODY, receive, send)

    assert sent[0]['status'] == 401
