import asyncio
import threading

from io import BytesIO
from unittest.mock import Mock

import pytest

from backend.core import storage

pytestmark = pytest.mark.unit

_ID = 'fixture-instance'


def _client(marker: str = _ID) -> Mock:
    client = Mock()
    client.get_object.side_effect = lambda **_kw: {'Body': BytesIO(marker.encode())}
    return client


async def test_success_is_reused_for_thirty_seconds() -> None:
    """Read once inside the window and again when it ends."""
    now = 100.0
    client = _client()
    check = storage.EvidenceStorageCheck(client, 'bucket', _ID, clock=lambda: now)

    await check()
    now = 129.9
    await check()
    assert client.get_object.call_count == 1

    now = 130.0
    await check()
    assert client.get_object.call_count == 2


async def test_failure_is_not_remembered() -> None:
    """Read again right after a failure and reuse only the recovery."""
    client = _client()
    recovered = client.get_object.side_effect
    client.get_object.side_effect = OSError
    check = storage.EvidenceStorageCheck(client, 'bucket', _ID, clock=lambda: 0.0)

    for _ in range(2):
        with pytest.raises(OSError):
            await check()
    client.get_object.side_effect = recovered
    await check()
    await check()

    assert client.get_object.call_count == 3


async def test_fresh_read_replaces_the_remembered_result() -> None:
    """Always read, extend the window on success and forget the success on failure."""
    now = 0.0
    client = _client()
    passing = client.get_object.side_effect
    check = storage.EvidenceStorageCheck(client, 'bucket', _ID, clock=lambda: now)

    await check()
    now = 20.0
    await check(fresh=True)
    now = 49.9
    await check()
    assert client.get_object.call_count == 2

    client.get_object.side_effect = OSError
    with pytest.raises(OSError):
        await check(fresh=True)
    client.get_object.side_effect = passing
    await check()
    assert client.get_object.call_count == 4


async def test_overlapping_calls_share_a_read_that_outlives_a_cancelled_waiter() -> None:
    """Answer the remaining callers from the one read when another caller leaves."""
    started, release = threading.Event(), threading.Event()

    def read(**_kw: object) -> dict[str, BytesIO]:
        started.set()
        assert release.wait(5)
        return {'Body': BytesIO(_ID.encode())}

    client = Mock()
    client.get_object.side_effect = read
    check = storage.EvidenceStorageCheck(client, 'bucket', _ID)
    waiters = [asyncio.create_task(check()) for _ in range(10)]
    try:
        assert await asyncio.to_thread(started.wait, 5)
        waiters[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiters[0]
    finally:
        release.set()

    assert await asyncio.gather(*waiters[1:]) == [None] * 9
    assert client.get_object.call_count == 1


async def test_older_success_does_not_replace_a_newer_failure() -> None:
    """Keep nothing when a read that started later has already failed."""
    started, release = threading.Event(), threading.Event()

    def slow_success(**_kw: object) -> dict[str, BytesIO]:
        started.set()
        assert release.wait(5)
        return {'Body': BytesIO(_ID.encode())}

    client = Mock()
    client.get_object.side_effect = slow_success
    check = storage.EvidenceStorageCheck(client, 'bucket', _ID)
    older = asyncio.create_task(check())
    try:
        assert await asyncio.to_thread(started.wait, 5)
        client.get_object.side_effect = OSError
        with pytest.raises(OSError):
            await check(fresh=True)
    finally:
        release.set()
    await older

    with pytest.raises(OSError):
        await check()


async def test_call_after_a_newer_failure_does_not_join_an_older_read() -> None:
    """Read again for a later caller while the earlier caller keeps waiting for its own read."""
    started, release = threading.Event(), threading.Event()

    def slow_success(**_kw: object) -> dict[str, BytesIO]:
        started.set()
        assert release.wait(5)
        return {'Body': BytesIO(_ID.encode())}

    client = Mock()
    client.get_object.side_effect = slow_success
    check = storage.EvidenceStorageCheck(client, 'bucket', _ID)
    earlier = asyncio.create_task(check())
    try:
        assert await asyncio.to_thread(started.wait, 5)
        client.get_object.side_effect = OSError
        with pytest.raises(OSError):
            await check(fresh=True)
        later = asyncio.create_task(check())
        # A caller that joined the earlier read would still be waiting here.
        await asyncio.wait({later}, timeout=1)
    finally:
        release.set()

    await earlier
    with pytest.raises(OSError):
        await later
    assert client.get_object.call_count == 3


async def test_success_belongs_to_one_client_bucket_and_instance() -> None:
    """Check another bucket, instance ID or client by itself after one has passed."""
    client = _client()
    await storage.EvidenceStorageCheck(client, 'bucket', _ID)()
    await storage.EvidenceStorageCheck(client, 'other-bucket', _ID)()
    with pytest.raises(storage.EvidenceBucketOwnerMismatchError):
        await storage.EvidenceStorageCheck(client, 'bucket', 'other-instance')()

    assert [entry.kwargs['Bucket'] for entry in client.get_object.call_args_list] == [
        'bucket',
        'other-bucket',
        'bucket',
    ]
    with pytest.raises(storage.EvidenceBucketOwnerMismatchError):
        await storage.EvidenceStorageCheck(_client('other-instance'), 'bucket', _ID)()
