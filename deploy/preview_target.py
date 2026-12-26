import re
import secrets
import tomllib

from base64 import b64encode
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from hashlib import pbkdf2_hmac, sha256
from hmac import digest
from pathlib import Path
from subprocess import PIPE, STDOUT, CompletedProcess, TimeoutExpired, run
from subprocess import run as run_command
from typing import TYPE_CHECKING, Literal

import asyncpg
import boto3

from botocore.config import Config
from botocore.exceptions import ClientError

from backend.database.connection import configure_database_session

if TYPE_CHECKING:
    from collections.abc import Generator
    from ssl import SSLContext

    from botocore.awsrequest import AWSRequest
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3.type_defs import ObjectIdentifierTypeDef

CONFIG_FILE = Path('deploy/preview.toml')
CA_FILE = Path('deploy/supabase-root-2021-ca.crt')
BASELINE = Path('backend/alembic/versions/0001_baseline.py')
PREVIEW_SCHEMA = 'qarness_preview'
PREVIEW_APP_ROLE = 'qarness_preview_app'
INSTANCE_ID = 'qarness-preview'
MARKER = '.qarness/installation-id'
SECURITY = '/usr/bin/security'
KEYCHAIN_ACCOUNT = 'qarness-preview'
INSTALLER_ROLE = 'postgres'
INSTALLER_PASSWORD = 'qarness-preview-db-installer-password'
APP_PASSWORD = 'qarness-preview-db-app-password'
S3_KEY_ID = 'qarness-preview-s3-key-id'
S3_SECRET = 'qarness-preview-s3-secret'
ADMIN_EMAIL = 'qarness-preview-admin-email'
ADMIN_PASSWORD = 'qarness-preview-admin-password'
TargetState = Literal['fresh', 'prepared', 'initializing', 'complete']


class PreviewError(Exception):
    # Only include safe operation and reason codes because the CLI prints these errors directly.
    pass


@contextmanager
def stage(name: str) -> Generator[None]:
    try:
        yield
    except PreviewError:
        raise
    except KeyboardInterrupt:
        raise PreviewError(f'{name}: interrupted') from None
    except Exception:
        # CLI, SDK and driver diagnostics can contain credentials.
        raise PreviewError(f'{name}: failed') from None


def command(
    *args: str,
    cwd: Path,
    data: bytes = b'',
    env: dict[str, str] | None = None,
    timeout: int = 60,
    merge_output: bool = False,
) -> bytes:
    result = run_command(
        args,
        cwd=cwd,
        input=data,
        env=env,
        timeout=timeout,
        stdout=PIPE,
        stderr=STDOUT if merge_output else PIPE,
        check=False,
    )
    if result.returncode:
        raise RuntimeError
    return result.stdout


class Keychain:
    # Use interactive input for writes because the host exposes process arguments.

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
    app: str
    ref: str
    host: str
    database: str
    bucket: str
    region: str

    @property
    def origin(self) -> str:
        return f'https://{self.app}.fly.dev'

    @property
    def storage_url(self) -> str:
        return f'https://{self.ref}.storage.supabase.co/storage/v1/s3'

    @property
    def prepared_comment(self) -> str:
        return f'qarness-preview:{self.ref}:{self.database}:{self.bucket}'

    def schema_comment(self, state: Literal['initializing', 'complete']) -> str:
        return f'{self.prepared_comment}:{self.app}:test:{PREVIEW_SCHEMA}:{INSTANCE_ID}:{state}'

    @property
    def machine_env(self) -> dict[str, str]:
        return {
            'SUPABASE_PROJECT_REF': self.ref,
            'DATABASE_HOST': self.host,
            'DATABASE_PORT': '5432',
            'DATABASE_NAME': self.database,
            'DATABASE_SCHEMA': PREVIEW_SCHEMA,
            'DATABASE_USER': f'{PREVIEW_APP_ROLE}.{self.ref}',
            'S3_ENDPOINT_URL': self.storage_url,
            'S3_BUCKET': self.bucket,
            'S3_REGION': self.region,
            'DEPLOYMENT_CHANNEL': 'test',
            'INSTANCE_ID': INSTANCE_ID,
        }


def read_target(path: Path) -> Target:
    with path.open('rb') as file:
        config = tomllib.load(file)
    env = config['env']
    target = Target(
        config['app'],
        env['SUPABASE_PROJECT_REF'],
        env['DATABASE_HOST'],
        env['DATABASE_NAME'],
        env['S3_BUCKET'],
        env['S3_REGION'],
    )
    if (
        not re.fullmatch(r'[a-z][a-z0-9-]{1,61}[a-z0-9]', target.app)
        or not re.fullmatch(r'[a-z]{20}', target.ref)
        or target.region != 'ap-northeast-1'
        or not re.fullmatch(rf'aws-\d+-{re.escape(target.region)}\.pooler\.supabase\.com', target.host)
        or not re.fullmatch(r'[a-z0-9-]{3,63}', target.bucket)
        or target.database != 'postgres'
        or any(env.get(name) != value for name, value in target.machine_env.items())
        or env.get('DATABASE_SSL_CA_FILE') != f'/app/{CA_FILE}'
    ):
        raise PreviewError('config: target_mismatch')
    return target


def storage_client(target: Target, key_id: str, secret: str) -> S3Client:
    client = boto3.client(
        's3',
        endpoint_url=target.storage_url,
        region_name=target.region,
        aws_access_key_id=key_id,
        aws_secret_access_key=secret,
        verify=True,
        config=Config(
            s3={'addressing_style': 'path'}, connect_timeout=5, read_timeout=30, retries={'total_max_attempts': 1}
        ),
    )

    def set_delete_objects_content_type(request: AWSRequest, **_: object) -> None:
        # Supabase S3 requires an XML content type to parse the DeleteObjects body.
        request.headers['Content-Type'] = 'application/xml'

    client.meta.events.register('before-sign.s3.DeleteObjects', set_delete_objects_content_type)
    return client


def read_marker(client: S3Client, target: Target) -> bytes | None:
    try:
        body = client.get_object(Bucket=target.bucket, Key=MARKER)['Body']
    except ClientError as exc:
        if exc.response['Error']['Code'] == 'NoSuchKey':
            return None
        raise
    with body:
        return body.read(len(INSTANCE_ID) + 1)


def bucket_empty(client: S3Client, target: Target) -> bool:
    page = client.list_objects_v2(Bucket=target.bucket, MaxKeys=1)
    return not page.get('Contents') and not page.get('IsTruncated')


def clear_bucket(client: S3Client, target: Target) -> None:
    # Deleting keys changes pagination. Keep the ownership marker until the rest of the bucket is empty.
    while True:
        page = client.list_objects_v2(Bucket=target.bucket)
        keys: list[ObjectIdentifierTypeDef] = [
            {'Key': item['Key']} for item in page.get('Contents', []) if item['Key'] != MARKER
        ]
        if not keys:
            if page.get('IsTruncated'):
                raise PreviewError('storage: incomplete_listing')
            break
        if client.delete_objects(Bucket=target.bucket, Delete={'Objects': keys}).get('Errors'):
            raise PreviewError('storage: delete_failed')
    client.delete_object(Bucket=target.bucket, Key=MARKER)
    if not bucket_empty(client, target):
        raise PreviewError('storage: bucket_not_empty')


def write_marker(client: S3Client, target: Target) -> None:
    client.put_object(Bucket=target.bucket, Key=MARKER, Body=INSTANCE_ID.encode())
    if read_marker(client, target) != INSTANCE_ID.encode():
        raise PreviewError('storage: marker_write_failed')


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


async def schema_identity(connection: asyncpg.Connection) -> asyncpg.Record | None:
    return await connection.fetchrow(
        """
        SELECT oid, pg_get_userbyid(nspowner) AS owner, obj_description(oid, 'pg_namespace') AS comment
        FROM pg_namespace WHERE nspname = $1
        """,
        PREVIEW_SCHEMA,
    )


async def schema_empty(connection: asyncpg.Connection) -> bool:
    # Default grants belong to the schema across reinstalls.
    return not await connection.fetchval(
        """
        SELECT EXISTS (
            SELECT FROM pg_depend
            WHERE refclassid = 'pg_namespace'::regclass AND refobjid = $1::regnamespace
                AND classid <> 'pg_default_acl'::regclass
        )
        """,
        PREVIEW_SCHEMA,
    )


async def instance_matches(connection: asyncpg.Connection, *, required: bool) -> bool:
    if await connection.fetchval('SELECT to_regclass($1)', f'{PREVIEW_SCHEMA}.instance') is None:
        return not required
    # Read only the instance table itself so inherited rows cannot establish the identity of the deployment.
    if (
        await connection.fetchval('SELECT relkind FROM pg_class WHERE oid = $1::regclass', f'{PREVIEW_SCHEMA}.instance')
        != b'r'
    ):
        return False
    rows = await connection.fetch(f'SELECT singleton, instance_id FROM ONLY {PREVIEW_SCHEMA}.instance LIMIT 2')
    return (not rows and not required) or (len(rows) == 1 and tuple(rows[0]) == (True, INSTANCE_ID))


async def check_app_login(connection: asyncpg.Connection, target: Target, password: str, tls: SSLContext) -> None:
    app = await connect_database(target, PREVIEW_APP_ROLE, password, tls)
    try:
        await check_database_target(app, target, PREVIEW_APP_ROLE)
        await configure_database_session(app, PREVIEW_SCHEMA)
        await check_database_session(app, PREVIEW_SCHEMA)
        if await schema_identity(app) != await schema_identity(connection):
            raise PreviewError('database: app_target_mismatch')
    finally:
        with suppress(Exception):
            await app.close()


async def check_schema(connection: asyncpg.Connection, target: Target) -> TargetState:
    schema = await schema_identity(connection)
    await check_database_session(connection, PREVIEW_SCHEMA if schema is not None else None)
    if schema is None:
        state: TargetState = 'fresh'
    elif schema['owner'] != INSTALLER_ROLE:
        raise PreviewError('database: existing_schema_mismatch')
    elif schema['comment'] == target.schema_comment('complete'):
        state = 'complete'
    elif schema['comment'] == target.schema_comment('initializing'):
        state = 'initializing'
    elif schema['comment'] == target.prepared_comment and await schema_empty(connection):
        state = 'prepared'
    else:
        raise PreviewError('database: existing_schema_mismatch')

    if schema is not None and not await instance_matches(connection, required=state == 'complete'):
        raise PreviewError('database: instance_mismatch')
    return state


async def check_database(
    connection: asyncpg.Connection, target: Target, password: str | None, tls: SSLContext
) -> tuple[TargetState, bool]:
    await check_database_target(connection, target, INSTALLER_ROLE)
    if await connection.fetchval('SELECT public FROM storage.buckets WHERE id = $1', target.bucket) is not False:
        raise PreviewError('database: private_bucket_mismatch')

    state = await check_schema(connection, target)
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
    if role_is_safe is False or (role_is_safe and state == 'fresh'):
        raise PreviewError('database: existing_role_mismatch')
    if role_is_safe:
        if password is None:
            raise PreviewError('database: app_password_missing')
        await check_app_login(connection, target, password, tls)
    elif state in ('prepared', 'complete'):
        raise PreviewError('database: app_role_missing')
    return state, role_is_safe is True


async def installed_digest(connection: asyncpg.Connection) -> str:
    try:
        async with connection.transaction():
            digest_value = await connection.fetchval(
                f"SELECT obj_description('{PREVIEW_SCHEMA}.alembic_version'::regclass, 'pg_class')"
            )
            version = await connection.fetch(f'SELECT version_num FROM ONLY {PREVIEW_SCHEMA}.alembic_version LIMIT 2')
    except asyncpg.PostgresError:
        raise PreviewError('database: baseline_digest_unreadable') from None
    if not digest_value or not re.fullmatch(r'[0-9a-f]{64}', digest_value) or [row[0] for row in version] != ['0001']:
        raise PreviewError('database: baseline_digest_unreadable')
    return digest_value


async def begin_initialization(
    connection: asyncpg.Connection, target: Target, state: TargetState, *, role_exists: bool, app_password: str
) -> None:
    async with connection.transaction():
        if state == 'fresh':
            await connection.execute(f'CREATE SCHEMA {PREVIEW_SCHEMA}')
        comment = await connection.fetchval('SELECT quote_literal($1::text)', target.schema_comment('initializing'))
        await connection.execute(f'COMMENT ON SCHEMA {PREVIEW_SCHEMA} IS {comment}')
        if not role_exists:
            # Role DDL cannot bind a password. Use the SCRAM verifier in the SQL text.
            verifier = scram_verifier(app_password)
            await connection.execute(f"CREATE ROLE {PREVIEW_APP_ROLE} LOGIN NOINHERIT PASSWORD '{verifier}'")
        await connection.execute(
            f"""
            REVOKE ALL ON SCHEMA {PREVIEW_SCHEMA} FROM PUBLIC, anon, authenticated, {PREVIEW_APP_ROLE};
            GRANT USAGE ON SCHEMA {PREVIEW_SCHEMA} TO {PREVIEW_APP_ROLE};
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


async def clear_schema(connection: asyncpg.Connection) -> None:
    # Dropping the tables removes the trigger metadata needed to identify their functions.
    # Unrelated overloads and external dependents must still block reset.
    functions = await connection.fetch(
        """
        SELECT DISTINCT format('%I.%I()', $1::text, p.proname) AS qualified
        FROM pg_trigger t
        JOIN pg_proc p ON p.oid = t.tgfoid
        JOIN pg_class c ON c.oid = t.tgrelid
        WHERE c.relnamespace = $1::regnamespace AND p.pronamespace = c.relnamespace
          AND p.proowner = $2::text::regrole AND p.pronargs = 0 AND p.prorettype = 'trigger'::regtype
          AND (c.relname, t.tgname, p.proname) IN (
            ('qa_round', 'preserve_round', 'preserve_round'),
            ('qa_round', 'initial_assignee', 'require_assignee'),
            ('round_assignee', 'remaining_assignee', 'require_assignee')
          )
        """,
        PREVIEW_SCHEMA,
        INSTALLER_ROLE,
    )
    # Grouping ordinary tables permits intra-schema foreign keys.
    relations = await connection.fetch(
        """
        SELECT relkind, format('%I.%I', $1::text, relname) AS qualified,
            EXISTS (SELECT FROM pg_inherits WHERE inhrelid = c.oid OR inhparent = c.oid) AS inherited
        FROM pg_class AS c WHERE relnamespace = $1::regnamespace
        """,
        PREVIEW_SCHEMA,
    )
    if any(row['inherited'] for row in relations):
        raise PreviewError('database: inherited_relation')
    tables = [row['qualified'] for row in relations if row['relkind'] == b'r']
    if tables:
        await connection.execute(f'DROP TABLE {", ".join(tables)} RESTRICT')
    for function in functions:
        await connection.execute(f'DROP FUNCTION {function["qualified"]} RESTRICT')
    sequences = await connection.fetch(
        """
        SELECT format('%I.%I', $1::text, relname)
        FROM pg_class WHERE relnamespace = $1::regnamespace AND relkind = 'S'
        """,
        PREVIEW_SCHEMA,
    )
    if sequences:
        await connection.execute(f'DROP SEQUENCE {", ".join(row[0] for row in sequences)} RESTRICT')
    if not await schema_empty(connection):
        raise PreviewError('database: unsupported_schema_objects')


async def record_install(connection: asyncpg.Connection, baseline_digest: str) -> None:
    if not await instance_matches(connection, required=True):
        raise PreviewError('database: instance_mismatch')
    await connection.execute(f"COMMENT ON TABLE {PREVIEW_SCHEMA}.alembic_version IS '{baseline_digest}'")
    if await installed_digest(connection) != baseline_digest:
        raise PreviewError('database: baseline_digest_mismatch')


async def finish_initialization(connection: asyncpg.Connection, target: Target) -> None:
    comment = await connection.fetchval('SELECT quote_literal($1::text)', target.schema_comment('complete'))
    await connection.execute(f'COMMENT ON SCHEMA {PREVIEW_SCHEMA} IS {comment}')
