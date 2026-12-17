import asyncio

from enum import StrEnum
from typing import TYPE_CHECKING

from boto3.session import Session
from botocore.config import Config

from backend.app.guide.service import has_guide_seed
from backend.app.system.service import has_admin_creation, has_baseline, read_installation
from backend.app.user.service import has_active_admin, has_humans, has_rbac_seed
from backend.core.conf import settings
from backend.database.db import async_db_session, begin_read_snapshot

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from mypy_boto3_s3 import S3Client

    from backend.app.release.service import checks
    from backend.core.conf import Settings
    from backend.database import AsyncSession


# Each worker checks immutable baseline data once for its configured database.
# A different bind or installation ID must pass its own checks.
_verified_baseline: tuple[object, str] | None = None


class EntryState(StrEnum):
    ADMIN_REQUIRED = 'admin_required'
    READY = 'ready'
    UNAVAILABLE = 'unavailable'


EVIDENCE_INSTANCE_MARKER = '.qarness/installation-id'


class EvidenceBucketOwnerMismatchError(Exception):
    """The bucket has a marker for another installation."""


async def database_state(db: AsyncSession, *, lock: bool = False) -> EntryState:
    if await read_installation(db, lock=lock) != settings.INSTANCE_ID:
        return EntryState.UNAVAILABLE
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


def create_evidence_client(config: Settings) -> S3Client | None:
    # Supply explicit credentials so startup never probes a local credential chain or instance metadata.
    key, secret = config.S3_ACCESS_KEY_ID, config.S3_SECRET_ACCESS_KEY
    if not key or not secret:
        return None
    return Session().client(
        's3',
        endpoint_url=config.S3_ENDPOINT_URL,
        region_name=config.S3_REGION,
        aws_access_key_id=key.get_secret_value(),
        aws_secret_access_key=secret.get_secret_value(),
        config=Config(connect_timeout=1, read_timeout=1, retries={'total_max_attempts': 1}),
    )


def _check_evidence_marker(storage: S3Client, bucket: str, instance_id: str) -> None:
    response = storage.get_object(Bucket=bucket, Key=EVIDENCE_INSTANCE_MARKER)
    body = response['Body']
    try:
        marker = body.read(4097).decode('utf-8')
    finally:
        body.close()
    if not marker or len(marker.encode()) > 4096:
        raise ValueError('Evidence installation marker is invalid')
    if marker != instance_id:
        raise EvidenceBucketOwnerMismatchError


async def check_evidence_storage(storage: S3Client | None, bucket: str, instance_id: str) -> None:
    if storage is None:
        raise ValueError('Evidence storage client is unavailable')
    await asyncio.to_thread(_check_evidence_marker, storage, bucket, instance_id)


async def read_entry_state(
    *,
    check_storage: Callable[[], Awaitable[None]],
    report: Callable[[checks.RejectionKind], Awaitable[None]] | None = None,
) -> EntryState:
    rejection: checks.RejectionKind | None = None
    try:
        async with asyncio.timeout(3):
            async with async_db_session() as db:
                # The account/admin/initialization checks must observe the same committed snapshot.
                await begin_read_snapshot(db)
                instance_id = await read_installation(db)
                if instance_id != settings.INSTANCE_ID:
                    state = EntryState.UNAVAILABLE
                    if instance_id is not None:
                        rejection = 'database_instance'
                else:
                    state = await _account_state(db, lock=False)
            if state != EntryState.UNAVAILABLE:
                await check_storage()
    except EvidenceBucketOwnerMismatchError:
        rejection = 'evidence_bucket'
        state = EntryState.UNAVAILABLE
    except Exception:
        # SDK and database failures can carry deployment details.
        return EntryState.UNAVAILABLE
    if rejection is not None and report is not None:
        await report(rejection)
    return state
