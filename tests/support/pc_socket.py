"""The person's PC on a control WebSocket."""

from typing import TYPE_CHECKING

from tests.support.daemon_control import WebSocketClient, request_payload
from tests.support.daemon_pairing import example_step

if TYPE_CHECKING:
    from fastapi import FastAPI

    from tests.support.daemon_person import Person


async def connect_pc_socket(app: FastAPI, person: Person, *, wake: bool = False) -> WebSocketClient:
    """Open the PC's WebSocket, say hello and give the person the new session.

    ``wake`` negotiates being told of new work.
    """
    socket = await WebSocketClient.connect(app, headers={'Authorization': f'Bearer {person.token}'})
    assert isinstance(socket, WebSocketClient), socket
    hello = example_step('registration-browser.json', 'hello')['request']['body']
    if wake:
        hello = hello | {'capabilities': [*hello['capabilities'], 'wake']}
    answer = await socket.request(
        request_payload(
            op='session.hello',
            body=hello,
            request_id='hello',
            device_id=person.device_id,
            device_epoch=person.generation,
        )
    )
    assert isinstance(answer, dict), answer
    assert answer['ok'] is True, answer
    body = answer['body']
    assert isinstance(body, dict), body
    session_id = body['session_id']
    assert isinstance(session_id, str), session_id
    person.session_id = session_id
    return socket
