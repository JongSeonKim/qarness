"""Isolated TLS PostgreSQL for preview access tests."""

import asyncio
import os
import shutil
import subprocess
import time

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import uuid4

import asyncpg
import pytest

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

INSTALLER_PASSWORD = 'fixture-installer-password'
ROOT_PASSWORD = 'fixture-root-password'
DATABASE = 'preview_test'


@dataclass(frozen=True)
class PreviewPostgres:
    name: str
    port: int
    ca: Path
    wrong_ca: Path

    async def connect(self, user: str, password: str, *, ssl: bool = False) -> asyncpg.Connection:
        """Use only this disposable PostgreSQL server."""
        return await asyncpg.connect(
            host='127.0.0.1', port=self.port, user=user, password=password, database=DATABASE, ssl=ssl, timeout=3
        )


def _certificates(directory: Path) -> None:
    def openssl(*args: str) -> None:
        subprocess.run(['openssl', *args], cwd=directory, capture_output=True, check=True, timeout=15)

    for ca in ('ca', 'wrong-ca'):
        openssl(
            'req',
            '-x509',
            '-newkey',
            'rsa:2048',
            '-nodes',
            '-days',
            '1',
            '-subj',
            f'/CN={ca}',
            '-keyout',
            f'{ca}.key',
            '-out',
            f'{ca}.pem',
            '-addext',
            'basicConstraints=critical,CA:TRUE',
        )
    openssl(
        'req', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=localhost', '-keyout', 'server.key', '-out', 'server.csr'
    )
    (directory / 'server.ext').write_text(
        'subjectAltName=DNS:localhost,DNS:preview-database\nextendedKeyUsage=serverAuth\n'
    )
    openssl(
        'x509',
        '-req',
        '-in',
        'server.csr',
        '-CA',
        'ca.pem',
        '-CAkey',
        'ca.key',
        '-CAcreateserial',
        '-days',
        '1',
        '-extfile',
        'server.ext',
        '-out',
        'server.pem',
    )


@pytest.fixture
async def preview_postgres(tmp_path: Path, postgres_enabled: None) -> AsyncGenerator[PreviewPostgres]:
    """Start a dedicated server that accepts both verified TLS and plain sessions."""
    if not shutil.which('docker') or not shutil.which('openssl'):
        pytest.skip('preview TLS tests require Docker and OpenSSL')

    def docker(*args: str, check: bool = True) -> str:
        return subprocess.run(
            ['docker', *args],
            env=os.environ | {'POSTGRES_PASSWORD': ROOT_PASSWORD},
            capture_output=True,
            text=True,
            check=check,
            timeout=60,
        ).stdout.strip()

    _certificates(tmp_path)
    name = f'qarness-preview-tls-{uuid4().hex[:12]}'
    try:
        docker(
            'run',
            '--detach',
            '--rm',
            '--name',
            name,
            '--publish',
            '127.0.0.1::5432',
            '--env',
            'POSTGRES_USER=fixture_root',
            '--env',
            f'POSTGRES_DB={DATABASE}',
            '--env',
            'POSTGRES_PASSWORD',
            '--mount',
            f'type=bind,source={tmp_path},target=/tls,readonly',
            '--entrypoint',
            'bash',
            'postgres:17',
            '-ec',
            'install -o postgres -g postgres -m 600 /tls/server.key /tmp/server.key\n'
            'install -o postgres -g postgres -m 644 /tls/server.pem /tmp/server.pem\n'
            'exec docker-entrypoint.sh postgres -c ssl=on -c ssl_key_file=/tmp/server.key '
            '-c ssl_cert_file=/tmp/server.pem -c timezone=Asia/Tokyo',
        )
        port = int(docker('port', name, '5432/tcp').rsplit(':', 1)[1])
        server = PreviewPostgres(name, port, tmp_path / 'ca.pem', tmp_path / 'wrong-ca.pem')
        deadline = time.monotonic() + 25
        while True:
            try:
                root = await server.connect('fixture_root', ROOT_PASSWORD)
                break
            except OSError, asyncpg.PostgresConnectionError, asyncpg.CannotConnectNowError:
                if time.monotonic() >= deadline:
                    pytest.fail('Temporary TLS PostgreSQL did not become ready')
                await asyncio.sleep(0.2)
        try:
            await root.execute(
                f"""
                CREATE ROLE postgres LOGIN CREATEROLE CREATEDB BYPASSRLS PASSWORD '{INSTALLER_PASSWORD}';
                ALTER DATABASE {DATABASE} OWNER TO postgres;
                CREATE ROLE anon;
                CREATE ROLE authenticated;
                CREATE ROLE bystander;
                CREATE SCHEMA storage;
                CREATE TABLE storage.buckets (id text PRIMARY KEY, public boolean NOT NULL);
                INSERT INTO storage.buckets VALUES ('qarness-preview-evidence', false);
                GRANT USAGE ON SCHEMA storage TO postgres;
                GRANT SELECT ON storage.buckets TO postgres;
                """
            )
        finally:
            await root.close()
        yield server
    finally:
        docker('rm', '--force', name, check=False)
