import asyncio
import fcntl
import operator
import os
import struct
import zlib

from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from typing import TYPE_CHECKING, cast
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

import msgspec

from backend.utils.concurrency import run_to_completion

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import BinaryIO

FILE_BYTES = 2 * 1024 * 1024
WINDOW_LIMIT = 1440
WINDOW_SECONDS = 60
CHECKPOINT = 0
OPEN_GAP = 1
WINDOWS = range(2, 2 + WINDOW_LIMIT)
GAPS = range(WINDOWS.stop, WINDOWS.stop + WINDOW_LIMIT)
_FRAME_BYTES = 256
_HEADER = struct.Struct('!QHI')


class Window(msgspec.Struct, frozen=True, array_like=True):
    start: int
    at: datetime
    request_id: UUID
    repeats: int | None = None


class Gap(msgspec.Struct, frozen=True, array_like=True):
    start: int
    at: datetime
    request_id: UUID
    end: int | None = None


class Checkpoint(msgspec.Struct, frozen=True, array_like=True):
    observed_from: int
    verified_until: int
    dirty: bool
    unverified: tuple[tuple[int, int], ...] = ()


type Slot = Window | Gap | Checkpoint | None


def _decode(frame: bytes, index: int) -> tuple[int, Slot] | None:
    generation, length, checksum = _HEADER.unpack_from(frame)
    payload = frame[_HEADER.size : _HEADER.size + length]
    if length == 0 or length > _FRAME_BYTES - _HEADER.size or zlib.crc32(frame[:10] + payload) != checksum:
        return None
    kind = Checkpoint if index == CHECKPOINT else Window if index in WINDOWS else Gap
    try:
        return generation, cast('Slot', msgspec.msgpack.decode(payload, type=kind | None))
    except msgspec.DecodeError:
        return None


class JournalLockedError(RuntimeError):
    """A different process already owns the journal."""


def _open_locked(path: Path) -> BinaryIO:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise JournalLockedError('Isolation journal is already locked by another controller process') from None
        return os.fdopen(descriptor, 'r+b')
    except BaseException:
        os.close(descriptor)
        raise


def _load(file: BinaryIO, path: Path) -> tuple[dict[int, tuple[int, Slot]], bool]:
    size = os.fstat(file.fileno()).st_size
    if size > FILE_BYTES:
        raise OSError('Isolation journal exceeds its fixed size')
    if size < FILE_BYTES:
        file.seek(size)
        file.write(bytes(FILE_BYTES - size))
        file.flush()
        os.fsync(file.fileno())
        for directory in (path.parent, path.parent.parent, path.parent.parent.parent):
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    file.seek(0)
    data = file.read(FILE_BYTES)

    result: dict[int, tuple[int, Slot]] = {}
    damaged = False
    for index in range(GAPS.stop):
        offset = index * 2 * _FRAME_BYTES
        pair = data[offset : offset + 2 * _FRAME_BYTES]
        if not any(pair):
            continue
        candidates = [
            decoded
            for start in (0, _FRAME_BYTES)
            if (decoded := _decode(pair[start : start + _FRAME_BYTES], index)) is not None
        ]
        if candidates:
            result[index] = max(candidates, key=operator.itemgetter(0))
        # A torn newer frame may leave an older valid frame. Coverage must stay conservative.
        for start in (0, _FRAME_BYTES):
            frame = pair[start : start + _FRAME_BYTES]
            if any(frame) and _decode(frame, index) is None:
                damaged = True
    return result, damaged


def _sync_slot(file: BinaryIO, index: int, generation: int, entry: Slot) -> None:
    payload = msgspec.msgpack.encode(entry)
    header = struct.pack('!QH', generation, len(payload))
    frame = _HEADER.pack(generation, len(payload), zlib.crc32(header + payload)) + payload
    if len(frame) > _FRAME_BYTES:
        raise ValueError('Isolation journal entry exceeds its slot')
    offset = (index * 2 + generation % 2) * _FRAME_BYTES
    if os.pwrite(file.fileno(), frame.ljust(_FRAME_BYTES, b'\0'), offset) != _FRAME_BYTES:
        raise OSError('Incomplete isolation journal write')
    os.fsync(file.fileno())


class Journal:
    """Fixed-size journal owned by one process. Publish slots only after fsync."""

    def __init__(self, path: Path, *, notify: Callable[[], None]) -> None:
        self.path = path
        self.notify = notify
        self.slots: dict[int, tuple[int, Slot]] = {}
        self._file: BinaryIO | None = None
        self._sync: asyncio.Future[None] | None = None

    async def load(self) -> bool:
        if self._file is None:
            self._file = await run_to_completion(
                asyncio.to_thread(_open_locked, self.path), on_cancelled=lambda file: file.close()
            )
        self.slots, damaged = await run_to_completion(asyncio.to_thread(_load, self._file, self.path))
        return damaged

    def close(self) -> None:
        file, self._file = self._file, None
        if file is None:
            return
        if self._sync is not None and not self._sync.done():
            # A shutdown timeout leaves the lock with an fsync that is still running.
            def close_after_sync(sync: asyncio.Future[None]) -> None:
                file.close()
                if not sync.cancelled():
                    sync.exception()

            self._sync.add_done_callback(close_after_sync)
        else:
            file.close()

    def get(self, index: int) -> Slot:
        return self.slots.get(index, (0, None))[1]

    async def put(self, index: int, entry: Slot) -> None:
        generation = self.slots.get(index, (0, None))[0] + 1
        assert self._file is not None
        self._sync = asyncio.get_running_loop().run_in_executor(None, _sync_slot, self._file, index, generation, entry)
        await asyncio.shield(self._sync)
        self.slots[index] = generation, entry
        self.notify()

    def free_slot(self, section: range) -> int | None:
        return next((index for index in section if self.get(index) is None), None)
