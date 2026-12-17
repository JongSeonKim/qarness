"""Provision the marker for the dedicated local or CI Compose evidence bucket."""

import asyncio

from botocore.exceptions import ClientError

from backend.core import installation
from backend.core.conf import settings


def provision() -> None:
    if (settings.INSTANCE_ID, settings.S3_ENDPOINT_URL) not in {
        ('qarness-web-local', 'http://seaweedfs:8333'),
        ('qarness-web-ci', 'http://127.0.0.1:59333'),
    }:
        raise RuntimeError('Only the dedicated Compose evidence bucket can be provisioned by this script')
    storage = installation.create_evidence_client(settings)
    if storage is None:
        raise RuntimeError('Compose evidence storage client is unavailable')
    try:
        try:
            storage.put_object(
                Bucket=settings.S3_BUCKET,
                Key=installation.EVIDENCE_INSTANCE_MARKER,
                Body=settings.INSTANCE_ID.encode(),
                IfNoneMatch='*',
            )
        except ClientError as exc:
            if exc.response.get('ResponseMetadata', {}).get('HTTPStatusCode') != 412:
                raise
        asyncio.run(installation.check_evidence_storage(storage, settings.S3_BUCKET, settings.INSTANCE_ID))
    finally:
        storage.close()


if __name__ == '__main__':
    provision()
