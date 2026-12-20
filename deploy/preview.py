"""Verify and prepare the owner preview's Supabase access from macOS."""

import argparse
import asyncio
import logging
import re
import secrets
import sys
import tomllib

from base64 import b64encode
from dataclasses import dataclass
from hashlib import pbkdf2_hmac, sha256
from hmac import digest
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired, run
from typing import TYPE_CHECKING, Never

import asyncpg
import boto3

from botocore.config import Config

from backend.database.connection import configure_database_session, verified_database_tls

if TYPE_CHECKING:
    from ssl import SSLContext

CONFIG_FILE = Path(__file__).with_suffix('.toml')
CA_FILE = Path(__file__).with_name('supabase-root-2021-ca.crt')
PREVIEW_SCHEMA = 'qarness_preview'
PREVIEW_APP_ROLE = 'qarness_preview_app'
SECURITY = '/usr/bin/security'
KEYCHAIN_ACCOUNT = 'qarness-preview'
INSTALLER_ROLE = 'postgres'
INSTALLER_PASSWORD = 'qarness-preview-db-installer-password'
APP_PASSWORD = 'qarness-preview-db-app-password'
S3_KEY_ID = 'qarness-preview-s3-key-id'
S3_SECRET = 'qarness-preview-s3-secret'


class PreviewError(Exception):
    """An operation and reason code suitable for terminal output."""


class CommandParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.exit(2, 'preview: invalid_arguments\n')


class Keychain:
    """Use macOS Security CLI access and keep the password out of argv."""

    def _run(self, *args: str, input_bytes: bytes = b'') -> CompletedProcess[bytes]:
        try:
            return run([SECURITY, *args], input=input_bytes, capture_output=True, timeout=10, check=False)
        except OSError, TimeoutExpired:
            raise PreviewError('keychain: command_failed') from None

    def read(self, name: str) -> str | None:
        result = self._run('find-generic-password', '-a', KEYCHAIN_ACCOUNT, '-s', name, '-w')
        if result.returncode == 44:
            return None
        if result.returncode:
            raise PreviewError('keychain: read_failed')
        try:
            value = result.stdout.removesuffix(b'\n').decode('utf-8')
        except UnicodeError:
            raise PreviewError('keychain: invalid_value') from None
        if not value:
            raise PreviewError('keychain: invalid_value')
        return value

    def require(self, name: str) -> str:
        value = self.read(name)
        if value is None:
            raise PreviewError(f'keychain: item_missing ({name})')
        return value

    def store_app_password(self, value: str) -> None:
        command = f'add-generic-password -U -a {KEYCHAIN_ACCOUNT} -s {APP_PASSWORD} -w {value}\n'
        result = self._run('-i', input_bytes=command.encode())
        # The interactive process can exit normally even if its command failed.
        if result.returncode or self.read(APP_PASSWORD) != value:
            raise PreviewError('keychain: write_failed')


@dataclass(frozen=True)
class Target:
    ref: str
    host: str
    database: str
    bucket: str
    region: str

    @property
    def storage_url(self) -> str:
        return f'https://{self.ref}.storage.supabase.co/storage/v1/s3'

    @property
    def schema_comment(self) -> str:
        return f'qarness-preview:{self.ref}:{self.database}:{self.bucket}'


def read_target(path: Path) -> Target:
    with path.open('rb') as file:
        env = tomllib.load(file)['env']
    target = Target(
        env['SUPABASE_PROJECT_REF'], env['DATABASE_HOST'], env['DATABASE_NAME'], env['S3_BUCKET'], env['S3_REGION']
    )
    if (
        not re.fullmatch(r'[a-z]{20}', target.ref)
        or not re.fullmatch(r'[a-z]{2}(?:-[a-z]+)+-\d+', target.region)
        or not re.fullmatch(rf'aws-\d+-{re.escape(target.region)}\.pooler\.supabase\.com', target.host)
        or not re.fullmatch(r'[a-z0-9-]{3,63}', target.bucket)
        or target.database != 'postgres'
        or env['DATABASE_PORT'] != '5432'
        or env['DATABASE_SCHEMA'] != PREVIEW_SCHEMA
        or env['DEPLOYMENT_CHANNEL'] != 'test'
        or env['DATABASE_USER'] != f'{PREVIEW_APP_ROLE}.{target.ref}'
        or env['S3_ENDPOINT_URL'] != target.storage_url
    ):
        raise PreviewError('config: target_mismatch')
    return target


def check_storage(target: Target, key_id: str, secret: str) -> None:
    client = boto3.client(
        's3',
        endpoint_url=target.storage_url,
        region_name=target.region,
        aws_access_key_id=key_id,
        aws_secret_access_key=secret,
        verify=True,
        config=Config(
            s3={'addressing_style': 'path'}, connect_timeout=5, read_timeout=5, retries={'total_max_attempts': 1}
        ),
    )
    try:
        client.head_bucket(Bucket=target.bucket)
    finally:
        client.close()


async def connect_database(target: Target, role: str, password: str, tls: SSLContext) -> asyncpg.Connection:
    return await asyncpg.connect(
        host=target.host,
        port=5432,
        database=target.database,
        # Supavisor uses this exact suffix to route the verified TLS session.
        user=f'{role}.{target.ref}',
        password=password,
        ssl=tls,
        timeout=10,
        command_timeout=10,
    )


async def check_database_target(connection: asyncpg.Connection, target: Target, role: str) -> None:
    identity = await connection.fetchrow('SELECT current_database() AS db, session_user AS username')
    if identity is None or identity['db'] != target.database or identity['username'] != role:
        raise PreviewError('database: target_mismatch')


async def check_database_session(connection: asyncpg.Connection, expected_schema: str | None) -> None:
    state = await connection.fetchrow(
        """
        SELECT current_schema() AS schema, current_setting('search_path') AS path, current_setting('TimeZone') AS tz
        """
    )
    if state is None or (state['schema'], state['path'], state['tz']) != (expected_schema, PREVIEW_SCHEMA, 'UTC'):
        raise PreviewError('database: session_settings_mismatch')


async def check_app_login(target: Target, password: str, tls: SSLContext, *, check_session: bool = True) -> None:
    connection = await connect_database(target, PREVIEW_APP_ROLE, password, tls)
    try:
        await check_database_target(connection, target, PREVIEW_APP_ROLE)
        if check_session:
            await configure_database_session(connection, PREVIEW_SCHEMA)
            await check_database_session(connection, PREVIEW_SCHEMA)
    finally:
        await connection.close()


def scram_verifier(password: str) -> str:
    # Only generated hex passwords reach this point. They are already SASLprep-normalized.
    if not re.fullmatch(r'[0-9a-f]{64}', password):
        raise PreviewError('keychain: invalid_app_password')
    salt = secrets.token_bytes(16)
    iterations = 4096
    salted = pbkdf2_hmac('sha256', password.encode(), salt, iterations)
    stored_key = sha256(digest(salted, b'Client Key', 'sha256')).digest()
    server_key = digest(salted, b'Server Key', 'sha256')
    return (
        f'SCRAM-SHA-256${iterations}:{b64encode(salt).decode()}'
        f'${b64encode(stored_key).decode()}:{b64encode(server_key).decode()}'
    )


async def ensure_app_password(
    connection: asyncpg.Connection, target: Target, tls: SSLContext, keychain: Keychain, *, role_exists: bool
) -> tuple[str, bool]:
    password = keychain.read(APP_PASSWORD)
    if role_exists and password is not None:
        try:
            await check_app_login(target, password, tls, check_session=False)
        except asyncpg.InvalidPasswordError:
            password = None
        else:
            return password, False

    if password is None:
        password = secrets.token_hex(32)
        # Keep the replacement in Keychain if the SQL transaction has to be retried.
        keychain.store_app_password(password)

    # PostgreSQL role DDL does not accept a bind parameter for the password.
    # Only the SCRAM verifier enters the SQL text.
    verifier = scram_verifier(password)
    if role_exists:
        await connection.execute(f"ALTER ROLE {PREVIEW_APP_ROLE} PASSWORD '{verifier}'")
    else:
        await connection.execute(f"CREATE ROLE {PREVIEW_APP_ROLE} LOGIN NOINHERIT PASSWORD '{verifier}'")
    return password, True


async def prepare_database(target: Target, tls: SSLContext, keychain: Keychain, installer_password: str) -> None:
    connection = await connect_database(target, INSTALLER_ROLE, installer_password, tls)
    try:
        await check_database_target(connection, target, INSTALLER_ROLE)
        await configure_database_session(connection, PREVIEW_SCHEMA)
        async with connection.transaction():
            if not await connection.fetchval(
                "SELECT pg_try_advisory_xact_lock(hashtextextended('qarness-preview', 0))"
            ):
                raise PreviewError('database: target_busy')
            if (
                await connection.fetchval('SELECT public FROM storage.buckets WHERE id = $1', target.bucket)
                is not False
            ):
                raise PreviewError('database: private_bucket_mismatch')
            schema = await connection.fetchrow(
                """
                SELECT pg_get_userbyid(nspowner) AS owner, obj_description(oid, 'pg_namespace') AS comment
                FROM pg_namespace WHERE nspname = $1
                """,
                PREVIEW_SCHEMA,
            )
            if schema is not None and (schema['owner'], schema['comment']) != (INSTALLER_ROLE, target.schema_comment):
                raise PreviewError('database: existing_schema_mismatch')
            await check_database_session(connection, PREVIEW_SCHEMA if schema is not None else None)
            role_is_safe = await connection.fetchval(
                """
                SELECT rolcanlogin AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
                    AND NOT EXISTS (
                        SELECT 1 FROM pg_auth_members
                        WHERE member = r.oid OR (roleid = r.oid AND member <> $2::regrole)
                    )
                    AND EXISTS (
                        SELECT 1 FROM pg_auth_members
                        WHERE roleid = r.oid AND member = $2::regrole AND admin_option
                    )
                FROM pg_roles AS r WHERE rolname = $1
                """,
                PREVIEW_APP_ROLE,
                INSTALLER_ROLE,
            )
            if role_is_safe is not None and (not role_is_safe or schema is None):
                raise PreviewError('database: existing_role_mismatch')
            password, password_changed = await ensure_app_password(
                connection, target, tls, keychain, role_exists=role_is_safe is not None
            )
            if schema is None:
                await connection.execute(f'CREATE SCHEMA {PREVIEW_SCHEMA}')
                comment = await connection.fetchval('SELECT quote_literal($1::text)', target.schema_comment)
                await connection.execute(f'COMMENT ON SCHEMA {PREVIEW_SCHEMA} IS {comment}')
            await connection.execute(
                f"""
                REVOKE ALL ON SCHEMA {PREVIEW_SCHEMA} FROM PUBLIC, anon, authenticated, {PREVIEW_APP_ROLE};
                GRANT USAGE ON SCHEMA {PREVIEW_SCHEMA} TO {PREVIEW_APP_ROLE};
                REVOKE ALL ON ALL TABLES IN SCHEMA {PREVIEW_SCHEMA} FROM {PREVIEW_APP_ROLE};
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {PREVIEW_SCHEMA} TO {PREVIEW_APP_ROLE};
                ALTER DEFAULT PRIVILEGES FOR ROLE {INSTALLER_ROLE} IN SCHEMA {PREVIEW_SCHEMA}
                    REVOKE ALL ON TABLES FROM {PREVIEW_APP_ROLE};
                ALTER DEFAULT PRIVILEGES FOR ROLE {INSTALLER_ROLE} IN SCHEMA {PREVIEW_SCHEMA}
                    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {PREVIEW_APP_ROLE};
                """
            )
            database = await connection.fetchval('SELECT quote_ident(current_database())')
            await connection.execute(
                f'ALTER ROLE {PREVIEW_APP_ROLE} IN DATABASE {database} SET search_path TO {PREVIEW_SCHEMA}'
            )
            await check_database_session(connection, PREVIEW_SCHEMA)
        try:
            await check_app_login(target, password, tls)
        except asyncpg.InvalidPasswordError:
            if not password_changed:
                raise
            raise PreviewError('database: app_authentication_failed_after_password_change') from None
    finally:
        await connection.close()


def main(argv: list[str] | None = None) -> int:
    parser = CommandParser(description=__doc__)
    parser.add_argument('command', choices=['prepare'])
    parser.parse_args(argv)
    previous_logging = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    step = 'config'
    try:
        target = read_target(CONFIG_FILE)
        step = 'tls'
        tls = verified_database_tls(CA_FILE)
        step = 'keychain'
        keychain = Keychain()
        installer_password = keychain.require(INSTALLER_PASSWORD)
        key_id = keychain.require(S3_KEY_ID)
        secret = keychain.require(S3_SECRET)
        step = 'storage'
        check_storage(target, key_id, secret)
        step = 'database'
        asyncio.run(prepare_database(target, tls, keychain, installer_password))
    except PreviewError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(f'{step}: interrupted', file=sys.stderr)
        return 1
    except Exception:
        # SDK and driver exceptions can contain credentials or request details.
        print(f'{step}: failed', file=sys.stderr)
        return 1
    finally:
        logging.disable(previous_logging)
    print('preview: database TLS, private bucket and app role verified')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
