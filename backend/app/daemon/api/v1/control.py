import json

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Request, Response, WebSocket, WebSocketDisconnect

from backend.app.daemon.api.credentials import bearer_token
from backend.app.daemon.api.errors import plain_error
from backend.app.daemon.domain.control import ControlClose, ControlPlainError, ControlReply
from backend.app.daemon.service import control as control_service
from backend.common.daemon_contract import DAEMON_BODY_MAX_BYTES
from backend.common.response.contract_error import ContractError
from backend.database.db import CurrentSessionFactory
from backend.middleware.body_limit_middleware import RequestBodyLimit
from backend.utils.serializers import MsgSpecJSONResponse

if TYPE_CHECKING:
    from backend.common.control_connections import ControlConnection, ControlConnections
    from backend.common.recent_requests import RecentRequests
    from backend.database.db import SessionFactory

router = APIRouter()

# Close codes of a peer that ended the connection on purpose: normal closure and going away.
_NORMAL_CLOSE_CODES = frozenset({1000, 1001})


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
        token=bearer_token(request.headers.get('authorization')),
        raw=raw,
        memory=_recent_requests(request),
        transport='http',
        review_dispatch_enabled=request.app.state.review_dispatch_enabled,
        person_tc_limit=request.app.state.person_tc_limit,
        uploads=request.app.state.evidence_uploads,
        upload_client=request.app.state.evidence_upload_client,
        bucket=request.app.state.evidence_bucket,
        wake=request.app.state.control_connections.wake,
    )
    if isinstance(outcome, ControlReply):
        return MsgSpecJSONResponse(outcome.payload, status_code=200)
    if isinstance(outcome, ControlPlainError):
        return plain_error(outcome.code, status=outcome.status, retryable=outcome.retryable)
    return plain_error('invalid_request', status=400, retryable=False)


async def _deny_websocket(websocket: WebSocket, outcome: ControlPlainError) -> None:
    if 'websocket.http.response' in websocket.scope.get('extensions', {}):
        await websocket.send_denial_response(
            plain_error(outcome.code, status=outcome.status, retryable=outcome.retryable)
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
    token = bearer_token(websocket.headers.get('authorization'))
    authenticated = await control_service.authenticate_websocket(factory, token=token)
    if isinstance(authenticated, ControlPlainError):
        await _deny_websocket(websocket, authenticated)
        return
    credential = authenticated
    await websocket.accept()
    connections = websocket.app.state.control_connections
    connection = connections.open(
        owner_id=credential.owner_id,
        epoch=credential.epoch,
        device_id=credential.device_id,
        send=websocket.send_text,
    )
    review_dispatch_enabled = websocket.app.state.review_dispatch_enabled
    served: list[str] = []
    close_code: int | None = None
    try:
        close_code = await _serve_frames(
            websocket, factory, token=token, served=served, connections=connections, connection=connection
        )
    except WebSocketDisconnect as exc:
        close_code = exc.code
    finally:
        connections.close(connection)
        if served and close_code in _NORMAL_CLOSE_CODES:
            await control_service.close_session(
                factory, token=token, session_id=served[-1], review_dispatch_enabled=review_dispatch_enabled
            )


async def _serve_frames(
    websocket: WebSocket,
    factory: SessionFactory,
    *,
    token: str | None,
    served: list[str],
    connections: ControlConnections,
    connection: ControlConnection,
) -> int | None:
    """Answer frames until either side ends the connection, and return the code the peer closed with."""
    memory = websocket.app.state.daemon_recent_requests
    review_dispatch_enabled = websocket.app.state.review_dispatch_enabled
    while True:
        message = await websocket.receive()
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
        if await _consume_response(factory, token=token, connections=connections, connection=connection, text=text):
            continue
        outcome = await control_service.handle_message(
            factory,
            token=token,
            raw=text.encode('utf-8'),
            memory=memory,
            transport='ws',
            review_dispatch_enabled=review_dispatch_enabled,
            person_tc_limit=websocket.app.state.person_tc_limit,
            uploads=websocket.app.state.evidence_uploads,
            upload_client=websocket.app.state.evidence_upload_client,
            bucket=websocket.app.state.evidence_bucket,
            wake=connections.wake,
        )
        if isinstance(outcome, ControlReply):
            # Remember the session before answering: the peer may already be closing.
            if outcome.session_id is not None:
                served.append(outcome.session_id)
                del served[:-1]
                connections.attach_session(connection, outcome.session_id)
            await connection.send_text(json.dumps(outcome.payload, ensure_ascii=False, separators=(',', ':')))
        elif isinstance(outcome, ControlClose):
            await websocket.close(code=outcome.code)
            return None
        else:
            await websocket.close(code=1008)
            return None


async def _consume_response(
    factory: SessionFactory,
    *,
    token: str | None,
    connections: ControlConnections,
    connection: ControlConnection,
    text: str,
) -> bool:
    """Take the PC's answer to what the server sent on its own, which gets no reply."""
    try:
        frame = json.loads(text)
    except ValueError, RecursionError:
        return False
    if not isinstance(frame, dict) or 'ok' not in frame:
        return False
    # A lost or refused wake notice changes nothing: the PC claims on its own period.
    if frame.get('op') == 'tasks.wake':
        return True
    if frame.get('op') != 'tasks.cancel':
        return False
    notice = connections.take_cancel_response(connection, frame)
    if notice is not None:
        await control_service.accept_cancel_ack(factory, token=token, notice=notice)
    return True
