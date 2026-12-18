from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import httpx
import pytest
import yaml

from backend.core import registrar

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

pytestmark = pytest.mark.api

_CASES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'install_guide.yaml').read_text(encoding='utf-8')
)


@pytest.mark.parametrize(('value', 'link'), _CASES['install_guide_urls'])
async def test_public_install_guide_vectors(
    fresh_http_app: Callable[[], FastAPI],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    value: str | None,
    link: str | None,
) -> None:
    """Serve a static link only for a valid deployment address and never consult installation state."""
    (tmp_path / 'help.html').write_text('<article><!-- INSTALL_GUIDE_LINK --></article>')
    monkeypatch.setattr(registrar.settings, 'FRONTEND_DIST_DIR', tmp_path)
    monkeypatch.setattr(registrar.settings, 'INSTALL_GUIDE_URL', value)
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    gate = AsyncMock(side_effect=AssertionError('unexpected installation lookup'))
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', gate)
    app = fresh_http_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        public = await client.get('/settings/help')
        altered = await client.get(
            '/settings/help?installGuideUrl=https://other.example.org',
            headers={'Host': 'other.example.org', 'Cookie': 'arbitrary=fixture'},
        )
        head = await client.head('/settings/help')

    assert public.status_code == altered.status_code == head.status_code == 200
    assert public.content == altered.content
    assert head.content == b''
    assert head.headers['cache-control'] == 'no-store'
    assert 'set-cookie' not in altered.headers
    if link is not None:
        assert f'href="{link}"' in public.text
        assert 'rel="noopener noreferrer"' in public.text
        assert f'({link.split("/")[2].split(":")[0]})' in public.text
    else:
        assert 'href=' not in public.text
        assert '관리자에게 설치 안내 주소를 문의하세요.' in public.text
    gate.assert_not_awaited()


@pytest.mark.parametrize(
    'host', ['mirror.internal', 'mirror.local', 'mirror.localhost', 'mirror.home.arpa', 'HOME.ARPA']
)
def test_installation_address_rejects_private_domains(host: str) -> None:
    """Keep private DNS suffixes out of public installation links."""
    assert registrar.install_guide.parse_install_guide(f'https://{host}/download').rejected
