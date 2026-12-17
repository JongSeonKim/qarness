"""Provision the marker for the dedicated local or CI Compose evidence bucket."""

import asyncio

from botocore.exceptions import ClientError

from backend.core import storage
from backend.core.conf import settings


def provision() -> None:
    if (settings.INSTANCE_ID, settings.S3_ENDPOINT_URL) not in {
        ('qarness-web-local', 'http://seaweedfs:8333'),
        ('qarness-web-ci', 'http://127.0.0.1:59333'),
    }:
        raise RuntimeError('Only the dedicated Compose evidence bucket can be provisioned by this script')
    client = storage.create_evidence_client(settings)
    if client is None:
        raise RuntimeError('Compose evidence storage client is unavailable')
    try:
        try:
            client.put_object(
                Bucket=settings.S3_BUCKET,
                Key=storage.EVIDENCE_INSTANCE_MARKER,
                Body=settings.INSTANCE_ID.encode(),
                IfNoneMatch='*',
            )
        except ClientError as exc:
            if exc.response.get('ResponseMetadata', {}).get('HTTPStatusCode') != 412:
                raise
        asyncio.run(storage.check_evidence_storage(client, settings.S3_BUCKET, settings.INSTANCE_ID))
    finally:
        client.close()


if __name__ == '__main__':
    provision()
