import asyncio
import json

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Request, Response, WebSocket, WebSocketDisconnect

from backend.app.daemon.api.errors import plain_error
from backend.app.daemon.domain.control import ControlClose, ControlPlainError, ControlReply
from backend.app.daemon.service import control as control_service
from backend.common.daemon_contract import CONTROL_RETIREMENT_CHECK_SECONDS, DAEMON_BODY_MAX_BYTES
from backend.common.response.contract_error import ContractError
from backend.database.db import CurrentSessionFactory
from backend.middleware.body_limit_middleware import RequestBodyLimit
from backend.utils.serializers import MsgSpecJSONResponse

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.types import Message

    from backend.app.user.service.daemon import ControlCredential
    from backend.common.recent_requests import RecentRequests
    from backend.database.db import SessionFactory

router = APIRouter()

# Close codes of a peer that ended the connection on purpose: normal closure and going away.
_NORMAL_CLOSE_CODES = frozenset({1000, 1001})


def _bearer_token(value: str | None) -> str | None:
    if not value:
        return None
    scheme, separator, token = value.partition(' ')
    token = token.strip()
    if not separator or scheme.lower() != 'bearer' or not token or any(char.isspace() for char in token):
        return None
    return token


def _recent_requests(request: Request) -> RecentRequests:
    return request.app.state.daemon_recent_requests


@router.post(
    '/control',
    dependencies=[Depends(RequestBodyLimit(DAEMON_BODY_MAX_BYTES))],
    responses={status: {'model': ContractError} for status in (400, 401, 413, 503)},
)
async def control_http(
    request: Request,
    factory: CurrentSessionFactory,
) -> Response:
    raw = await request.body()
    outcome = await control_service.handle_message(
        factory,
        token=_bearer_token(request.headers.get('authorization')),
        raw=raw,
        memory=_recent_requests(request),
        transport='http',
        review_dispatch_enabled=request.app.state.review_dispatch_enabled,
    )
    if isinstance(outcome, ControlReply):
        return MsgSpecJSONResponse(outcome.payload, status_code=200)
    if isinstance(outcome, ControlPlainError):
        return plain_error(outcome.code, status=outcome.status, retryable=outcome.retryable)
    return plain_error('invalid_request', status=400, retryable=False)


async def _deny_websocket(websocket: WebSocket, outcome: ControlPlainError) -> None:
    if 'websocket.http.response' in websocket.scope.get('extensions', {}):
        body = json.dumps(
            {'error': {'code': outcome.code, 'retryable': outcome.retryable}},
            ensure_ascii=False,
            separators=(',', ':'),
        ).encode()
        await websocket.send_denial_response(
            Response(
                content=body,
                status_code=outcome.status,
                headers={'content-type': 'application/json', 'cache-control': 'no-store'},
            )
        )
        return
    await websocket.close(code=1008)


@router.websocket(
    '/control',
    dependencies=[Depends(RequestBodyLimit(DAEMON_BODY_MAX_BYTES))],
)
async def control_websocket(
    websocket: WebSocket,
    factory: CurrentSessionFactory,
) -> None:
    token = _bearer_token(websocket.headers.get('authorization'))
    credential = await control_service.authenticate_websocket(factory, token=token)
    if isinstance(credential, ControlPlainError):
        await _deny_websocket(websocket, credential)
        return
    await websocket.accept()
    review_dispatch_enabled = websocket.app.state.review_dispatch_enabled
    served: list[str] = []
    close_code: int | None = None
    try:
        close_code = await _serve_frames(websocket, factory, credential=credential, token=token, served=served)
    except WebSocketDisconnect as exc:
        close_code = exc.code
    finally:
        if served and close_code in _NORMAL_CLOSE_CODES:
            await control_service.close_session(
                factory, token=token, session_id=served[-1], review_dispatch_enabled=review_dispatch_enabled
            )


async def _messages_while_registered(
    websocket: WebSocket, factory: SessionFactory, credential: ControlCredential
) -> AsyncIterator[Message]:
    """Yield what the peer sends until the registration is ended, then stop.

    The check runs between messages, so it never interrupts one being answered.
    """
    loop = asyncio.get_running_loop()
    check_at = loop.time() + CONTROL_RETIREMENT_CHECK_SECONDS
    while True:
        if loop.time() >= check_at:
            if await control_service.registration_ended(factory, credential):
                return
            check_at = loop.time() + CONTROL_RETIREMENT_CHECK_SECONDS
        try:
            async with asyncio.timeout_at(check_at):
                message = await websocket.receive()
        except TimeoutError:
            continue
        yield message


async def _serve_frames(
    websocket: WebSocket,
    factory: SessionFactory,
    *,
    credential: ControlCredential,
    token: str | None,
    served: list[str],
) -> int | None:
    """Answer frames until either side ends the connection, and return the code the peer closed with.

    A connection whose registration was ended is closed within one check, wherever that happened. The PC learns
    why when it reconnects.
    """
    memory = websocket.app.state.daemon_recent_requests
    review_dispatch_enabled = websocket.app.state.review_dispatch_enabled
    async for message in _messages_while_registered(websocket, factory, credential):
        if message['type'] == 'websocket.disconnect':
            return message.get('code')
        if message['type'] != 'websocket.receive':
            continue
        if message.get('bytes') is not None:
            await websocket.close(code=1008)
            return None
        text = message.get('text')
        if text is None:
            continue
        outcome = await control_service.handle_message(
            factory,
            token=token,
            raw=text.encode('utf-8'),
            memory=memory,
            transport='ws',
            review_dispatch_enabled=review_dispatch_enabled,
        )
        if isinstance(outcome, ControlReply):
            # Remember the session before answering: the peer may already be closing.
            if outcome.session_id is not None:
                served.append(outcome.session_id)
                del served[:-1]
            await websocket.send_text(json.dumps(outcome.payload, ensure_ascii=False, separators=(',', ':')))
        elif isinstance(outcome, ControlClose):
            await websocket.close(code=outcome.code)
            return None
        else:
            await websocket.close(code=1008)
            return None
    await websocket.close(code=1000)
    return None
