"""Build and deploy a committed tree to the dedicated owner preview."""

import argparse
import asyncio
import io
import json
import logging
import os
import re
import secrets
import sys
import tarfile

from contextlib import ExitStack, suppress
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Never, TypedDict

from backend.database.connection import configure_database_session, verified_database_tls
from deploy.preview_bootstrap import (
    DATA_FILE,
    LocalImage,
    accept_public,
    app_environment,
    check_local_docker,
    pull_image,
    validate_admin,
)
from deploy.preview_target import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    APP_PASSWORD,
    BASELINE,
    CA_FILE,
    CONFIG_FILE,
    INSTALLER_PASSWORD,
    INSTALLER_ROLE,
    INSTANCE_ID,
    PREVIEW_SCHEMA,
    S3_KEY_ID,
    S3_SECRET,
    Keychain,
    PreviewError,
    begin_initialization,
    bucket_empty,
    check_app_login,
    check_database,
    clear_bucket,
    clear_schema,
    command,
    connect_database,
    finish_initialization,
    installed_digest,
    read_marker,
    read_target,
    record_install,
    stage,
    storage_client,
    write_marker,
)

if TYPE_CHECKING:
    from ssl import SSLContext

    from asyncpg import Connection
    from mypy_boto3_s3 import S3Client

    from deploy.preview_target import Target, TargetState

ROOT = Path(__file__).resolve().parent.parent
LOCK_SQL = "SELECT pg_try_advisory_lock(hashtextextended('qarness-preview', 0))"
INSTALL_LOCK_SQL = "SELECT pg_try_advisory_xact_lock(hashtextextended('qarness-preview-install', 0))"


class MachineConfig(TypedDict):
    env: dict[str, str]
    services: list[dict[str, object]]


class Machine(TypedDict):
    id: str
    state: str
    region: str
    config: MachineConfig
    image_ref: dict[str, str]


class CommandParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.exit(2, 'preview: invalid_arguments\n')


def export_commit(revision: str | None, tree: Path) -> str:
    if revision is None:
        command('git', 'fetch', '--no-tags', 'origin', '+refs/heads/dev:refs/remotes/origin/dev', cwd=ROOT)
        revision = 'origin/dev'
    sha = (
        command('git', 'rev-parse', '--verify', '--end-of-options', f'{revision}^{{commit}}', cwd=ROOT).decode().strip()
    )
    if not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise PreviewError('source: invalid_sha')
    archive = command('git', 'archive', '--format=tar', sha, cwd=ROOT)
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:') as tar:
        tar.extractall(tree, filter='data')
    return sha


class Fly:
    def __init__(self, executable: str, tree: Path, target: Target) -> None:
        self.executable = executable
        self.tree = tree
        self.target = target

    def call(self, *args: str, data: bytes = b'', timeout: int = 60, merge_output: bool = False) -> bytes:
        return command(self.executable, *args, cwd=self.tree, data=data, timeout=timeout, merge_output=merge_output)

    def verified_machines(self) -> list[Machine]:
        with stage('fly_target'):
            apps = json.loads(self.call('apps', 'list', '--json'))
            if sum(app['Name'] == self.target.app for app in apps) != 1:
                raise PreviewError('fly_target: app_mismatch')
            return self.machines()

    def machines(self) -> list[Machine]:
        machines: list[Machine] = json.loads(self.call('machine', 'list', '--app', self.target.app, '--json'))
        if len(machines) > 1:
            raise PreviewError('fly_target: machine_count_mismatch')
        for machine in machines:
            config = machine['config']
            if (
                not re.fullmatch(r'[0-9a-f]+', machine['id'])
                or machine['region'] != 'nrt'
                or any(config['env'].get(key) != value for key, value in self.target.machine_env.items())
                or not config['services']
                or any(service.get('autostart') is not False for service in config['services'])
            ):
                raise PreviewError('fly_target: machine_mismatch')
        return machines

    def build(self, sha: str) -> str:
        output = self.call(
            'deploy',
            '--app',
            self.target.app,
            '--config',
            str(CONFIG_FILE),
            '--remote-only',
            '--build-only',
            '--push',
            '--build-arg',
            f'BUILD_COMMIT={sha}',
            '--yes',
            timeout=1200,
            merge_output=True,
        )
        repository = f'registry.fly.io/{self.target.app}'
        image_pattern = rb'^image: (' + re.escape(repository.encode()) + rb':[\w.-]+)(?:@(sha256:[0-9a-f]{64}))?\r?$'
        summaries = set(re.findall(image_pattern, output, re.MULTILINE))
        if len(summaries) != 1:
            raise PreviewError('build: image_digest_missing')
        tag, summary_digest = summaries.pop()
        # Depot emits the same pushed manifest when the push starts and when it finishes.
        manifest_pattern = rb'^#\d+ pushing manifest for ' + re.escape(tag) + rb'@(sha256:[0-9a-f]{64})(?=\s|$)'
        digests = set(re.findall(manifest_pattern, output, re.MULTILINE))
        if summary_digest:
            digests.add(summary_digest)
        if not digests:
            raise PreviewError('build: image_digest_missing')
        if len(digests) != 1:
            raise PreviewError('build: image_digest_conflict')
        return f'{repository}@{digests.pop().decode()}'

    def stop(self, machines: list[Machine]) -> None:
        for machine in machines:
            if machine['state'] != 'stopped':
                self.call('machine', 'stop', machine['id'], '--app', self.target.app, '--wait-timeout', '30s')

    def stage_secrets(self, data: bytes) -> None:
        self.call('secrets', 'import', '--stage', '--app', self.target.app, data=data)

    def deploy(self, image: str) -> None:
        self.call(
            'deploy',
            '--app',
            self.target.app,
            '--config',
            str(CONFIG_FILE),
            '--ha=false',
            '--image',
            image,
            '--env',
            f'PUBLIC_ORIGIN={self.target.origin}',
            '--env',
            f'CORS_ALLOWED_ORIGINS={json.dumps([self.target.origin], separators=(",", ":"))}',
            '--yes',
            timeout=600,
        )
        machines = self.machines()
        digest = image.rsplit('@', 1)[1]
        if len(machines) != 1 or machines[0]['image_ref']['digest'] != digest:
            raise PreviewError('deploy: machine_image_mismatch')
        machine = machines[0]
        # Fly can preserve the stopped state when it updates a stopped Machine.
        if machine['state'] == 'stopped':
            self.call('machine', 'start', machine['id'], '--app', self.target.app, '--wait', timeout=360)
            machines = self.machines()
        if len(machines) != 1 or (machines[0]['id'], machines[0]['state'], machines[0]['image_ref']['digest']) != (
            machine['id'],
            'started',
            digest,
        ):
            raise PreviewError('deploy: machine_not_running')


def encode_secrets(password: str, signing_key: str, key_id: str, secret: str) -> bytes:
    values = {
        'DATABASE_PASSWORD': password,
        'JWT_SIGNING_KEY': signing_key,
        'S3_ACCESS_KEY_ID': key_id,
        'S3_SECRET_ACCESS_KEY': secret,
    }
    if any(not re.fullmatch(r'[^\x00-\x1f\x7f\x27\\]+', value) for value in values.values()):
        raise PreviewError('secrets: invalid_value')
    return ''.join(f"{key}='{value}'\n" for key, value in values.items()).encode()


# Run the archived project's Alembic and seed checks under its locked dependencies.
# A child left running after its parent exits must finish before another reset.
INSTALL_SCRIPT = """
import asyncio
import os

from contextlib import suppress

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from backend.core.entry_gate import EntryState, database_state
from backend.database.db import async_db_session, async_engine

def install(connection):
    config = Config(toml_file='pyproject.toml', attributes={'connection': connection})
    command.upgrade(config, 'head')
    command.check(config)

async def run():
    try:
        async with async_engine.begin() as connection:
            if not await connection.scalar(text(os.environ['QARNESS_PREVIEW_INSTALL_LOCK_SQL'])):
                raise SystemExit(1)
            owner = await connection.scalar(text(\"\"\"
                SELECT EXISTS (
                    SELECT FROM pg_locks
                    WHERE locktype = 'advisory' AND granted AND pid = :pid AND objsubid = 1
                        AND classid = ((hashtextextended('qarness-preview', 0) >> 32) & 4294967295)::oid
                        AND objid = (hashtextextended('qarness-preview', 0) & 4294967295)::oid
                )
            \"\"\"), {'pid': int(os.environ['QARNESS_PREVIEW_INSTALLER_PID'])})
            if not owner:
                raise SystemExit(1)
            await connection.run_sync(install)
        async with async_db_session() as session:
            if await database_state(session) != EntryState.ADMIN_REQUIRED:
                raise SystemExit(1)
    finally:
        with suppress(Exception):
            await async_engine.dispose()

asyncio.run(run())
"""


def subprocess_environment() -> dict[str, str]:
    return {name: os.environ[name] for name in ('PATH', 'HOME', 'TMPDIR') if name in os.environ} | {
        'PYTHONDONTWRITEBYTECODE': '1'
    }


async def migrate(connection: Connection, tree: Path, target: Target, installer_password: str, sha: str) -> None:
    # Dependencies are already installed. Only this Python process receives the password.
    env = subprocess_environment()
    env.update(
        DATABASE_HOST=target.host,
        DATABASE_PORT='5432',
        DATABASE_USER=f'{INSTALLER_ROLE}.{target.ref}',
        DATABASE_PASSWORD=installer_password,
        DATABASE_NAME=target.database,
        DATABASE_SCHEMA=PREVIEW_SCHEMA,
        DATABASE_SSL_CA_FILE=str(tree / CA_FILE),
        INSTANCE_ID=INSTANCE_ID,
        BUILD_COMMIT=sha,
        DEPLOYMENT_CHANNEL='test',
        LOG_FILE_ENABLE='false',
        QARNESS_PREVIEW_INSTALLER_PID=str(await connection.fetchval('SELECT pg_backend_pid()')),
        QARNESS_PREVIEW_INSTALL_LOCK_SQL=INSTALL_LOCK_SQL,
    )
    command(sys.executable, '-c', INSTALL_SCRIPT, cwd=tree, env=env, timeout=300)


async def verify_target(
    connection: Connection, client: S3Client, fly: Fly, target: Target, app_password: str | None, tls: SSLContext
) -> tuple[TargetState, bool, list[Machine]]:
    machines = fly.verified_machines()
    with stage('database'):
        state, role_exists = await check_database(connection, target, app_password, tls)
    with stage('storage'):
        client.head_bucket(Bucket=target.bucket)
        marker = read_marker(client, target)
        if state in ('fresh', 'prepared'):
            if machines or marker is not None or not bucket_empty(client, target):
                raise PreviewError('target: first_install_not_empty')
        elif marker != INSTANCE_ID.encode() and (marker is not None or state == 'complete'):
            raise PreviewError('storage: instance_mismatch')
    return state, role_exists, machines


async def deploy_preview(tree: Path, sha: str, *, reset: bool, executable: str) -> tuple[str, str]:
    with stage('config'):
        target = read_target(tree / CONFIG_FILE)
        baseline_digest = sha256((tree / BASELINE).read_bytes()).hexdigest()
        fly = Fly(executable, tree, target)
    with stage('tls'):
        tls = verified_database_tls(tree / CA_FILE)
    with stage('keychain'):
        keychain = Keychain()
        installer_password = keychain.require(INSTALLER_PASSWORD)
        app_password = keychain.read(APP_PASSWORD)
        key_id = keychain.require(S3_KEY_ID)
        secret = keychain.require(S3_SECRET)
        email = keychain.require(ADMIN_EMAIL)
        admin_password = keychain.require(ADMIN_PASSWORD)
    with stage('admin_input'):
        email = validate_admin(email, admin_password)
    with stage('database'):
        connection = await connect_database(target, INSTALLER_ROLE, installer_password, tls)
    try:
        with stage('database'):
            await configure_database_session(connection, PREVIEW_SCHEMA)
            if not await connection.fetchval(LOCK_SQL) or not await connection.fetchval(INSTALL_LOCK_SQL):
                raise PreviewError('database: target_busy')
        with stage('storage'):
            client = storage_client(target, key_id, secret)
        image_cleanup = ExitStack()
        try:
            state, role_exists, machines = await verify_target(connection, client, fly, target, app_password, tls)
            with stage('database'):
                reinstall = reset or state != 'complete' or await installed_digest(connection) != baseline_digest
            with stage('local_image'):
                docker_host = check_local_docker(tree) if reinstall else None
            with stage('build'):
                image = fly.build(sha)

            if docker_host is not None:
                with stage('local_image'):
                    image_cleanup.enter_context(
                        pull_image(tree, fly.executable, image, subprocess_environment(), host=docker_host)
                    )

            # Revalidate after preparing the image, including the connection holding the session lock.
            current_state, current_role, current_machines = await verify_target(
                connection, client, fly, target, app_password, tls
            )
            if (current_state, current_role) != (state, role_exists) or (
                [machine['id'] for machine in current_machines] != [machine['id'] for machine in machines]
            ):
                raise PreviewError('target: changed_during_build')
            machines = current_machines

            if reinstall:
                with stage('stop'):
                    fly.stop(machines)
                verified_state, verified_role, stopped = await verify_target(
                    connection, client, fly, target, app_password, tls
                )
                if (
                    (verified_state, verified_role) != (state, role_exists)
                    or [m['id'] for m in stopped] != [m['id'] for m in machines]
                    or any(m['state'] != 'stopped' for m in stopped)
                ):
                    raise PreviewError('stop: target_changed_or_running')
                password = app_password or secrets.token_hex(32)
                with stage('secrets'):
                    signing_key = secrets.token_hex(32)
                    staged = encode_secrets(password, signing_key, key_id, secret)
                    environment = app_environment(tree) | {
                        'DATABASE_PASSWORD': password,
                        'JWT_SIGNING_KEY': signing_key,
                        'S3_ACCESS_KEY_ID': key_id,
                        'S3_SECRET_ACCESS_KEY': secret,
                    }
                with stage('initialize'):
                    if app_password is None:
                        keychain.store_app_password(password)
                    await begin_initialization(
                        connection, target, state, role_exists=role_exists, app_password=password
                    )
                    await check_app_login(connection, target, password, tls)
                with stage('clear'):
                    # Test RESTRICT before deleting objects. PostgreSQL commits the drop
                    # only after storage has been emptied and the marker removed.
                    async with connection.transaction():
                        await clear_schema(connection)
                        clear_bucket(client, target)
                with stage('install'):
                    await migrate(connection, tree, target, installer_password, sha)
                    await record_install(connection, baseline_digest)
                    write_marker(client, target)
                local = LocalImage(tree, image, environment)
                with stage('admin'):
                    local.create_admin(email, admin_password)
                with stage('examples'):
                    local.register_examples(sha, email, admin_password, json.loads((tree / DATA_FILE).read_bytes()))
                image_cleanup.close()
                with stage('secrets'):
                    fly.stage_secrets(staged)

            with stage('deploy'):
                fly.deploy(image)
            with stage('public'):
                accept_public(target.origin, sha, email, admin_password)
            if reinstall:
                with stage('complete'):
                    await finish_initialization(connection, target)
            return target.origin, 'initialized' if reinstall else 'image_replaced'
        finally:
            image_cleanup.close()
            with suppress(Exception):
                client.close()
    finally:
        with suppress(Exception):
            await connection.close()


def selected_main(tree: Path, sha: str, *, reset: bool, executable: str) -> int:
    previous_logging = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        origin, result = asyncio.run(deploy_preview(tree, sha, reset=reset, executable=executable))
    except PreviewError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('preview: interrupted', file=sys.stderr)
        return 1
    except Exception:
        print('preview: failed', file=sys.stderr)
        return 1
    finally:
        logging.disable(previous_logging)
    print(f'{origin} {sha} {result}')
    return 0


# The replacement process owns the temporary tree once exec succeeds.
SELECTED_SCRIPT = """
import sys
from pathlib import Path
from shutil import rmtree
from signal import SIGINT, SIGTERM, signal

def interrupt(*_):
    raise KeyboardInterrupt

signal(SIGINT, interrupt)
signal(SIGTERM, interrupt)
tree = Path.cwd()
try:
    from deploy.preview import selected_main

    raise SystemExit(selected_main(tree, sys.argv[1], reset=sys.argv[2] == "1", executable=sys.argv[3]))
finally:
    rmtree(tree.parent, ignore_errors=True)
"""


def run_selected(tree: Path, sha: str, *, reset: bool, executable: str) -> Never:
    environment = tree.parent / 'venv'
    env = subprocess_environment()
    with stage('dependencies'):
        command(
            'uv',
            'sync',
            '--locked',
            '--no-default-groups',
            '--no-editable',
            cwd=tree,
            env=env | {'UV_PROJECT_ENVIRONMENT': str(environment)},
            timeout=300,
        )
    python = str(environment / 'bin/python')
    cwd = Path.cwd()
    with stage('source'):
        os.chdir(tree)
        try:
            os.execve(python, [python, '-c', SELECTED_SCRIPT, sha, str(int(reset)), executable], env)
        finally:
            os.chdir(cwd)


def main(argv: list[str] | None = None, *, executable: str) -> int:
    parser = CommandParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('commit', nargs='?', help='Commit to deploy (default: latest origin/dev)')
    parser.add_argument('--reset', action='store_true', help='Reinstall the verified preview schema and bucket')
    args = parser.parse_args(argv)
    try:
        with TemporaryDirectory(prefix='qarness-preview-') as directory:
            tree = Path(directory) / 'source'
            tree.mkdir()
            with stage('source'):
                sha = export_commit(args.commit, tree)
            return run_selected(tree, sha, reset=args.reset, executable=executable)
    except PreviewError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('preview: interrupted', file=sys.stderr)
        return 1
    except Exception:
        print('preview: failed', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main(executable='flyctl'))
