import asyncio
import os
import subprocess
import sys

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import asyncpg
import pytest

from deploy import preview
from tests.fixtures.preview_postgres import DATABASE, INSTALLER_PASSWORD, ROOT_PASSWORD
from tests.support.console_accounts import ADMIN_EMAIL, PASSWORD

if TYPE_CHECKING:
    from tests.fixtures.preview_postgres import PreviewPostgres

pytestmark = pytest.mark.integration

_APP_FLOW = """
import asyncio
import sys
import httpx

from backend.core.registrar import register_app
from backend.database.db import async_engine

async def run():
    try:
        app = register_app()
        origin = 'https://preview.example.org'
        api = '/api/v1/console'
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=origin) as client:
            ready = await client.get('/ready')
            if ready.status_code == 503:
                return 3
            assert ready.status_code == 200 and ready.json()['state'] == 'ready'
            response = await client.post(
                f'{api}/login', headers={'Origin': origin},
                json={'email': 'owner@example.org', 'password': sys.stdin.readline().rstrip()},
            )
            assert response.status_code == 200, response.status_code
            me = await client.get(f'{api}/me')
            assert me.status_code == 200, me.status_code
            project = await client.post(
                f'{api}/projects', headers={'Origin': origin, 'X-QA-User': me.json()['id']},
                json={'key': 'PREVIEW', 'name': 'Preview TLS'}
            )
            assert project.status_code == 201, project.status_code
            result = await client.get(f'{api}/projects/{project.json()["id"]}')
            assert result.status_code == 200 and result.json()['name'] == 'Preview TLS'
            return 0
    finally:
        await async_engine.dispose()

raise SystemExit(asyncio.run(run()))
"""


class FakeKeychain:
    def __init__(self) -> None:
        self.items = {
            preview.INSTALLER_PASSWORD: INSTALLER_PASSWORD,
            preview.S3_KEY_ID: 'fixture-key-id',
            preview.S3_SECRET: 'fixture-secret-key',
        }
        self.writes = 0

    def read(self, name: str) -> str | None:
        return self.items.get(name)

    def require(self, name: str) -> str:
        return self.items[name]

    def store(self, name: str, value: str) -> None:
        self.writes += 1
        self.items[name] = value


@pytest.fixture
async def prepared_preview(
    preview_postgres: PreviewPostgres, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> FakeKeychain:
    """Prepare access twice through the command and its database connection."""
    server = preview_postgres
    keychain = FakeKeychain()
    target = replace(preview.read_target(preview.CONFIG_FILE), database=DATABASE)
    monkeypatch.setattr(preview, 'read_target', lambda _: target)
    monkeypatch.setattr(preview, 'Keychain', lambda: keychain)
    monkeypatch.setattr(preview, 'check_storage', lambda *_: None)

    db_host = 'localhost'
    connect = asyncpg.connect

    async def connect_to_test_server(**kwargs: object) -> asyncpg.Connection:
        assert kwargs['host'] == target.host and kwargs['port'] == 5432
        role, _, ref = str(kwargs['user']).partition('.')
        assert ref == target.ref
        return await connect(
            host=db_host,
            port=server.port,
            user=role,
            database=DATABASE,
            password=kwargs['password'],
            ssl=kwargs['ssl'],
            timeout=3,
        )

    # Only the socket address and Supavisor's role routing are substituted.
    # TLS and password authentication run against the real temporary server.
    with monkeypatch.context() as routing:
        routing.setattr(preview.asyncpg, 'connect', connect_to_test_server)
        for host, ca in [('localhost', server.wrong_ca), ('127.0.0.1', server.ca)]:
            db_host = host
            assert await asyncio.to_thread(preview.main, ['prepare', '--ca-file', str(ca)]) == 1
            assert capsys.readouterr().err == 'database: failed\n'
            assert keychain.writes == 0
        db_host = 'localhost'
        for _ in range(2):
            assert await asyncio.to_thread(preview.main, ['prepare', '--ca-file', str(server.ca)]) == 0
        captured = capsys.readouterr()
        assert captured.out.count('private bucket and app role verified') == 2
        assert keychain.writes == 1
        assert all(value not in captured.out + captured.err for value in keychain.items.values())

    return keychain


def _command(
    server: PreviewPostgres,
    args: list[str],
    settings: dict[str, str],
    host: str = 'localhost',
    ca: Path | None = None,
    *,
    code: int,
    stdin: str = '',
    secrets: tuple[str, ...] = (),
) -> None:
    env = (
        os.environ
        | {
            'DATABASE_HOST': host,
            'DATABASE_SSL_CA_FILE': str(ca or server.ca),
            'DATABASE_PORT': str(server.port),
            'DATABASE_SCHEMA': preview.PREVIEW_SCHEMA,
            'DATABASE_NAME': DATABASE.removesuffix('_test'),
            'DATABASE_USER': 'postgres',
            'DATABASE_PASSWORD': INSTALLER_PASSWORD,
            'TEST_ENV': 'true',
            'PUBLIC_ORIGIN': 'https://preview.example.org',
            'COOKIE_SECURE': 'true',
            'BUILD_COMMIT': 'a' * 40,
            'JWT_SIGNING_KEY': 'synthetic-key-long-enough-for-preview-tests',
        }
        | settings
    )
    env.pop('QARNESS_WEB_TEST_RUN_ID', None)
    env.pop('PYTEST_XDIST_WORKER', None)
    result = subprocess.run(args, env=env, input=stdin, text=True, capture_output=True, timeout=30, check=False)
    for value in (*secrets, INSTALLER_PASSWORD, PASSWORD):
        assert value not in result.stdout + result.stderr
        assert all(value not in argument for argument in args)
    assert result.returncode == code, result.stdout + result.stderr


async def test_preview_access(preview_postgres: PreviewPostgres, prepared_preview: FakeKeychain) -> None:
    """Require TLS at the product entry points and exercise privileges after each baseline install."""
    server = preview_postgres
    keychain = prepared_preview
    plain = await server.connect('postgres', INSTALLER_PASSWORD)
    try:
        # The endpoint really permits plaintext. An insecure retry would succeed.
        assert await plain.fetchval('SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()') is False
        assert await plain.fetchval('SELECT rolsuper FROM pg_roles WHERE rolname = current_user') is False
        assert await plain.fetchval('SELECT current_schema()') == 'public'
        assert await plain.fetchval("SELECT current_setting('TimeZone')") == 'Asia/Tokyo'
    finally:
        await plain.close()

    app_settings = {
        'DATABASE_USER': preview.PREVIEW_APP_ROLE,
        'DATABASE_PASSWORD': keychain.items[preview.APP_PASSWORD],
    }

    def command(args: list[str], settings: dict[str, str], host: str, ca: Path, *, code: int, stdin: str = '') -> None:
        _command(server, args, settings, host, ca, code=code, stdin=stdin, secrets=tuple(keychain.items.values()))

    migrate = [sys.executable, '-m', 'alembic']
    admin = [
        str(Path(sys.executable).with_name('qarness')),
        'users',
        'create',
        '--role',
        'admin',
        '--email',
        ADMIN_EMAIL,
    ]
    web = [sys.executable, '-c', _APP_FLOW]
    for host, ca in [('localhost', server.wrong_ca), ('127.0.0.1', server.ca)]:
        command([*migrate, 'upgrade', 'head'], {}, host, ca, code=1)
    for installation in range(2):
        if installation:
            command([*migrate, 'downgrade', 'base'], {}, 'localhost', server.ca, code=0)
        command([*migrate, 'upgrade', 'head'], {}, 'localhost', server.ca, code=0)
        command([*migrate, 'check'], {}, 'localhost', server.ca, code=0)
        if installation == 0:
            for host, ca in [('localhost', server.wrong_ca), ('127.0.0.1', server.ca)]:
                command(admin, app_settings, host, ca, code=1, stdin=PASSWORD + '\n')
        command(admin, app_settings, 'localhost', server.ca, code=0, stdin=PASSWORD + '\n')
        if installation == 0:
            for host, ca in [('localhost', server.wrong_ca), ('127.0.0.1', server.ca)]:
                command(web, app_settings, host, ca, code=3)
        command(web, app_settings, 'localhost', server.ca, code=0, stdin=PASSWORD + '\n')


async def test_preview_role_isolation(preview_postgres: PreviewPostgres, prepared_preview: FakeKeychain) -> None:
    """Deny schema changes and extra table operations to the app and all access to other roles."""
    server = preview_postgres
    app_password = prepared_preview.items[preview.APP_PASSWORD]
    _command(server, [sys.executable, '-m', 'alembic', 'upgrade', 'head'], {}, code=0)
    application = await server.connect(preview.PREVIEW_APP_ROLE, app_password)
    try:
        assert await application.fetchval('SELECT current_schema()') == preview.PREVIEW_SCHEMA
        for statement in (
            'CREATE TABLE forbidden (id int)',
            'ALTER TABLE project ADD COLUMN forbidden int',
            'DELETE FROM audit',
            'UPDATE instance SET instance_id = instance_id',
            "SELECT nextval('evidence_rule_revision_seq')",
        ):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await application.execute(statement)
    finally:
        await application.close()

    root = await server.connect('fixture_root', ROOT_PASSWORD)
    try:
        for role in ('anon', 'authenticated', 'bystander'):
            async with root.transaction():
                await root.execute(f'SET LOCAL ROLE {role}')
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await root.execute('SELECT * FROM qarness_preview.project')
        assert await root.fetchval("SELECT to_regclass('public.alembic_version')") is None
    finally:
        await root.close()
