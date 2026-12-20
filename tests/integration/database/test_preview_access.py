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
from tests.support.preview_security import FakeSecurity

if TYPE_CHECKING:
    from tests.fixtures.preview_postgres import PreviewPostgres

pytestmark = [pytest.mark.integration, pytest.mark.preview]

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


async def _prepare(
    server: PreviewPostgres,
    monkeypatch: pytest.MonkeyPatch,
    security: FakeSecurity,
    *,
    host: str = 'localhost',
    ca: Path | None = None,
    app_host: str | None = None,
    app_connection_error: OSError | None = None,
) -> int:
    target = replace(preview.read_target(preview.CONFIG_FILE), database=DATABASE)
    connect = asyncpg.connect

    async def connect_to_test_server(**kwargs: object) -> asyncpg.Connection:
        assert kwargs['host'] == target.host and kwargs['port'] == 5432
        role, _, ref = str(kwargs['user']).partition('.')
        assert ref == target.ref
        if role == preview.PREVIEW_APP_ROLE and app_connection_error:
            raise app_connection_error
        return await connect(
            host=(app_host or host) if role == preview.PREVIEW_APP_ROLE else host,
            port=server.port,
            user=role,
            database=DATABASE,
            password=kwargs['password'],
            ssl=kwargs['ssl'],
            timeout=3,
        )

    # Substitute only the OS, S3 and Supavisor routing boundaries.
    with monkeypatch.context() as routing:
        routing.setattr(preview.asyncpg, 'connect', connect_to_test_server)
        routing.setattr(preview, 'read_target', lambda _: target)
        routing.setattr(preview, 'run', security)
        routing.setattr(preview, 'check_storage', lambda *_: None)
        routing.setattr(preview, 'CA_FILE', ca or server.ca)
        return await asyncio.to_thread(preview.main, ['prepare'])


@pytest.fixture
async def prepared_preview(
    preview_postgres: PreviewPostgres, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> FakeSecurity:
    """Prepare access twice through the command and its database connection."""
    server = preview_postgres
    security = FakeSecurity(INSTALLER_PASSWORD)
    for host, ca in [('localhost', server.wrong_ca), ('127.0.0.1', server.ca)]:
        assert await _prepare(server, monkeypatch, security, host=host, ca=ca) == 1
        assert capsys.readouterr().err == 'database: failed\n'
        assert security.writes == 0
    for _ in range(2):
        assert await _prepare(server, monkeypatch, security) == 0
    captured = capsys.readouterr()
    assert captured.out.count('private bucket and app role verified') == 2
    assert security.writes == 1
    assert all(value not in captured.out + captured.err for value in security.items.values())
    return security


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


async def test_preview_access(preview_postgres: PreviewPostgres, prepared_preview: FakeSecurity) -> None:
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


async def test_preview_role_isolation(
    preview_postgres: PreviewPostgres, prepared_preview: FakeSecurity, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deny schema changes and extra table operations to the app and all access to other roles."""
    server = preview_postgres
    app_password = prepared_preview.items[preview.APP_PASSWORD]
    _command(server, [sys.executable, '-m', 'alembic', 'upgrade', 'head'], {}, code=0)
    installer = await server.connect('postgres', INSTALLER_PASSWORD)
    try:
        await installer.execute(
            f'CREATE TABLE {preview.PREVIEW_SCHEMA}.created_after_install (id int PRIMARY KEY);'
            'CREATE TABLE public.outside_preview (id int PRIMARY KEY);'
            f'REVOKE DELETE ON {preview.PREVIEW_SCHEMA}.project FROM {preview.PREVIEW_APP_ROLE};'
            f'GRANT TRUNCATE ON {preview.PREVIEW_SCHEMA}.project TO {preview.PREVIEW_APP_ROLE};'
        )
    finally:
        await installer.close()
    application = await server.connect(preview.PREVIEW_APP_ROLE, app_password)
    try:
        assert await application.fetchval('SELECT current_schema()') == preview.PREVIEW_SCHEMA
        # New tables inherit the grants; another prepare reconciles existing tables.
        await application.execute('INSERT INTO created_after_install VALUES (1)')
        assert await application.fetchval('SELECT id FROM created_after_install') == 1
        await application.execute('UPDATE created_after_install SET id = 2')
        assert await application.fetchval('DELETE FROM created_after_install RETURNING id') == 2
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await application.execute('DELETE FROM project WHERE false')
        assert await _prepare(server, monkeypatch, prepared_preview) == 0
        assert await application.execute('DELETE FROM project WHERE false') == 'DELETE 0'
        assert await application.fetchval("SELECT has_table_privilege('project', 'REFERENCES')") is False
        assert await application.fetchval("SELECT has_table_privilege('project', 'TRIGGER')") is False
        for statement in (
            'CREATE TABLE forbidden (id int)',
            'ALTER TABLE project ADD COLUMN forbidden int',
            'TRUNCATE project',
            'SELECT * FROM public.outside_preview',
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
                    await root.execute(f'SELECT * FROM {preview.PREVIEW_SCHEMA}.project')
        assert await root.fetchval("SELECT to_regclass('public.alembic_version')") is None
    finally:
        await root.close()


async def test_preview_recovers_app_password(
    preview_postgres: PreviewPostgres,
    prepared_preview: FakeSecurity,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Recover a lost or stale password and leave valid credentials intact on connection errors."""
    server = preview_postgres
    security = prepared_preview
    original = security.items.pop(preview.APP_PASSWORD)
    assert await _prepare(server, monkeypatch, security) == 0
    recovered = security.items[preview.APP_PASSWORD]
    assert recovered != original and security.writes == 2
    security.items[preview.APP_PASSWORD] = original
    assert await _prepare(server, monkeypatch, security) == 0
    current = security.items[preview.APP_PASSWORD]
    assert current not in (original, recovered) and security.writes == 3

    assert await _prepare(server, monkeypatch, security, app_host='127.0.0.1') == 1
    assert await _prepare(server, monkeypatch, security, app_connection_error=ConnectionError('fixture outage')) == 1
    assert security.items[preview.APP_PASSWORD] == current and security.writes == 3
    assert await _prepare(server, monkeypatch, security) == 0

    captured = capsys.readouterr()
    assert captured.err == 'database: failed\ndatabase: failed\n'
    assert all(secret not in captured.out + captured.err for secret in (original, recovered, current))

    root = await server.connect('fixture_root', ROOT_PASSWORD)
    try:
        await root.execute(f'ALTER ROLE {preview.PREVIEW_APP_ROLE} CREATEDB')
    finally:
        await root.close()
    security.items.pop(preview.APP_PASSWORD)
    assert await _prepare(server, monkeypatch, security) == 1
    assert capsys.readouterr().err == 'database: existing_role_mismatch\n'
    assert security.writes == 3


async def test_preview_rejects_mismatched_schema_without_changes(
    preview_postgres: PreviewPostgres,
    prepared_preview: FakeSecurity,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Reject another target's schema before altering its role, grants or saved password."""
    server = preview_postgres
    schema = preview.PREVIEW_SCHEMA
    app_role = preview.PREVIEW_APP_ROLE
    original_password = prepared_preview.items.pop(preview.APP_PASSWORD)
    original_items = prepared_preview.items.copy()
    installer = await server.connect('postgres', INSTALLER_PASSWORD)
    try:
        await installer.execute(
            f"COMMENT ON SCHEMA {schema} IS 'fixture-other-preview-target';"
            f'REVOKE USAGE ON SCHEMA {schema} FROM {app_role};'
        )
        schema_state = """
            SELECT obj_description(oid, 'pg_namespace') AS comment, nspacl::text AS acl
            FROM pg_namespace WHERE nspname = $1
        """
        before = await installer.fetchrow(schema_state, schema)
        role_oid = await installer.fetchval('SELECT oid FROM pg_roles WHERE rolname = $1', app_role)

        assert await _prepare(server, monkeypatch, prepared_preview) == 1
        assert capsys.readouterr().err == 'database: existing_schema_mismatch\n'
        assert await installer.fetchrow(schema_state, schema) == before
        assert await installer.fetchval('SELECT oid FROM pg_roles WHERE rolname = $1', app_role) == role_oid
        assert prepared_preview.items == original_items and prepared_preview.writes == 1
    finally:
        await installer.close()

    application = await server.connect(app_role, original_password)
    try:
        assert await application.fetchval('SELECT session_user') == app_role
    finally:
        await application.close()


async def test_preview_restores_app_schema_usage(
    preview_postgres: PreviewPostgres, prepared_preview: FakeSecurity, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repair schema usage with the existing password and verify the result after commit."""
    server = preview_postgres
    schema = preview.PREVIEW_SCHEMA
    app_role = preview.PREVIEW_APP_ROLE
    original_password = prepared_preview.items[preview.APP_PASSWORD]
    installer = await server.connect('postgres', INSTALLER_PASSWORD)
    try:
        await installer.execute(f'REVOKE USAGE ON SCHEMA {schema} FROM {app_role}')
    finally:
        await installer.close()

    application = await server.connect(app_role, original_password)
    try:
        query = "SELECT has_schema_privilege($1, 'USAGE')"
        assert await application.fetchval(query, schema) is False
        assert await _prepare(server, monkeypatch, prepared_preview) == 0
        assert await application.fetchval(query, schema) is True
        assert prepared_preview.items[preview.APP_PASSWORD] == original_password and prepared_preview.writes == 1
    finally:
        await application.close()


async def test_preview_rejects_role_without_installer_admin_option(
    preview_postgres: PreviewPostgres,
    prepared_preview: FakeSecurity,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Reject an existing role before writing Keychain credentials if the installer cannot administer it."""
    server = preview_postgres
    app_role = preview.PREVIEW_APP_ROLE
    root = await server.connect('fixture_root', ROOT_PASSWORD)
    try:
        await root.execute(f'REVOKE ADMIN OPTION FOR {app_role} FROM postgres')
        assert (
            await root.fetchval(
                "SELECT admin_option FROM pg_auth_members WHERE roleid = $1::regrole AND member = 'postgres'::regrole",
                app_role,
            )
            is False
        )
    finally:
        await root.close()

    prepared_preview.items.pop(preview.APP_PASSWORD)
    original_items = prepared_preview.items.copy()
    assert await _prepare(server, monkeypatch, prepared_preview) == 1
    assert capsys.readouterr().err == 'database: existing_role_mismatch\n'
    assert prepared_preview.items == original_items and prepared_preview.writes == 1
