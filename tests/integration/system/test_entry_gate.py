from io import BytesIO
from typing import TYPE_CHECKING
from unittest.mock import Mock

import httpx
import pytest

from botocore.exceptions import ClientError

from backend.app.system.model import Instance
from backend.app.user.service.bootstrap import add_human
from backend.common.log import log
from backend.core import entry_gate, registrar
from backend.core import storage as evidence_storage
from tests.support.console_accounts import API, ORIGIN

if TYPE_CHECKING:
    from loguru import Message
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ('db_state', 'probe', 'status'),
    [
        ('instance_id_mismatch', 'not_checked', 503),
        ('own', 'marker_matches', 200),
        ('own', 'marker_missing', 503),
        ('own', 'marker_invalid', 503),
        ('own', 'marker_mismatch', 503),
        ('own', 'unreadable', 503),
        ('own', 'timeout', 503),
    ],
)
async def test_instance_and_bucket_entry_gate(
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    db_state: str,
    probe: str,
    status: int,
) -> None:
    """Observe the real gate and S3 marker reader, including the branch that skips the probe."""
    instance_id = registrar.settings.INSTANCE_ID
    async with isolated_db.begin() as db:
        await add_human(db, email='owner@example.org', hashed_password='fixture', role='admin')
    if db_state != 'own':
        async with isolated_db.begin() as db:
            (await db.get_one(Instance, True)).instance_id = 'foreign-fixture'
    storage = Mock()
    body = {
        'marker_matches': instance_id.encode(),
        'marker_invalid': b'\xff',
        'marker_mismatch': b'foreign-fixture',
    }.get(probe)
    if body is not None:
        storage.get_object.side_effect = lambda **_kw: {'Body': BytesIO(body)}
    elif probe in {'marker_missing', 'unreadable', 'timeout'}:
        storage.get_object.side_effect = {
            'marker_missing': ClientError({'Error': {'Code': 'NoSuchKey'}}, 'GetObject'),
            'unreadable': ClientError({'Error': {'Code': 'AccessDenied'}}, 'GetObject'),
            'timeout': TimeoutError(),
        }[probe]
    app = registrar.register_app(evidence_client=storage)
    monkeypatch.setattr(entry_gate, '_warnings', set())
    reasons: list[str] = []

    def capture(message: Message) -> None:
        if reason := message.record['extra'].get('reason'):
            reasons.append(reason)

    handler = log.add(capture, level='WARNING')
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            response = await client.get('/ready')
            assert response.status_code == status
            assert response.json()['state'] == ('ready' if status == 200 else 'unavailable')
            if status == 503:
                denied = await client.get(f'{API}/me')
                assert denied.status_code == 503 and denied.json()['code'] == 'UNAVAILABLE'
    finally:
        log.remove(handler)
    expected = 'database_instance' if db_state != 'own' else 'evidence_bucket'
    assert reasons == ([expected] if status == 503 else [])
    if probe == 'not_checked':
        storage.get_object.assert_not_called()
    else:
        assert storage.get_object.call_count == (1 if status == 200 else 2)
        assert storage.get_object.call_args.kwargs['Key'] == evidence_storage.EVIDENCE_INSTANCE_MARKER
