"""Temporary files of artifact uploads, kept outside PostgreSQL."""

import asyncio
import hashlib
import os
import tempfile
import threading

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid4

from backend.common.daemon_contract import (
    ARTIFACT_MAX_BYTES,
    UPLOAD_TEMP_IDLE_SECONDS,
    UPLOAD_TEMP_MAX_CONCURRENT,
    UPLOAD_TEMP_MAX_TOTAL_BYTES,
)

if TYPE_CHECKING:
    from datetime import datetime

    from backend.core.conf import Settings

type ArtifactKey = tuple[UUID, int, str]


@dataclass(slots=True)
class _Round:
    upload_id: str
    round_no: int
    path: Path
    declared: int
    received: int
    next_index: int
    last_at: datetime


class EvidenceUploads:
    """The server folder where unfinished artifact uploads wait, and what each round has received."""

    def __init__(
        self,
        root: Path,
        *,
        max_concurrent: int = UPLOAD_TEMP_MAX_CONCURRENT,
        max_total_bytes: int = UPLOAD_TEMP_MAX_TOTAL_BYTES,
        idle_seconds: int = UPLOAD_TEMP_IDLE_SECONDS,
        max_file_bytes: int = ARTIFACT_MAX_BYTES,
    ) -> None:
        self.root = root
        self._max_concurrent = max_concurrent
        self._max_total_bytes = max_total_bytes
        self._idle_seconds = idle_seconds
        self._max_file_bytes = max_file_bytes
        # A finish reads the entire file and may also decode it for inspection.
        self.finish_slot = asyncio.Semaphore(1)
        self._lock = threading.Lock()
        self._rounds: dict[ArtifactKey, _Round] = {}

    @classmethod
    def for_settings(cls, config: Settings) -> EvidenceUploads:
        name = hashlib.sha256(config.INSTANCE_ID.encode()).hexdigest()[:20]
        if os.environ.get('TEST_ENV') == 'true':
            name = f'{name}-{os.getpid()}'
        return cls(Path(tempfile.gettempdir()) / 'qarness-evidence-uploads' / name)

    def reset(self) -> None:
        """Empty the folder and forget every round, as a fresh server start does."""
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.root.chmod(0o700)
            for child in self.root.iterdir():
                if child.is_dir():
                    for item in child.iterdir():
                        item.unlink(missing_ok=True)
                    child.rmdir()
                else:
                    child.unlink(missing_ok=True)
            self._rounds.clear()

    def _evict_idle(self, now: datetime) -> None:
        idle = [
            (key, entry)
            for key, entry in self._rounds.items()
            if (now - entry.last_at).total_seconds() >= self._idle_seconds
        ]
        for key, entry in idle:
            self._drop(key, entry)

    def _drop(self, key: ArtifactKey, entry: _Round) -> None:
        entry.path.unlink(missing_ok=True)
        if self._rounds.get(key) is entry:
            del self._rounds[key]

    def begin(
        self,
        key: ArtifactKey,
        *,
        round_no: int,
        upload_id: str,
        declared: int,
        now: datetime,
    ) -> bool:
        """Open a fresh round for one artifact, replacing its previous round when there is room."""
        with self._lock:
            old = self._rounds.get(key)
            others = {item: entry for item, entry in self._rounds.items() if item != key}
            if not self._fits(others, declared):
                self._evict_idle(now)
                others = {item: entry for item, entry in self._rounds.items() if item != key}
                if not self._fits(others, declared):
                    return False
            if old is not None:
                self._drop(key, old)
            path = self.root / uuid4().hex
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600))
            self._rounds[key] = _Round(
                upload_id=upload_id,
                round_no=round_no,
                path=path,
                declared=declared,
                received=0,
                next_index=0,
                last_at=now,
            )
            return True

    @staticmethod
    def _declared_total(entries: dict[ArtifactKey, _Round]) -> int:
        return sum(entry.declared for entry in entries.values())

    def _fits(self, entries: dict[ArtifactKey, _Round], declared: int) -> bool:
        return (
            len(entries) + 1 <= self._max_concurrent
            and self._declared_total(entries) + declared <= self._max_total_bytes
        )

    @staticmethod
    def _matches(entry: _Round | None, *, round_no: int, upload_id: str) -> bool:
        return entry is not None and entry.round_no == round_no and entry.upload_id == upload_id

    def matches(self, key: ArtifactKey, *, round_no: int, upload_id: str) -> bool:
        with self._lock:
            return self._matches(self._rounds.get(key), round_no=round_no, upload_id=upload_id)

    def append(
        self,
        key: ArtifactKey,
        *,
        round_no: int,
        upload_id: str,
        index: int,
        data: bytes,
        now: datetime,
    ) -> Literal['ok', 'conflict']:
        with self._lock:
            entry = self._rounds.get(key)
            if not self._matches(entry, round_no=round_no, upload_id=upload_id):
                return 'conflict'
            assert entry is not None
            if index != entry.next_index or entry.received + len(data) > self._max_file_bytes:
                return 'conflict'
            with entry.path.open('ab') as stream:
                stream.write(data)
            entry.received += len(data)
            entry.next_index += 1
            entry.last_at = now
            return 'ok'

    def read(self, key: ArtifactKey, *, round_no: int, upload_id: str, now: datetime) -> bytes | None:
        with self._lock:
            entry = self._rounds.get(key)
            if not self._matches(entry, round_no=round_no, upload_id=upload_id):
                return None
            assert entry is not None
            entry.last_at = now
            return entry.path.read_bytes()

    def discard(self, key: ArtifactKey, *, round_no: int | None = None, upload_id: str | None = None) -> None:
        with self._lock:
            entry = self._rounds.get(key)
            if entry is None:
                return
            if round_no is not None and entry.round_no != round_no:
                return
            if upload_id is not None and entry.upload_id != upload_id:
                return
            self._drop(key, entry)
