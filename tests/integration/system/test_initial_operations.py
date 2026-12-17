import asyncio
import secrets

from datetime import UTC, datetime
from functools import partial
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
import yaml

from botocore.exceptions import ClientError, EndpointConnectionError
from sqlalchemy import func, select

from backend.app.release.model import ReleaseCheck
from backend.app.system.model import Audit, Installation
from backend.app.system.service import install_guide
from backend.app.user.service.bootstrap import add_human
from backend.core import isolation_checks, registrar
from backend.core.install_guide import record_deployment
from backend.database.errors import DatabaseOperationError
from tests.support.catalog_contract import CASES as CATALOG_CASES
from tests.support.console_accounts import API, ORIGIN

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


async def test_isolation_rejections_record_only_kinds(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Record the existing 401 boundaries without persisting synthetic cookie or key material."""
    async with isolated_db.begin() as db:
        await add_human(db, email='isolation@example.org', hashed_password='fixture', role='admin')
    app = registrar.register_app()
    value = secrets.token_urlsafe(21)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        cookie = await client.get(f'{API}/me', headers={'Cookie': f'qarness_access={value}'})
        author = await client.post('/api/v1/author/tools/guide_get', headers={'Authorization': f'Bearer {value}'})
        assert cookie.status_code == author.status_code == 401
    # A fresh application replays events produced without a running worker.
    restored = registrar.register_app()
    await isolation_checks.replay_rejections(
        isolated_db, registrar.settings.INSTANCE_ID, restored.state.isolation_spool
    )
    async with isolated_db() as db:
        checks = list(await db.scalars(select(ReleaseCheck)))
        rows = list(await db.scalars(select(Audit).where(Audit.event == 'stack_isolation_rejected')))
        assert {(item.kind, item.request_id) for item in checks} == {
            ('legacy_cookie', UUID(cookie.headers['x-request-id'])),
            ('author_credential', UUID(author.headers['x-request-id'])),
        }
        assert {item.request_id for item in rows} == {item.request_id for item in checks}
        assert all(item.details == {} and value not in (item.reason_code or '') for item in rows)


_ISOLATION_CASES = CATALOG_CASES['isolation_rejections']


@pytest.mark.parametrize('index', range(len(_ISOLATION_CASES)))
async def test_isolation_rejection_vectors(index: int, isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Replay each vector prefix so duplicates and kinds on one request are visible."""
    instance_id = registrar.settings.INSTANCE_ID
    for request_id, kind, own_database, _expected in _ISOLATION_CASES[: index + 1]:
        async with isolated_db.begin() as db:
            (await db.get_one(Installation, True)).instance_id = instance_id if own_database else 'foreign-ci-fixture'
        rejection = isolation_checks.Rejection(kind, UUID(request_id), datetime.now(UTC))
        assert await isolation_checks.store_rejection(isolated_db, instance_id, rejection) is own_database
    expected = _ISOLATION_CASES[index][3]
    async with isolated_db() as db:
        checks = await db.scalars(select(ReleaseCheck))
        rows = await db.scalars(select(Audit).where(Audit.event == 'stack_isolation_rejected'))
        assert {(check.request_id, check.kind.upper()) for check in checks} == {
            (row.request_id, row.reason_code) for row in rows
        }
        assert await db.scalar(select(func.count()).select_from(ReleaseCheck)) == expected
        assert await db.scalar(select(func.count()).select_from(Audit)) == expected


@pytest.mark.parametrize('state', ['owned', 'foreign', 'timeout', 'network', 'denied', 'missing'])
async def test_only_confirmed_evidence_mismatch_is_recorded(
    isolated_db: async_sessionmaker[AsyncSession], state: str
) -> None:
    """Fail readiness on probe errors and persist only a confirmed foreign marker."""
    storage = Mock()
    if state in {'owned', 'foreign'}:
        marker = registrar.settings.INSTANCE_ID if state == 'owned' else 'foreign-ci-fixture'
        storage.get_object.return_value = {'Body': BytesIO(marker.encode())}
    else:
        storage.get_object.side_effect = {
            'timeout': TimeoutError(),
            'network': EndpointConnectionError(endpoint_url='https://storage.invalid'),
            'denied': ClientError({'Error': {'Code': 'AccessDenied'}}, 'GetObject'),
            'missing': ClientError({'Error': {'Code': 'NoSuchKey'}}, 'GetObject'),
        }[state]
    app = registrar.register_app(evidence_client=storage)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        result = await client.get('/ready')
    assert result.status_code == (200 if state == 'owned' else 503)
    assert result.json() == {'state': 'admin_required' if state == 'owned' else 'unavailable'}
    storage.get_object.assert_called_once_with(
        Bucket=registrar.settings.S3_BUCKET, Key=registrar.installation.EVIDENCE_INSTANCE_MARKER
    )
    await isolation_checks.replay_rejections(isolated_db, registrar.settings.INSTANCE_ID, app.state.isolation_spool)
    async with isolated_db() as db:
        recorded = (await db.scalars(select(ReleaseCheck))).all()
        assert [(row.kind, row.request_id) for row in recorded] == (
            [('evidence_bucket', UUID(result.headers['x-request-id']))] if state == 'foreign' else []
        )


async def test_isolation_spool_survives_database_outage_and_restart(
    isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep more than the former queue limit across a restart and retain the original timestamp."""
    settings = registrar.settings
    original = registrar.register_app()
    sent = [isolation_checks.Rejection('evidence_bucket', uuid4(), datetime.now(UTC)) for _ in range(257)]
    for item in sent:
        isolation_checks.append_rejection(original.state.isolation_spool, item)
    original_write = isolation_checks.store_rejection
    with monkeypatch.context() as patch:
        patch.setattr(isolation_checks, 'store_rejection', AsyncMock(side_effect=DatabaseOperationError))
        with pytest.raises(DatabaseOperationError):
            await isolation_checks.replay_rejections(isolated_db, settings.INSTANCE_ID, original.state.isolation_spool)
    assert isolation_checks.store_rejection is original_write
    restarted = registrar.register_app()
    await isolation_checks.replay_rejections(isolated_db, settings.INSTANCE_ID, restarted.state.isolation_spool)
    assert list(restarted.state.isolation_spool.glob('*.json')) == []
    async with isolated_db() as db:
        checks = (await db.scalars(select(ReleaseCheck))).all()
        assert {item.request_id: item.at for item in sent} == {row.request_id: row.checked_at for row in checks}
        assert await db.scalar(select(func.count()).select_from(Audit)) == len(sent)
