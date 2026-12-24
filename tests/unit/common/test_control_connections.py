"""The control WebSocket registry's cancellation notice sender."""

import asyncio
import json

from uuid import uuid4

import pytest

from backend.common import control_connections
from backend.common.control_connections import CancelNotice, ControlConnections

pytestmark = pytest.mark.unit


async def test_cancel_send_gives_up_after_its_timeout_without_retrying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Do not send again after a blocked PC connection takes too long to accept tasks.cancel."""
    monkeypatch.setattr(control_connections, 'CANCEL_SEND_TIMEOUT_SECONDS', 0.05)
    gate = asyncio.Event()
    sent: list[str] = []

    async def send(text: str) -> None:
        sent.append(text)
        if len(sent) == 1:
            await gate.wait()

    connections = ControlConnections()
    owner_id = uuid4()
    connection = connections.open(owner_id=owner_id, epoch=8, device_id='D2', send=send)
    connections.attach_session(connection, 'session')
    notice = CancelNotice(
        owner_id=owner_id,
        device_id='D2',
        generation=8,
        job_id=uuid4(),
        run_id=uuid4(),
        assignment_no=1,
    )
    loop = asyncio.get_running_loop()
    started = loop.time()
    assert await connections.notify_cancel(notice) is False
    assert loop.time() - started < 1.0
    assert len(sent) == 1
    frame = json.loads(sent[0])
    assert (
        connections.take_cancel_response(
            connection,
            {
                'protocol_version': 1,
                'op': 'tasks.cancel',
                'request_id': frame['request_id'],
                'device_id': 'D2',
                'device_epoch': 8,
                'session_id': 'session',
                'ok': True,
                'body': {'received': True},
            },
        )
        is None
    )
    gate.set()
    await asyncio.wait_for(connection.send_text('next'), timeout=1.0)
    assert len(sent) == 2
