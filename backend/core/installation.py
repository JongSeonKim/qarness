import asyncio

from enum import StrEnum
from functools import cache
from typing import TYPE_CHECKING

from boto3.session import Session
from botocore.config import Config
from sqlalchemy import text

from backend.app.guide.service import has_guide_seed
from backend.app.system.service import has_admin_creation, has_baseline, read_installation
from backend.app.user.service import has_active_admin, has_humans, has_rbac_seed
from backend.core.conf import settings
from backend.database.db import async_db_session

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client
    from sqlalchemy.ext.asyncio import AsyncSession


# Each worker checks immutable baseline data once for its configured database.
# A different bind or installation ID must pass its own checks.
_verified_baseline: tuple[object, str] | None = None


class EntryState(StrEnum):
    ADMIN_REQUIRED = 'admin_required'
    READY = 'ready'
    UNAVAILABLE = 'unavailable'


async def database_state(db: AsyncSession, *, lock: bool = False) -> EntryState:
    if await read_installation(db, lock=lock) != settings.INSTANCE_ID:
        return EntryState.UNAVAILABLE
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


@cache
def evidence_client() -> S3Client:
    # Supply explicit credentials so startup never probes a local credential chain or instance metadata.
    key, secret = settings.S3_ACCESS_KEY_ID, settings.S3_SECRET_ACCESS_KEY
    if not key or not secret:
        raise ValueError('Evidence storage credentials are required')
    return Session().client(
        's3',
        endpoint_url=settings.S3_ENDPOINT_URL,
        region_name=settings.S3_REGION,
        aws_access_key_id=key.get_secret_value(),
        aws_secret_access_key=secret.get_secret_value(),
        config=Config(connect_timeout=1, read_timeout=1, retries={'total_max_attempts': 1}),
    )


async def read_entry_state() -> EntryState:
    try:
        async with asyncio.timeout(3):
            async with async_db_session() as db:
                # The account/admin/initialization checks must observe the same committed snapshot.
                await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                state = await database_state(db)
            if state != EntryState.UNAVAILABLE:
                storage = evidence_client()
                await asyncio.to_thread(storage.head_bucket, Bucket=settings.S3_BUCKET)
    except Exception:
        # SDK and database failures can carry deployment details.
        return EntryState.UNAVAILABLE
    else:
        return state
