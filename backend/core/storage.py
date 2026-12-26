import asyncio
import hashlib
import os

from functools import lru_cache
from itertools import count
from time import monotonic
from typing import TYPE_CHECKING, Literal

from boto3.session import Session
from botocore.config import Config
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from mypy_boto3_s3 import S3Client

    from backend.core.conf import Settings


EVIDENCE_INSTANCE_MARKER = '.qarness/installation-id'
_REUSE_SECONDS = 30
_DOWNLOAD_PIECE_BYTES = 131_072


class EvidenceBucketOwnerMismatchError(Exception):
    pass


class InvalidEvidenceBucketMarkerError(ValueError):
    pass


def evidence_failure_reason(
    exc: Exception,
) -> Literal['marker_missing', 'marker_invalid', 'marker_mismatch', 'unreadable', 'timeout']:
    if isinstance(exc, (TimeoutError, ConnectTimeoutError, ReadTimeoutError)):
        return 'timeout'
    if isinstance(exc, EvidenceBucketOwnerMismatchError):
        return 'marker_mismatch'
    if isinstance(exc, (InvalidEvidenceBucketMarkerError, UnicodeDecodeError)):
        return 'marker_invalid'
    if is_missing_object(exc):
        return 'marker_missing'
    return 'unreadable'


@lru_cache(maxsize=1)
def _session() -> Session:
    # A session keeps the S3 service model it loaded, over 10 MB, so the clients of one process share it.
    return Session()


def _create_client(config: Settings, *, read_timeout: int) -> S3Client | None:
    # Supply explicit credentials so startup never probes a local credential chain or instance metadata.
    key, secret = config.S3_ACCESS_KEY_ID, config.S3_SECRET_ACCESS_KEY
    if not key or not secret:
        return None
    return _session().client(
        's3',
        endpoint_url=config.S3_ENDPOINT_URL,
        region_name=config.S3_REGION,
        aws_access_key_id=key.get_secret_value(),
        aws_secret_access_key=secret.get_secret_value(),
        config=Config(connect_timeout=1, read_timeout=read_timeout, retries={'total_max_attempts': 1}),
    )


def create_evidence_client(config: Settings) -> S3Client | None:
    return _create_client(config, read_timeout=2)


def create_upload_client(config: Settings) -> S3Client | None:
    return _create_client(config, read_timeout=5)


def put_object(storage: S3Client, bucket: str, key: str, data: bytes) -> None:
    storage.put_object(Bucket=bucket, Key=key, Body=data)


def delete_object(storage: S3Client, bucket: str, key: str) -> None:
    storage.delete_object(Bucket=bucket, Key=key)


def get_object(storage: S3Client, bucket: str, key: str, size: int) -> bytes:
    response = storage.get_object(Bucket=bucket, Key=key)
    body = response['Body']
    try:
        return body.read(size + 1)
    finally:
        body.close()


def is_missing_object(exc: Exception) -> bool:
    return isinstance(exc, ClientError) and exc.response.get('Error', {}).get('Code') in {
        'NoSuchKey',
        'NotFound',
        '404',
    }


def download_object(storage: S3Client, bucket: str, key: str, path: Path, *, size: int, sha256: bytes) -> bool:
    body = storage.get_object(Bucket=bucket, Key=key)['Body']
    digest = hashlib.sha256()
    received = 0
    try:
        with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), 'wb') as target:
            while received <= size and (piece := body.read(_DOWNLOAD_PIECE_BYTES)):
                received += len(piece)
                digest.update(piece)
                target.write(piece)
    finally:
        body.close()
    return received == size and digest.digest() == sha256


def _check_evidence_marker(storage: S3Client, bucket: str, instance_id: str) -> None:
    response = storage.get_object(Bucket=bucket, Key=EVIDENCE_INSTANCE_MARKER)
    body = response['Body']
    try:
        raw_marker = body.read(4097)
    finally:
        body.close()
    if not 1 <= len(raw_marker) <= 4096:
        raise InvalidEvidenceBucketMarkerError
    if raw_marker.decode('utf-8') != instance_id:
        raise EvidenceBucketOwnerMismatchError


async def check_evidence_storage(storage: S3Client | None, bucket: str, instance_id: str) -> None:
    if storage is None:
        raise ValueError('Evidence storage client is unavailable')
    await asyncio.to_thread(_check_evidence_marker, storage, bucket, instance_id)


class EvidenceStorageCheck:
    def __init__(
        self, storage: S3Client | None, bucket: str, instance_id: str, *, clock: Callable[[], float] = monotonic
    ) -> None:
        self._target = (storage, bucket, instance_id)
        self._clock = clock
        self._passed_at: float | None = None
        self._shared: asyncio.Task[None] | None = None
        self._shared_order = 0
        self._failed_order = 0
        self._orders = count(1)
        self._recorded = 0

    async def __call__(self, *, fresh: bool = False) -> None:
        if fresh:
            await self._read(next(self._orders))
            return
        if self._passed_at is not None and self._clock() - self._passed_at < _REUSE_SECONDS:
            return
        # A shared read older than the latest failure is left to the callers already waiting for it.
        if self._shared is None or self._shared.done() or self._shared_order < self._failed_order:
            self._shared_order = next(self._orders)
            self._shared = asyncio.create_task(self._read(self._shared_order))
            # Every waiter may have left by the time the read fails.
            self._shared.add_done_callback(lambda task: task.cancelled() or task.exception())
        # A waiter that is cancelled or times out leaves the read running for the others.
        await asyncio.shield(self._shared)

    async def _read(self, order: int) -> None:
        passed = False
        try:
            await check_evidence_storage(*self._target)
            passed = True
        finally:
            if not passed:
                self._failed_order = max(self._failed_order, order)
            # A read that started earlier must not replace the result of a later one.
            if order > self._recorded:
                self._recorded = order
                self._passed_at = self._clock() if passed else None
