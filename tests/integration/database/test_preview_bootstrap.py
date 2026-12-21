"""Exercise the image's CLI, HTTPS login and catalog routes against disposable services."""

import json

from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from deploy import preview
from deploy import preview_bootstrap as bootstrap
from deploy import preview_target as target
from tests.fixtures.preview_deploy import ROOT, S3_KEY, S3_PASSWORD, git

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from tests.fixtures.preview_deploy import PreviewDeployment

pytestmark = [pytest.mark.integration, pytest.mark.preview]
SCHEMA = preview.PREVIEW_SCHEMA
COMMENT = f"SELECT obj_description('{SCHEMA}'::regnamespace, 'pg_namespace')"


@pytest.fixture(scope='module')
def controller_image() -> Generator[tuple[str, str]]:
    """Build committed sources using the same Dockerfile and platform as Fly."""
    sha = git(ROOT, 'rev-parse', 'HEAD')
    name = f'qarness-preview-test-{uuid4().hex}:local'
    try:
        preview.command(
            'docker',
            'build',
            '--platform',
            'linux/amd64',
            '--build-arg',
            f'BUILD_COMMIT={sha}',
            '--tag',
            name,
            '--file',
            'deploy/controller/Dockerfile',
            '-',
            cwd=ROOT,
            data=preview.command('git', 'archive', sha, cwd=ROOT),
            timeout=600,
        )
        yield name, sha
    finally:
        with suppress(RuntimeError):
            preview.command('docker', 'image', 'rm', name, cwd=ROOT)


@pytest.fixture
def controller_network(preview_deployment: PreviewDeployment) -> Generator[str]:
    """Connect the disposable services to a private Docker network."""
    deployment = preview_deployment
    network = f'qarness-preview-test-{uuid4().hex}'

    def docker(*args: str) -> bytes:
        return preview.command('docker', *args, cwd=ROOT)

    docker('network', 'create', network)
    services = [('preview-database', deployment.server.name), ('preview-s3', deployment.s3_name)]
    try:
        for alias, name in services:
            docker('network', 'connect', '--alias', alias, network, name)
        yield network
    finally:
        for _, name in services:
            with suppress(RuntimeError):
                docker('network', 'disconnect', network, name)
        docker('network', 'rm', network)


@dataclass
class PublicScenario:
    interrupt: str = ''
    logouts: int = 0
    rejected_logins: int = 0


def local_controller(
    deployment: PreviewDeployment, tag: str, image: str, network: str, scenario: PublicScenario
) -> type[bootstrap.LocalImage]:
    """Use the real image with only the target connections redirected."""

    # The fixture commits vary deploy metadata. Reuse the single built image
    # and expose each selected SHA through its normal BUILD_COMMIT setting.
    class Controller(bootstrap.LocalImage):
        def __init__(self, tree: Path, digest: str, environment: dict[str, str]) -> None:
            assert digest == image
            super().__init__(
                tree,
                tag,
                environment
                | {
                    'BUILD_COMMIT': deployment.fly.state()['built']['sha'],
                    'DATABASE_HOST': 'preview-database',
                    'DATABASE_USER': target.PREVIEW_APP_ROLE,
                    'DATABASE_NAME': deployment.target.database,
                    'DATABASE_SSL_CA_FILE': '/run/preview-ca.pem',
                    'S3_ENDPOINT_URL': 'http://preview-s3:8333',
                    'S3_REGION': 'us-east-1',
                    'S3_ACCESS_KEY_ID': S3_KEY,
                    'S3_SECRET_ACCESS_KEY': S3_PASSWORD,
                },
            )

        @contextmanager
        def container(self, script: str, *options: str) -> Generator[str]:
            with super().container(
                script,
                '--network',
                network,
                '--mount',
                f'type=bind,source={deployment.ca},target=/run/preview-ca.pem,readonly',
                *options,
            ) as name:
                inspected = preview.command('docker', 'inspect', name, cwd=ROOT)
                for value in (
                    *deployment.security.items.values(),
                    S3_KEY,
                    S3_PASSWORD,
                    self.environment['JWT_SIGNING_KEY'],
                ):
                    if value.encode() in inspected:
                        pytest.fail('Docker inspect exposed a synthetic credential')
                assert b'"Type": "none"' in inspected
                yield name

        def create_admin(self, email: str, password: str) -> None:
            super().create_admin(email, password)
            if scenario.interrupt == 'admin':
                raise KeyboardInterrupt

    return Controller


@pytest.fixture
def public_scenario(
    preview_deployment: PreviewDeployment,
    controller_image: tuple[str, str],
    controller_network: str,
    monkeypatch: pytest.MonkeyPatch,
) -> PublicScenario:
    """Route the temporary server and the simulated Fly app to the built image."""
    deployment = preview_deployment
    tag, built_sha = controller_image
    deployment.security.items[target.ADMIN_EMAIL] = '-' + deployment.security.items[target.ADMIN_EMAIL]
    image = f'registry.fly.io/{deployment.target.app}@{deployment.fly.state()["digest"]}'
    scenario = PublicScenario()
    accept = bootstrap.accept_public
    request = bootstrap.Console.request

    controller = local_controller(deployment, tag, image, controller_network, scenario)

    def record_request(self: bootstrap.Console, method: str, path: str, *args, **kwargs) -> dict:
        try:
            data = request(self, method, path, *args, **kwargs)
        except preview.PreviewError as error:
            if str(error) == 'public: admin_credentials_rejected (401)':
                scenario.rejected_logins += 1
            raise
        if scenario.interrupt == 'examples' and path.endswith('/tools'):
            raise KeyboardInterrupt
        if self.stage == 'public' and path.endswith('/session'):
            scenario.logouts += 1
        if self.stage == 'public' and scenario.interrupt == 'public' and path.endswith('/me'):
            raise KeyboardInterrupt
        return data

    def public(origin: str, sha: str, email: str, password: str) -> None:
        assert origin == deployment.target.origin
        assert deployment.fly.state()['machines'][0]['state'] == 'started'
        assert not preview.command(
            'docker',
            'ps',
            '-aq',
            '--filter',
            'name=^/qarness-preview-[0-9a-f]{32}$',
            '--filter',
            f'network={controller_network}',
            cwd=ROOT,
        ).strip()
        # Run the public acceptance client against the same image on a new TLS
        # listener, only after the bootstrap listener has been removed.
        environment = bootstrap.app_environment(deployment.repo) | {
            'DATABASE_PASSWORD': deployment.security.items[target.APP_PASSWORD],
            'JWT_SIGNING_KEY': 'fixture-public-signing-key-0000000000000',
        }
        with (
            controller(deployment.repo, image, environment).server() as (loopback, tls),
            monkeypatch.context() as patch,
        ):
            patch.setattr(bootstrap, 'create_default_context', lambda: tls)
            accept(loopback, sha, email, password)

    def checked_command(*args: str, **kwargs) -> bytes:
        assert all(value not in arg for value in deployment.security.items.values() for arg in args)
        return preview.command(*args, **kwargs)

    monkeypatch.setattr(preview, 'LocalImage', controller)
    monkeypatch.setattr(preview, 'accept_public', public)
    monkeypatch.setattr(bootstrap, 'command', checked_command)
    monkeypatch.setattr(bootstrap.Console, 'request', record_request)
    assert (
        preview
        .command(
            'docker',
            'image',
            'inspect',
            tag,
            '--format',
            '{{.Architecture}} {{index .Config.Labels "org.opencontainers.image.revision"}}',
            cwd=ROOT,
        )
        .decode()
        .strip()
        == f'amd64 {built_sha}'
    )

    return scenario


async def catalog_counts(deployment: PreviewDeployment) -> object:
    """Count the complete catalog, including TC-to-Tool links."""
    return await deployment.scalar(
        f"""SELECT ARRAY[
            (SELECT count(*) FROM {SCHEMA}.account WHERE kind = 'human'),
            (SELECT count(*) FROM {SCHEMA}.project),
            (SELECT count(*) FROM {SCHEMA}.sut_target),
            (SELECT count(*) FROM {SCHEMA}.tool),
            (SELECT count(*) FROM {SCHEMA}.tc),
            (SELECT count(*) FROM {SCHEMA}.tc_revision_tool)
        ]"""
    )


async def test_preview_bootstrap_recovers_and_preserves_data(
    preview_deployment: PreviewDeployment,
    controller_network: str,
    public_scenario: PublicScenario,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Interrupt each write boundary and use a new selected commit to recover."""
    deployment = preview_deployment
    scenario = public_scenario

    for boundary, persisted in [
        ('admin', [1, 0, 0, 0, 0, 0]),
        ('examples', [1, 1, 1, 1, 0, 0]),
        ('public', [1, 1, 1, 2, 3, 4]),
    ]:
        scenario.interrupt = boundary
        sha = git(deployment.repo, 'rev-parse', 'HEAD')
        assert await deployment.call(sha, '--reset') == 1
        assert await deployment.scalar(COMMENT) == deployment.target.schema_comment('initializing')
        assert await catalog_counts(deployment) == persisted
        result = capsys.readouterr()
        assert not result.out and result.err == f'{boundary}: interrupted\n'

        scenario.interrupt = ''
        next_sha = deployment.next_commit()
        assert next_sha != sha
        assert await deployment.call(next_sha) == 0
        assert await catalog_counts(deployment) == [1, 1, 1, 2, 3, 4]
        usage = await deployment.scalar(
            f"""SELECT json_object_agg(name, cases) FROM (
                SELECT category.name, count(link.tc_id) AS cases
                FROM {SCHEMA}.tc_category AS category
                LEFT JOIN {SCHEMA}.tc_revision_category AS link ON link.category_id = category.id
                GROUP BY category.name
            ) AS usage"""
        )
        assert isinstance(usage, str)
        assert json.loads(usage) == {'화면': 1, '통신': 2, '계정': 0}
        assert await deployment.scalar(COMMENT) == deployment.target.schema_comment('complete')
        assert capsys.readouterr().out == f'{deployment.target.origin} {next_sha} initialized\n'
        # A later recovery must use a distinct commit even with the same schema.
        (deployment.repo / 'build-proof.txt').write_text(f'after {boundary}')
        git(deployment.repo, 'commit', '-qam', 'fixture recovery')

    await deployment.sql(f"UPDATE {SCHEMA}.project SET name = 'owner-fixture'")
    deployment.s3.put_object(Bucket=deployment.target.bucket, Key='owner-fixture', Body=b'owner data')
    deployment.writes.clear()
    deployment.security.items[target.ADMIN_PASSWORD] = 'Stale password 123!'
    assert await deployment.call() == 1
    output = capsys.readouterr()
    assert not output.out and output.err == 'public: admin_credentials_rejected (401)\n'
    assert scenario.rejected_logins == 1
    assert await deployment.scalar(COMMENT) == deployment.target.schema_comment('complete')
    assert await deployment.scalar(f'SELECT name FROM {SCHEMA}.project') == 'owner-fixture'
    assert (
        deployment.s3.get_object(Bucket=deployment.target.bucket, Key='owner-fixture')['Body'].read() == b'owner data'
    )
    assert deployment.writes == []
    assert scenario.logouts == 4
    assert target.read_marker(deployment.s3, deployment.target) == target.INSTANCE_ID.encode()
    assert not preview.command(
        'docker',
        'ps',
        '-aq',
        '--filter',
        f'network={controller_network}',
        '--filter',
        'name=^/qarness-preview-[0-9a-f]{32}$',
        cwd=ROOT,
    ).strip()
    for value in deployment.security.items.values():
        if value in output.out + output.err + caplog.text:
            pytest.fail('Deployment diagnostics exposed a synthetic credential')
