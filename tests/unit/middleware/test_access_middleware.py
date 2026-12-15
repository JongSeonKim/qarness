from unittest.mock import Mock

import httpx
import pytest

from backend.core import registrar
from backend.middleware import access_middleware

pytestmark = pytest.mark.unit


async def test_access_log_records_only_the_request_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep query strings out of access records for existing and unknown paths."""
    debug = Mock()
    monkeypatch.setattr(access_middleware.log, 'debug', debug)
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=registrar.register_app()), base_url='http://test'
    ) as client:
        await client.get('/health', params={'query': 'term-search'})
        await client.get('/unknown', params={'query': 'term-other'})

    logged = repr(debug.call_args_list)
    assert '/health' in logged
    assert '/unknown' in logged
    assert 'term-' not in logged
    assert '?' not in logged
