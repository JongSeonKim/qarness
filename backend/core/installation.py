import asyncio

from enum import StrEnum
from typing import TYPE_CHECKING

import boto3

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.guide.service import has_guide_seed
from backend.app.system.service import has_admin_creation, has_baseline, read_installation
from backend.app.user.service import has_active_admin, has_humans, has_rbac_seed
from backend.core.conf import settings
from backend.database.db import async_db_session

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class EntryState(StrEnum):
    ADMIN_REQUIRED = 'admin_required'
    READY = 'ready'
    UNAVAILABLE = 'unavailable'


async def database_state(db: AsyncSession, *, lock: bool = False) -> EntryState:
    if await read_installation(db, lock=lock) != settings.INSTANCE_ID:
        return EntryState.UNAVAILABLE
    if not (await has_baseline(db) and await has_rbac_seed(db) and await has_guide_seed(db)):
        return EntryState.UNAVAILABLE
    if await has_active_admin(db):
        return EntryState.READY
    if await has_humans(db) or await has_admin_creation(db):
        return EntryState.UNAVAILABLE
    return EntryState.ADMIN_REQUIRED


def check_evidence_bucket() -> None:
    # Supply explicit credentials so startup never probes a local credential chain or instance metadata.
    key, secret = settings.S3_ACCESS_KEY_ID, settings.S3_SECRET_ACCESS_KEY
    if not key or not secret:
        raise ValueError('Evidence storage credentials are required')
    storage = boto3.client(
        's3',
        endpoint_url=settings.S3_ENDPOINT_URL,
        region_name=settings.S3_REGION,
        aws_access_key_id=key.get_secret_value(),
        aws_secret_access_key=secret.get_secret_value(),
        config=Config(connect_timeout=1, read_timeout=1, retries={'total_max_attempts': 1}),
    )
    try:
        storage.head_bucket(Bucket=settings.S3_BUCKET)
    finally:
        storage.close()


async def read_entry_state() -> EntryState:
    try:
        async with asyncio.timeout(3), async_db_session() as db:
            # The account/admin/initialization checks must observe the same committed snapshot.
            await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
            state = await database_state(db)
        if state != EntryState.UNAVAILABLE:
            await asyncio.to_thread(check_evidence_bucket)
    except OSError, SQLAlchemyError, BotoCoreError, ClientError, ValueError:
        return EntryState.UNAVAILABLE
    else:
        return state
