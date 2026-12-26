import asyncio
import hashlib
import os
import tempfile

from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from backend.common.daemon_contract import (
    EVIDENCE_CHUNK_BYTES,
    READ_TEMP_IDLE_SECONDS,
    READ_TEMP_MAX_CONCURRENT,
    READ_TEMP_MAX_TOTAL_BYTES,
)
from backend.common.log import log
from backend.core import storage
from backend.utils.concurrency import run_to_completion

if TYPE_CHECKING:
    from collections.abc import Callable
    from uuid import UUID

    from mypy_boto3_s3 import S3Client

    from backend.core.conf import Settings

type ReadFailure = Literal['temp_full', 'storage_failed', 'object_differs']

_SWEEP_SECONDS = 30


@dataclass(frozen=True, slots=True)
class Original:
    key: UUID
    object_key: str
    size: int
    sha256: bytes


@dataclass(frozen=True, slots=True)
class Chunk:
    data: bytes
    waited_for_storage: bool


@dataclass(slots=True)
class _File:
    path: Path
    size: int
    last_at: float
    download: asyncio.Task[ReadFailure | None]


class EvidenceReads:
    # Only the event loop changes the bookkeeping, so it needs no lock. The download thread only writes its file.

    def __init__(
        self,
        root: Path,
        *,
        max_concurrent: int = READ_TEMP_MAX_CONCURRENT,
        max_total_bytes: int = READ_TEMP_MAX_TOTAL_BYTES,
        idle_seconds: int = READ_TEMP_IDLE_SECONDS,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.root = root
        self._max_concurrent = max_concurrent
        self._max_total_bytes = max_total_bytes
        self._idle_seconds = idle_seconds
        self._clock = clock
        self._files: dict[UUID, _File] = {}

    @classmethod
    def for_settings(cls, config: Settings) -> EvidenceReads:
        name = hashlib.sha256(config.INSTANCE_ID.encode()).hexdigest()[:20]
        if os.environ.get('TEST_ENV') == 'true':
            name = f'{name}-{os.getpid()}'
        return cls(Path(tempfile.gettempdir()) / 'qarness-evidence-reads' / name)

    def reset(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(0o700)
        for item in self.root.iterdir():
            item.unlink(missing_ok=True)
        self._files.clear()

    def evict_idle(self) -> None:
        now = self._clock()
        for key, entry in list(self._files.items()):
            if entry.download.done() and now - entry.last_at >= self._idle_seconds:
                self._forget(key, entry.path)

    async def sweep_periodically(self) -> None:
        while True:
            await asyncio.sleep(_SWEEP_SECONDS)
            self.evict_idle()

    async def aclose(self) -> None:
        await asyncio.gather(*(entry.download for entry in self._files.values()), return_exceptions=True)
        self.reset()

    async def chunk(
        self, original: Original, index: int, *, client: S3Client | None, bucket: str
    ) -> Chunk | ReadFailure:
        waited = False
        while True:
            self.evict_idle()
            entry = self._files.get(original.key)
            if entry is None:
                if not self._fits(original.size):
                    return 'temp_full'
                if client is None:
                    return 'storage_failed'
                path = self.root / uuid4().hex
                download = asyncio.create_task(self._download(original, path, client=client, bucket=bucket))
                entry = self._files[original.key] = _File(path, original.size, self._clock(), download)
            entry.last_at = self._clock()
            waited = waited or not entry.download.done()
            # A cancelled waiter must not stop the download the others are sharing.
            if failure := await asyncio.shield(entry.download):
                return failure
            try:
                with entry.path.open('rb') as stream:
                    stream.seek(index * EVIDENCE_CHUNK_BYTES)
                    return Chunk(stream.read(EVIDENCE_CHUNK_BYTES), waited)
            except FileNotFoundError:
                self._forget(original.key, entry.path)

    def _fits(self, size: int) -> bool:
        return (
            len(self._files) < self._max_concurrent
            and sum(entry.size for entry in self._files.values()) + size <= self._max_total_bytes
        )

    def _forget(self, key: UUID, path: Path) -> None:
        path.unlink(missing_ok=True)
        if (entry := self._files.get(key)) is not None and entry.path == path:
            del self._files[key]

    async def _download(self, original: Original, path: Path, *, client: S3Client, bucket: str) -> ReadFailure | None:
        kept = False
        try:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            # Cleanup must not run while the thread can still write the file.
            matched = await run_to_completion(
                asyncio.to_thread(
                    storage.download_object,
                    client,
                    bucket,
                    original.object_key,
                    path,
                    size=original.size,
                    sha256=original.sha256,
                )
            )
            if not matched:
                log.warning('A registered evidence object did not match its stored length or digest')
                return 'object_differs'
        except Exception as exc:
            log.warning('Could not download a registered evidence object ({})', type(exc).__name__)
            return 'object_differs' if storage.is_missing_object(exc) else 'storage_failed'
        else:
            kept = True
            return None
        finally:
            if not kept:
                self._forget(original.key, path)
