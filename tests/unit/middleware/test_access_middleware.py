from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from backend.middleware import access_middleware

if TYPE_CHECKING:
    from starlette.types import Message, Receive, Scope, Send

pytestmark = pytest.mark.unit


async def test_access_log_records_only_the_request_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the query string out of access records while logging the request path."""
    debug = Mock()
    monkeypatch.setattr(access_middleware.log, 'debug', debug)

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': b'ok'})

    async def receive() -> Message:  # ruff: ignore[unused-async]
        raise AssertionError('request body should not be read')

    async def send(message: Message) -> None:
        pass

    await access_middleware.AccessMiddleware(app)(
        {'type': 'http', 'method': 'GET', 'path': '/items', 'query_string': b'query=private-search'},
        receive,
        send,
    )

    logged = repr(debug.call_args_list)
    assert '/items' in logged
    assert 'private-search' not in logged
    assert '?' not in logged
