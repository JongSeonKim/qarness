"""The control WebSocket registry's senders of cancellation and wake notices."""

import asyncio
import json
import operator

from uuid import uuid4

import pytest

from backend.common import control_connections
from backend.common.control_connections import CancelNotice, ControlConnections, WakeTarget
from tests.support.contract_tables import WAKE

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


class _Clock:
    """Time that passes only when the test moves it."""

    def __init__(self) -> None:
        self.now = 0.0
        self._sleepers: list[tuple[float, asyncio.Future[None]]] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        woken = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.now + seconds, woken))
        await woken

    async def run_until(self, end: float, *, including: bool = True) -> None:
        """Wake, in order, whoever is due before ``end``, and at it when ``including``."""
        await _settle()
        while due := [item for item in self._sleepers if item[0] < end or (including and item[0] == end)]:
            first = min(due, key=operator.itemgetter(0))
            self._sleepers.remove(first)
            self.now = first[0]
            if not first[1].done():
                first[1].set_result(None)
            await _settle()


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def _waking_pc(clock: _Clock, sent: list[int]) -> tuple[ControlConnections, WakeTarget]:
    async def send(_text: str) -> None:  # ruff:ignore[unused-async]
        sent.append(round(clock.now * 1000))

    connections = ControlConnections(clock=clock, sleep=clock.sleep)
    target = WakeTarget(uuid4(), 8, 'session')
    connection = connections.open(owner_id=target.owner_id, epoch=8, device_id='D2', send=send)
    connections.attach_session(connection, target.session_id)
    return connections, target


@pytest.mark.parametrize(('signalled', 'expected'), WAKE['wake_merge'])
async def test_wake_notices_to_one_pc_are_merged_as_the_table_says(signalled: list[int], expected: list[int]) -> None:
    """Send at once, then at most one notice per interval, at its end, for what was signalled within it."""
    clock, sent = _Clock(), []
    connections, target = _waking_pc(clock, sent)

    for at in signalled:
        # A signal made at the very time a notice is due is still covered by that notice.
        await clock.run_until(at / 1000, including=False)
        clock.now = at / 1000
        connections.wake([target])
        await _settle()
        await clock.run_until(at / 1000)
    await clock.run_until(float('inf'))

    assert sent == expected


async def test_closing_the_connection_drops_the_notice_that_was_waiting() -> None:
    """A PC that has gone is owed nothing."""
    clock, sent = _Clock(), []
    connections, target = _waking_pc(clock, sent)
    connections.wake([target])
    await _settle()
    connections.wake([target])
    await _settle()

    connections.close(connections._current[target.owner_id, 8])
    await clock.run_until(float('inf'))

    assert sent == [0]


async def test_reconnecting_generations_keep_their_interval_and_leave_nothing_behind() -> None:
    """The interval holds for a PC that reconnects within it, and is forgotten once it has passed."""
    clock, sent = _Clock(), []

    async def send(_text: str) -> None:  # ruff:ignore[unused-async]
        sent.append(round(clock.now * 1000))

    connections = ControlConnections(clock=clock, sleep=clock.sleep)
    owner_id = uuid4()
    for generation in (8, 9, 10):
        for session_id in ('first', 'reconnected'):
            connection = connections.open(owner_id=owner_id, epoch=generation, device_id='D2', send=send)
            connections.attach_session(connection, session_id)
            connections.wake([WakeTarget(owner_id, generation, session_id)])
            await clock.run_until(clock.now + 1 if session_id == 'reconnected' else clock.now)
            connections.close(connection)
        clock.now += 1
    connections.wake([])

    assert sent == [0, 1000, 2000, 3000, 4000, 5000]
    assert (connections._current, connections._waking, connections._wake_sessions, connections._wake_after) == (
        {},
        {},
        {},
        {},
    )


async def test_a_wake_notice_that_cannot_be_sent_is_given_up_and_not_sent_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A send that times out is given up, which leaves the connection free for the next frame."""
    monkeypatch.setattr(control_connections, 'WAKE_SEND_TIMEOUT_SECONDS', 0.05)
    sent: list[str] = []

    async def send(text: str) -> None:
        sent.append(text)
        if len(sent) == 1:
            await asyncio.Event().wait()

    connections = ControlConnections()
    target = WakeTarget(uuid4(), 8, 'session')
    connection = connections.open(owner_id=target.owner_id, epoch=8, device_id='D2', send=send)
    connections.attach_session(connection, target.session_id)

    connections.wake([target])
    await _settle()
    await asyncio.wait_for(connection.send_text('next'), timeout=1.0)
    await _settle()

    assert [json.loads(frame)['op'] if frame != 'next' else frame for frame in sent] == ['tasks.wake', 'next']
