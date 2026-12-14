"""증거 버킷(S3 호환 SeaweedFS) 연결."""

import asyncio

from typing import TYPE_CHECKING, Any

import boto3

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

if TYPE_CHECKING:
    from backend.core.conf import Settings


class ObjectStore:
    """설정의 버킷 하나만 쓴다. 앱 신원은 이 버킷에만 권한이 있다."""

    def __init__(self, settings: Settings) -> None:
        self.bucket = settings.S3_BUCKET
        self._client: Any = boto3.client(
            's3',
            endpoint_url=settings.S3_ENDPOINT_URL,
            region_name=settings.S3_REGION,
            aws_access_key_id=settings.s3_access_key_id.get_secret_value(),
            aws_secret_access_key=settings.s3_secret_access_key.get_secret_value(),
            config=Config(
                s3={'addressing_style': 'path'},
                retries={'max_attempts': 1, 'mode': 'standard'},
                connect_timeout=2,
                read_timeout=3,
            ),
        )

    async def bucket_reachable(self) -> bool:
        """버킷 HEAD가 성공하는지. 버킷이 없거나 권한이 없거나 연결할 수 없으면 False다."""
        try:
            await asyncio.to_thread(self._client.head_bucket, Bucket=self.bucket)
        except BotoCoreError, ClientError:
            return False
        return True

    def close(self) -> None:
        self._client.close()
