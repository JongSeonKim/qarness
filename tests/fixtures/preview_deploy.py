"""Run the preview command with isolated Git, TLS PostgreSQL, S3 and flyctl."""

import asyncio
import io
import json
import os
import sys
import tarfile
import time

from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from subprocess import run
from typing import TYPE_CHECKING
from unittest.mock import Mock
from uuid import uuid4

import asyncpg
import boto3
import pytest

from botocore.config import Config
from botocore.exceptions import ClientError, ConnectionClosedError, EndpointConnectionError

from deploy import preview, preview_bootstrap, preview_target
from tests.fixtures.preview_postgres import DATABASE, INSTALLER_PASSWORD
from tests.support.preview_fly import FakeFly
from tests.support.preview_security import FakeSecurity

if TYPE_CHECKING:
    from collections.abc import Generator

    from mypy_boto3_s3 import S3Client

    from tests.fixtures.preview_postgres import PreviewPostgres

ROOT = Path(__file__).resolve().parents[2]
BUCKET = 'qarness-preview-evidence'
OUTSIDE_BUCKET = 'qarness-preview-outside'
PUBLIC_MARKER = 'owner-evidence'
CONTROLLER_DOCKERFILE = Path('deploy/controller/Dockerfile')
S3_KEY = 'qarness-web-loopback'
S3_PASSWORD = 'qarness-web-loopback-s3'


@pytest.fixture
def deployment_repo(tmp_path: Path) -> Path:
    """Create committed sources and an origin/dev that has to be fetched."""
    repo = tmp_path / 'source'
    repo.mkdir()
    paths = ['backend', 'pyproject.toml', 'uv.lock', 'README.md']
    git_archive = preview.command('git', 'archive', 'HEAD', *paths, cwd=ROOT)
    with tarfile.open(fileobj=io.BytesIO(git_archive), mode='r:') as tar:
        tar.extractall(repo, filter='data')
    config = repo / preview.CONFIG_FILE
    config.parent.mkdir()
    config.write_bytes((ROOT / preview.CONFIG_FILE).read_bytes())
    (repo / CONTROLLER_DOCKERFILE).parent.mkdir()
    (repo / CONTROLLER_DOCKERFILE).write_bytes((ROOT / CONTROLLER_DOCKERFILE).read_bytes())
    (repo / preview.CA_FILE).write_bytes((ROOT / preview.CA_FILE).read_bytes())
    (repo / preview_bootstrap.DATA_FILE).write_bytes((ROOT / preview_bootstrap.DATA_FILE).read_bytes())
    (repo / 'build-proof.txt').write_text('committed')
    git(repo, 'init', '--quiet', '-b', 'dev')
    git(repo, 'config', 'user.name', 'Preview Fixture')
    git(repo, 'config', 'user.email', 'preview-fixture@example.invalid')
    git(repo, 'config', 'core.hooksPath', '/dev/null')
    git(repo, 'config', 'commit.gpgsign', 'false')
    git(repo, 'remote', 'add', 'origin', str(repo))
    git(repo, 'add', '.')
    git(repo, 'commit', '--quiet', '-m', 'fixture source')
    return repo


def git(repo: Path, *args: str) -> str:
    """Run Git within the test repository and return its output."""
    return preview.command('git', *args, cwd=repo).decode().strip()


@pytest.fixture
def preview_s3(tmp_path: Path) -> Generator[tuple[S3Client, str]]:
    """Start test-only SeaweedFS with a randomly allocated loopback port."""
    name = f'qarness-preview-s3-{uuid4().hex[:12]}'
    config = tmp_path / 's3.json'
    identity = json.loads((ROOT / 'deploy/seaweedfs-loopback.json').read_bytes())
    identity['identities'][0]['actions'].append('Admin')
    config.write_text(json.dumps(identity))

    def docker(*args: str, check: bool = True) -> str:
        return run(['docker', *args], capture_output=True, text=True, check=check, timeout=60).stdout.strip()

    try:
        docker(
            'run',
            '--detach',
            '--rm',
            '--name',
            name,
            '--publish',
            '127.0.0.1::8333',
            '--mount',
            f'type=bind,source={config},target=/etc/seaweedfs/s3.json,readonly',
            'chrislusf/seaweedfs:4.53',
            'mini',
            '-dir=/data',
            '-s3.autoCreateBucket=false',
            '-s3.config=/etc/seaweedfs/s3.json',
        )
        port = docker('port', name, '8333/tcp').rsplit(':', 1)[1]
        client = boto3.client(
            's3',
            endpoint_url=f'http://127.0.0.1:{port}',
            region_name='us-east-1',
            aws_access_key_id=S3_KEY,
            aws_secret_access_key=S3_PASSWORD,
            config=Config(connect_timeout=2, read_timeout=2, retries={'total_max_attempts': 1}),
        )
        try:
            deadline = time.monotonic() + 15
            while True:
                try:
                    client.create_bucket(Bucket=BUCKET)
                    client.create_bucket(Bucket=OUTSIDE_BUCKET)
                    break
                except ConnectionClosedError, EndpointConnectionError, ClientError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.15)
            client.put_object(Bucket=OUTSIDE_BUCKET, Key='sentinel', Body=b'outside')
            yield client, name
        finally:
            client.close()
    finally:
        docker('rm', '--force', name, check=False)


@dataclass
class PreviewDeployment:
    server: PreviewPostgres
    repo: Path
    target: preview_target.Target
    s3: S3Client
    s3_name: str
    fly: FakeFly
    security: FakeSecurity
    writes: list[str]
    ca: Path
    database_host: str = 'localhost'

    async def call(self, *args: str) -> int:
        return await asyncio.to_thread(preview.main, list(args), executable=str(self.fly.executable))

    async def sql(self, statement: str) -> None:
        installer = await self.server.connect('postgres', INSTALLER_PASSWORD)
        try:
            await installer.execute(statement)
        finally:
            await installer.close()

    async def scalar(self, statement: str) -> object:
        installer = await self.server.connect('postgres', INSTALLER_PASSWORD)
        try:
            return await installer.fetchval(statement)
        finally:
            await installer.close()

    async def add_owner_data(self) -> None:
        await self.sql(f"INSERT INTO {preview.PREVIEW_SCHEMA}.role VALUES ('owner-fixture')")
        self.s3.put_object(Bucket=BUCKET, Key=PUBLIC_MARKER, Body=b'owner data')

    async def owner_data(self) -> tuple[object, bool]:
        value = await self.scalar(f"SELECT code FROM {preview.PREVIEW_SCHEMA}.role WHERE code = 'owner-fixture'")
        keys = {item['Key'] for item in self.s3.list_objects_v2(Bucket=BUCKET).get('Contents', [])}
        return value, PUBLIC_MARKER in keys

    def next_commit(self, *, baseline_changes: bool = False) -> str:
        (self.repo / 'build-proof.txt').write_text('next commit')
        if baseline_changes:
            path = self.repo / preview.BASELINE
            path.write_bytes(path.read_bytes() + b'\n# Fixture baseline change.\n')
        git(self.repo, 'add', 'build-proof.txt', str(preview.BASELINE))
        git(self.repo, 'commit', '--quiet', '-m', 'next fixture source')
        return git(self.repo, 'rev-parse', 'HEAD')


@pytest.fixture
def preview_deployment(
    preview_postgres: PreviewPostgres,
    preview_s3: tuple[S3Client, str],
    deployment_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> PreviewDeployment:
    """Route every external operation to a fixture, with no executable-name fallback."""
    server = preview_postgres
    repo = deployment_repo
    ref = 'abcdefghijklmnopqrst'
    config_path = repo / preview.CONFIG_FILE
    source_ref = preview_target.read_target(config_path).ref
    config_path.write_text(config_path.read_text().replace(source_ref, ref))
    git(repo, 'add', str(preview.CONFIG_FILE))
    git(repo, 'commit', '--quiet', '-m', 'use a synthetic Supabase project')
    source_target = preview_target.read_target(config_path)
    target = replace(source_target, database=DATABASE)
    fly = FakeFly(tmp_path, target.app, target.machine_env)
    security = FakeSecurity(INSTALLER_PASSWORD)
    # Generated app credentials are unique per fixture and the Fly fake never persists a generated secret.
    fly.update(
        forbidden=list(security.items.values()),
        expected_secrets={
            'S3_ACCESS_KEY_ID': security.items[preview_target.S3_KEY_ID],
            'S3_SECRET_ACCESS_KEY': security.items[preview_target.S3_SECRET],
        },
    )
    writes: list[str] = []
    s3, s3_name = preview_s3
    deployment = PreviewDeployment(server, repo, target, s3, s3_name, fly, security, writes, server.ca)
    for operation in ('PutObject', 'DeleteObject', 'DeleteObjects'):
        s3.meta.events.register(f'before-call.s3.{operation}', lambda model, **_: writes.append(model.name))

    real_read_target = preview.read_target
    real_connect = asyncpg.connect
    real_command = preview.command
    real_export = preview.export_commit

    def export(revision: str | None, tree: Path) -> str:
        sha = real_export(revision, tree)
        (tree / preview.CA_FILE).write_bytes(deployment.ca.read_bytes())
        return sha

    def read_target(path: Path) -> preview_target.Target:
        return replace(real_read_target(path), database=DATABASE)

    async def connect(**kwargs: object) -> asyncpg.Connection:
        role, _, ref = str(kwargs['user']).partition('.')
        assert ref == target.ref and kwargs['host'] == target.host and kwargs['port'] == 5432
        return await real_connect(
            host=deployment.database_host,
            port=server.port,
            user=role,
            database=DATABASE,
            password=str(kwargs['password']),
            ssl=kwargs['ssl'],
            timeout=3,
        )

    def command(
        *args: str,
        cwd: Path,
        data: bytes = b'',
        env: dict[str, str] | None = None,
        timeout: int = 60,
        merge_output: bool = False,
    ) -> bytes:
        assert all(value not in arg for value in security.items.values() for arg in args)
        if args[:2] == (sys.executable, '-c'):
            assert env is not None
            assert env['DATABASE_HOST'] == target.host and env['DATABASE_USER'] == f'postgres.{target.ref}'
            assert env['DATABASE_PASSWORD'] == INSTALLER_PASSWORD
            env = env | {'DATABASE_HOST': 'localhost', 'DATABASE_PORT': str(server.port), 'DATABASE_USER': 'postgres'}
            assert env['DATABASE_SSL_CA_FILE'] == str(cwd / preview.CA_FILE)
        if args[0] == str(fly.executable) and args[1:3] == ('secrets', 'import'):
            assert security.items[preview_target.APP_PASSWORD].encode() in data
            assert INSTALLER_PASSWORD.encode() not in data
        if args[0] == 'git':
            env = dict(os.environ) | {'GIT_CONFIG_NOSYSTEM': '1'}
        return real_command(*args, cwd=cwd, data=data, env=env, timeout=timeout, merge_output=merge_output)

    # The destructive target tests exercise PostgreSQL, S3 and the Fly process.
    # Container and HTTP boundaries get separate coverage against the real image.
    monkeypatch.setattr(preview, 'check_local_docker', Mock(return_value='unix:///fixture/docker.sock'))
    monkeypatch.setattr(preview, 'pull_image', Mock(side_effect=lambda *_, **__: nullcontext()))
    monkeypatch.setattr(preview, 'LocalImage', Mock())
    monkeypatch.setattr(preview, 'accept_public', Mock())
    monkeypatch.setattr(preview, 'ROOT', repo)
    monkeypatch.setattr(preview, 'export_commit', export)
    monkeypatch.setattr(preview, 'run_selected', preview.selected_main)
    monkeypatch.setattr(preview, 'read_target', read_target)
    monkeypatch.setattr(preview, 'command', command)
    monkeypatch.setattr(preview_target, 'run', security)
    monkeypatch.setattr(
        preview_target, 'asyncpg', Mock(wraps=asyncpg, connect=connect, PostgresError=asyncpg.PostgresError)
    )
    # The fixture owns the loopback client for inspection across command invocations.
    monkeypatch.setattr(preview, 'storage_client', lambda *_: Mock(wraps=s3, close=Mock()))
    return deployment
