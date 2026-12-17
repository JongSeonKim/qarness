import asyncio

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from backend.app.release.service import checks
from backend.app.system.service import audit, installation
from backend.database.db import request_transaction
from backend.database.errors import DatabaseOperationError
from backend.utils.trace_id import get_request_trace_id

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.database import AsyncSession


@dataclass(frozen=True, slots=True)
class Rejection:
    kind: checks.RejectionKind
    request_id: UUID
    at: datetime


def enqueue_rejection(queue: asyncio.Queue[Rejection], kind: checks.RejectionKind) -> None:
    trace = get_request_trace_id()
    try:
        queue.put_nowait(Rejection(kind, UUID(trace) if trace else uuid4(), datetime.now(UTC)))
    except asyncio.QueueFull:
        # Refusing credentials and wrong resources must not wait for audit I/O.
        pass


async def store_rejection(sessions: async_sessionmaker[AsyncSession], instance_id: str, rejection: Rejection) -> bool:
    async with request_transaction(sessions) as db:
        if await installation.read_installation(db) != instance_id:
            return False
        if await checks.record_rejection(db, kind=rejection.kind, request_id=rejection.request_id, at=rejection.at):
            audit.record_isolation_rejection(db, kind=rejection.kind, request_id=rejection.request_id, at=rejection.at)
    return True


async def persist_rejections(
    sessions: async_sessionmaker[AsyncSession], instance_id: str, queue: asyncio.Queue[Rejection]
) -> None:
    while True:
        rejection = await queue.get()
        try:
            while True:
                try:
                    stored = await store_rejection(sessions, instance_id, rejection)
                except DatabaseOperationError, OSError:
                    stored = False
                if stored:
                    break
                await asyncio.sleep(5)
        finally:
            queue.task_done()
