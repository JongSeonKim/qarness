import asyncio
import os

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import msgspec

from backend.app.release.service import checks
from backend.app.system.service import audit, installation
from backend.common.log import log
from backend.database.db import request_transaction
from backend.database.errors import DatabaseOperationError
from backend.utils.trace_id import get_request_trace_id

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.database import AsyncSession


@dataclass(frozen=True, slots=True)
class Rejection:
    kind: checks.RejectionKind
    request_id: UUID
    at: datetime


def instance_spool(root: Path, instance_id: str) -> Path:
    return root / sha256(instance_id.encode()).hexdigest()


def append_rejection(directory: Path, rejection: Rejection) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    event = directory / f'{rejection.request_id}.{rejection.kind}.json'
    with NamedTemporaryFile(dir=directory, prefix='.rejection-') as pending:
        pending.write(msgspec.json.encode(rejection))
        pending.flush()
        os.fsync(pending.fileno())
        try:
            os.link(pending.name, event)
        except FileExistsError:
            return
        for path in (directory, directory.parent, directory.parent.parent):
            descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)


async def report_rejection(directory: Path, kind: checks.RejectionKind) -> None:
    trace = get_request_trace_id()
    rejection = Rejection(kind, UUID(trace) if trace else uuid4(), datetime.now(UTC))
    try:
        await asyncio.to_thread(append_rejection, directory, rejection)
    except OSError:
        log.error('Isolation rejection journal write failed: {} {} {}', kind, rejection.request_id, rejection.at)


async def store_rejection(sessions: async_sessionmaker[AsyncSession], instance_id: str, rejection: Rejection) -> bool:
    async with request_transaction(sessions) as db:
        # Keep the ownership check and the paired inserts in the same transaction.
        if await installation.read_installation(db, lock=True) != instance_id:
            return False
        if await checks.record_rejection(db, kind=rejection.kind, request_id=rejection.request_id, at=rejection.at):
            audit.record_isolation_rejection(db, kind=rejection.kind, request_id=rejection.request_id, at=rejection.at)
    return True


async def replay_rejections(sessions: async_sessionmaker[AsyncSession], instance_id: str, directory: Path) -> None:
    for path in await asyncio.to_thread(lambda: sorted(directory.glob('*.json'))):
        try:
            rejection = msgspec.json.decode(await asyncio.to_thread(path.read_bytes), type=Rejection)
        except FileNotFoundError:
            continue
        except OSError, msgspec.DecodeError:
            log.error('Isolation rejection journal entry could not be read: {}', path.name)
            continue
        async with asyncio.timeout(3):
            if not await store_rejection(sessions, instance_id, rejection):
                return
        await asyncio.to_thread(path.unlink, missing_ok=True)


async def persist_rejections(sessions: async_sessionmaker[AsyncSession], instance_id: str, directory: Path) -> None:
    while True:
        try:
            await replay_rejections(sessions, instance_id, directory)
        except DatabaseOperationError, OSError, TimeoutError:
            log.warning('Isolation rejection journal will be retried')
        await asyncio.sleep(1)
