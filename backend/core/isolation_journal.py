import asyncio
import operator
import os
import struct
import zlib

from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from typing import TYPE_CHECKING, cast
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

import msgspec

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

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


def _load(path: Path) -> tuple[dict[int, tuple[int, Slot]], bool]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        descriptor = os.open(path, os.O_RDWR)
    with os.fdopen(descriptor, 'r+b') as file:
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


def _sync_slot(path: Path, index: int, generation: int, entry: Slot) -> None:
    payload = msgspec.msgpack.encode(entry)
    header = struct.pack('!QH', generation, len(payload))
    frame = _HEADER.pack(generation, len(payload), zlib.crc32(header + payload)) + payload
    if len(frame) > _FRAME_BYTES:
        raise ValueError('Isolation journal entry exceeds its slot')
    offset = (index * 2 + generation % 2) * _FRAME_BYTES
    with path.open('r+b', buffering=0) as file:
        if os.pwrite(file.fileno(), frame.ljust(_FRAME_BYTES, b'\0'), offset) != _FRAME_BYTES:
            raise OSError('Incomplete isolation journal write')
        os.fsync(file.fileno())


class Journal:
    """Fixed-size journal owned by one process. Publish slots only after fsync."""

    def __init__(self, path: Path, *, notify: Callable[[], None]) -> None:
        self.path = path
        self.notify = notify
        self.slots: dict[int, tuple[int, Slot]] = {}

    async def load(self) -> bool:
        self.slots, damaged = await asyncio.to_thread(_load, self.path)
        return damaged

    def get(self, index: int) -> Slot:
        return self.slots.get(index, (0, None))[1]

    async def put(self, index: int, entry: Slot) -> None:
        generation = self.slots.get(index, (0, None))[0] + 1
        await asyncio.to_thread(_sync_slot, self.path, index, generation, entry)
        self.slots[index] = generation, entry
        self.notify()

    def free_slot(self, section: range) -> int | None:
        return next((index for index in section if self.get(index) is None), None)
