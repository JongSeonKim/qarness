import asyncio

from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import yaml

from sqlalchemy import select

from backend.app.system.model import Audit
from backend.app.system.service import install_guide
from backend.core import registrar
from backend.core.install_guide import record_deployment
from backend.database.errors import DatabaseOperationError
from tests.support.console_accounts import ORIGIN

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration
_CASES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'e05_install_guide.yaml').read_text(encoding='utf-8')
)


@pytest.mark.parametrize(('actor', 'previous', 'current', 'expected'), _CASES['install_guide_changes'])
async def test_install_guide_changes(
    tmp_path: Path,
    isolated_db: async_sessionmaker[AsyncSession],
    actor: str,
    previous: str | None,
    current: str | None,
    expected: str,
) -> None:
    """Deduplicate the deployment journal and accept URL changes only from the deployment setting."""
    if actor != 'deployment_admin':
        app = registrar.register_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            result = await client.post('/settings/help', json={'installGuideUrl': current})
        assert result.status_code in (404, 405)
        return

    path = tmp_path / 'deployments.jsonl'
    point = datetime.now(UTC)
    record = partial(record_deployment, path, instance_id='fixture', at=point, operator='Fixture owner')
    initial = record(install_guide.parse_install_guide(previous))
    changed = record(install_guide.parse_install_guide(current))
    assert record(install_guide.parse_install_guide(current)) == changed
    if expected == 'unchanged':
        assert initial == changed
    else:
        assert len(changed) == len(initial) + 1
        assert changed[-1].outcome == expected
    if current:
        assert current not in path.read_text()
    if previous:
        assert previous not in path.read_text()

    async with isolated_db.begin() as db:
        for deployment in [*changed, *changed]:
            await install_guide.import_deployment(db, deployment)
    async with isolated_db() as db:
        rows = list(await db.scalars(select(Audit).where(Audit.event == 'install_guide_url_changed')))
    assert {row.request_id for row in rows} == {entry.request_id for entry in changed}
    assert all(row.actor_id is None and row.details == {} for row in rows)


async def test_install_guide_audit_retries_without_scheduling_help(
    tmp_path: Path,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep the original deployment request for replay and serve public help during database recovery."""
    document = tmp_path / 'help.html'
    document.write_text('<article><!-- INSTALL_GUIDE_LINK --></article>')
    monkeypatch.setattr(registrar.settings, 'INSTALL_GUIDE_URL', 'https://install.example.org/download')
    monkeypatch.setattr(registrar.settings, 'FRONTEND_DIST_DIR', tmp_path)
    journal = tmp_path / 'changes.jsonl'
    monkeypatch.setattr(registrar.settings, 'INSTALL_GUIDE_AUDIT_FILE', journal)
    monkeypatch.setattr(registrar.settings, 'INSTALL_GUIDE_CHANGE_ID', uuid4())
    app = registrar.register_app()
    import_deployment = install_guide.import_deployment
    attempted = asyncio.Event()

    def unavailable(*_args: object) -> None:
        attempted.set()
        raise DatabaseOperationError

    replay = AsyncMock(side_effect=unavailable)
    monkeypatch.setattr(install_guide, 'import_deployment', replay)
    async with app.router.lifespan_context(app):
        async with asyncio.timeout(3):
            await attempted.wait()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            result = await client.get('/settings/help')
            assert result.status_code == 200
            assert 'https://install.example.org/download' in result.text

    monkeypatch.setattr(install_guide, 'import_deployment', import_deployment)
    await registrar.guide_assets.sync_deployments(
        isolated_db,
        journal,
        app.state.install_guide,
        instance_id=registrar.settings.INSTANCE_ID,
        operator=None,
        request_id=registrar.settings.INSTALL_GUIDE_CHANGE_ID,
    )
    async with isolated_db() as db:
        row = (await db.scalars(select(Audit).where(Audit.event == 'install_guide_url_changed'))).one()
        assert row.request_id == registrar.settings.INSTALL_GUIDE_CHANGE_ID
