import asyncio

from enum import StrEnum
from typing import TYPE_CHECKING

from backend.app.guide.service import has_guide_seed
from backend.app.system.service import has_admin_creation, has_baseline
from backend.app.user.service import has_active_admin, has_humans, has_rbac_seed
from backend.common.log import log
from backend.core.conf import settings
from backend.core.instance import matches_instance
from backend.database.db import async_db_session, begin_read_snapshot

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from backend.database import AsyncSession


# Each worker checks immutable baseline data once for its configured database.
# A different bind or installation ID must pass its own checks.
_verified_baseline: tuple[object, str] | None = None


_warnings: set[str] = set()


def _warn_once(reason: str) -> None:
    if reason not in _warnings:
        _warnings.add(reason)
        log.bind(reason=reason).warning('Entry blocked by instance verification: {}', reason)


class EntryState(StrEnum):
    ADMIN_REQUIRED = 'admin_required'
    READY = 'ready'
    UNAVAILABLE = 'unavailable'


async def database_state(db: AsyncSession, *, lock: bool = False) -> EntryState:
    if not await matches_instance(db, lock=lock):
        _warn_once('database_instance')
        return EntryState.UNAVAILABLE
    _warnings.discard('database_instance')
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
                _warnings.discard('evidence_bucket')
    except Exception:
        if checking_bucket:
            _warn_once('evidence_bucket')
        return EntryState.UNAVAILABLE
    return state
