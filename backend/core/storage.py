import asyncio

from typing import TYPE_CHECKING

from boto3.session import Session
from botocore.config import Config

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

    from backend.core.conf import Settings


EVIDENCE_INSTANCE_MARKER = '.qarness/installation-id'


class EvidenceBucketOwnerMismatchError(Exception):
    """The bucket has a marker for another installation."""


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
