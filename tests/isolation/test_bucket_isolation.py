"""앱 S3 신원이 다른 버킷(옛 스택을 흉내 낸 미끼 버킷)에 접근하지 못하는지 확인한다."""

from typing import Any

import boto3
import pytest

from botocore.config import Config
from botocore.exceptions import ClientError

from tests import stack

pytestmark = pytest.mark.isolation


def _client(identity: str) -> Any:
    return boto3.client(
        's3',
        endpoint_url=stack.S3_ENDPOINT,
        region_name='us-east-1',
        aws_access_key_id=f'{identity}-access',
        aws_secret_access_key=f'{identity}-secret',
        config=Config(s3={'addressing_style': 'path'}, retries={'max_attempts': 3}),
    )


def test_app_identity_is_confined_to_its_bucket() -> None:
    """앱 신원은 증거 버킷을 읽고 쓰지만, 미끼 버킷은 읽기·쓰기·목록이 거절되고 새 버킷도 만들 수 없다."""
    decoy = _client(stack.DECOY_IDENTITY)
    decoy.put_object(Bucket=stack.DECOY_BUCKET, Key='probe', Body=b'legacy')
    app = _client(stack.APP_IDENTITY)
    app.put_object(Bucket=stack.BUCKET, Key='isolation-probe', Body=b'ok')
    assert app.get_object(Bucket=stack.BUCKET, Key='isolation-probe')['Body'].read() == b'ok'

    denied = [
        lambda: app.put_object(Bucket=stack.DECOY_BUCKET, Key='probe', Body=b'x'),
        lambda: app.get_object(Bucket=stack.DECOY_BUCKET, Key='probe'),
        lambda: app.list_objects_v2(Bucket=stack.DECOY_BUCKET),
        lambda: app.create_bucket(Bucket='qarness-web-made-by-app'),
    ]
    for call in denied:
        with pytest.raises(ClientError) as raised:
            call()
        assert raised.value.response['Error']['Code'] in {'AccessDenied', '403'}
    assert decoy.get_object(Bucket=stack.DECOY_BUCKET, Key='probe')['Body'].read() == b'legacy'
