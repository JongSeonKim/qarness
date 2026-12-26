import hashlib

from io import BytesIO
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from backend.common import daemon_contract
from backend.core.evidence_reads import Chunk, EvidenceReads, Original
from tests.support.contract_tables import DAEMON_CONTROL

if TYPE_CHECKING:
    from pathlib import Path

    from mypy_boto3_s3 import S3Client


class _Objects:
    def __init__(self) -> None:
        self.stored: dict[str, bytes] = {}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:  # ruff:ignore[invalid-argument-name]
        return {'Body': BytesIO(self.stored[Key])}

    def add(self, data: bytes) -> Original:
        key = uuid4()
        self.stored[str(key)] = data
        return Original(key, str(key), len(data), hashlib.sha256(data).digest())


def test_the_limits_are_the_contracts() -> None:
    values = DAEMON_CONTROL['x-qarness-values']['read_temp']
    assert values == {
        'max_concurrent': daemon_contract.READ_TEMP_MAX_CONCURRENT,
        'max_total_bytes': daemon_contract.READ_TEMP_MAX_TOTAL_BYTES,
        'idle_seconds': daemon_contract.READ_TEMP_IDLE_SECONDS,
    }


async def test_files_and_bytes_are_bounded_until_one_has_been_idle(tmp_path: Path) -> None:
    def kept() -> int:
        return len(list(tmp_path.iterdir()))

    now = [0.0]
    objects = _Objects()
    reads = EvidenceReads(tmp_path, max_concurrent=2, max_total_bytes=10, idle_seconds=300, clock=lambda: now[0])

    async def read(original: Original) -> object:
        found = await reads.chunk(original, 0, client=cast('S3Client', objects), bucket='b')
        return found.data if isinstance(found, Chunk) else found

    first, second, third, large = (objects.add(data) for data in (b'1111', b'2222', b'33', b'4' * 7))
    assert await read(first) == b'1111'
    assert await read(large) == 'temp_full'
    now[0] = 100
    assert await read(second) == b'2222'
    assert await read(third) == 'temp_full'
    now[0] = 299
    assert await read(third) == 'temp_full'
    now[0] = 300
    assert await read(third) == b'33'
    assert kept() == 2
    now[0] = 600
    reads.evict_idle()
    assert kept() == 0
    assert await read(first) == b'1111'
    await reads.aclose()
    assert kept() == 0
