import asyncio

from enum import StrEnum
from typing import TYPE_CHECKING, Literal

from backend.app.guide.service import has_guide_seed
from backend.app.system.service import has_admin_creation, has_baseline
from backend.app.user.service import has_active_admin, has_humans, has_rbac_seed
from backend.common.log import log
from backend.core.conf import settings
from backend.core.instance import instance_mismatch
from backend.core.storage import evidence_failure_reason
from backend.database.db import async_db_session, begin_read_snapshot

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from backend.database import AsyncSession


# Each worker checks immutable baseline data once for its configured database.
# A different bind or instance ID must pass its own checks.
_verified_baseline: tuple[object, str] | None = None


type IsolationResource = Literal['database', 'evidence_bucket']

_warned_resources: set[IsolationResource] = set()


def _warn_once(resource: IsolationResource, reason: str) -> None:
    if resource not in _warned_resources:
        _warned_resources.add(resource)
        log.bind(event='instance_isolation_failed', resource=resource, reason=reason).warning(
            'instance_isolation_failed resource={} reason={}', resource, reason
        )


class EntryState(StrEnum):
    ADMIN_REQUIRED = 'admin_required'
    READY = 'ready'
    UNAVAILABLE = 'unavailable'


async def database_state(db: AsyncSession, *, lock: bool = False) -> EntryState:
    if reason := await instance_mismatch(db, lock=lock):
        _warn_once('database', reason)
        return EntryState.UNAVAILABLE
    _warned_resources.discard('database')
    return await _account_state(db, lock=lock)


async def _account_state(db: AsyncSession, *, lock: bool) -> EntryState:
    global _verified_baseline
    baseline = (db.bind, settings.INSTANCE_ID)
    if lock or baseline != _verified_baseline:
        if not (await has_baseline(db) and await has_rbac_seed(db) and await has_guide_seed(db)):
            return EntryState.UNAVAILABLE
        if not lock:
            _verified_baseline = baseline
    if await has_active_admin(db):
        return EntryState.READY
    if await has_humans(db) or await has_admin_creation(db):
        return EntryState.UNAVAILABLE
    return EntryState.ADMIN_REQUIRED


async def read_entry_state(*, check_storage: Callable[[], Awaitable[None]]) -> EntryState:
    checking_bucket = False
    try:
        async with asyncio.timeout(3):
            async with async_db_session() as db:
                await begin_read_snapshot(db)
                state = await database_state(db)
            if state != EntryState.UNAVAILABLE:
                checking_bucket = True
                await check_storage()
                _warned_resources.discard('evidence_bucket')
    except Exception as exc:
        if checking_bucket:
            _warn_once('evidence_bucket', evidence_failure_reason(exc))
        return EntryState.UNAVAILABLE
    return state
