import os
import sys

from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
from pathlib import Path
from select import select
from signal import SIGINT, SIGTERM, Signals
from ssl import SSLCertVerificationError
from subprocess import PIPE, Popen, run
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, Mock, call
from urllib.error import HTTPError, URLError

import pytest

from botocore.awsrequest import AWSResponse
from botocore.compat import HTTPHeaders
from botocore.httpsession import URLLib3Session

from deploy import preview, preview_bootstrap, preview_target
from tests.fixtures.preview_deploy import git
from tests.support.preview_security import FakeSecurity

if TYPE_CHECKING:
    from botocore.awsrequest import AWSPreparedRequest

pytestmark = [pytest.mark.unit, pytest.mark.preview]


@pytest.mark.parametrize(
    ('failure', 'reason'),
    [
        ('http', 'sut_failed (503)'),
        ('connect', 'connection_failed'),
        ('tls', 'tls_verification_failed'),
        ('body_read', 'connection_failed (200)'),
    ],
)
def test_console_reports_only_safe_failure_details(monkeypatch: pytest.MonkeyPatch, failure: str, reason: str) -> None:
    """Report HTTP status or a fixed connection error without leaking response details."""
    console = preview_bootstrap.Console('https://fixture.invalid', 'examples')
    headers = Message()
    headers['Retry-After'] = 'private-header'
    open_request = Mock()
    if failure == 'http':
        open_request.side_effect = HTTPError(console.origin, 503, 'private-message', headers, BytesIO(b'private-body'))
    elif failure == 'tls':
        open_request.side_effect = URLError(SSLCertVerificationError('private-certificate-detail'))
    elif failure == 'body_read':
        response = MagicMock(status=200)
        response.__enter__.return_value = response
        response.read.side_effect = IncompleteRead(b'private-body')
        open_request.return_value = response
    else:
        open_request.side_effect = URLError(ConnectionRefusedError('private-connection-detail'))
    monkeypatch.setattr(console.opener, 'open', open_request)

    with pytest.raises(preview.PreviewError) as captured:
        console.request('POST', '/api/v1/console/projects/demo/sut-targets', 200, 'sut_failed', body={})

    assert str(captured.value) == f'examples: {reason}'
    open_request.assert_called_once()


def test_keychain_detects_unsaved_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail before changing the database if the Keychain write did not persist."""
    security = FakeSecurity('synthetic-installer-secret')
    security.ignore_write = True
    monkeypatch.setattr(preview_target, 'run', security)

    with pytest.raises(preview.PreviewError, match=r'^keychain: write_failed$'):
        preview.Keychain().store_app_password('a' * 64)


@pytest.mark.parametrize(
    ('setting', 'replacement'),
    [
        ('DATABASE_USER', 'qarness_preview_app.abcdefghijklmnopqrst'),
        ('S3_ENDPOINT_URL', 'https://abcdefghijklmnopqrst.storage.supabase.co/storage/v1/s3'),
        ('DEPLOYMENT_CHANNEL', 'production'),
        ('DATABASE_SCHEMA', 'public'),
        ('DATABASE_NAME', 'other'),
        ('INSTANCE_ID', 'other'),
        ('DATABASE_HOST', 'other.example.org'),
    ],
)
def test_preview_config_mismatch(
    setting: str, replacement: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject a contradictory committed target before reading credentials or reaching a server."""
    source = preview.ROOT / preview.CONFIG_FILE

    def export(_commit: str | None, tree: Path) -> str:
        path = tree / preview.CONFIG_FILE
        path.parent.mkdir()
        path.write_text(
            '\n'.join(
                f'{setting} = "{replacement}"' if line.startswith(setting + ' =') else line
                for line in source.read_text().splitlines()
            )
        )
        return 'a' * 40

    monkeypatch.setattr(preview, 'export_commit', export)
    monkeypatch.setattr(preview, 'run_selected', preview.selected_main)
    keychain = Mock()
    monkeypatch.setattr(preview, 'Keychain', keychain)

    assert preview.main([], executable=str(tmp_path / 'missing-flyctl')) == 1
    assert capsys.readouterr().err == 'config: target_mismatch\n'
    keychain.assert_not_called()


def _bootstrap(repo: Path, executable: Path, *args: str) -> list[str]:
    return [
        sys.executable,
        '-c',
        """
import sys
from pathlib import Path

from deploy import preview

real_command = preview.command

def checked_command(*args, **kwargs):
    if args[:2] == ('uv', 'sync'):
        assert 'DATABASE_PASSWORD' not in kwargs['env']
        assert '--locked' in args
    return real_command(*args, **kwargs)

preview.command = checked_command
preview.ROOT = Path(sys.argv[1])
raise SystemExit(preview.main(sys.argv[3:], executable=sys.argv[2]))
""",
        str(repo),
        str(executable),
        *args,
    ]


def test_preview_invokes_only_the_committed_worker(tmp_path: Path) -> None:
    """Launch the commit's worker in an external locked environment without inherited secrets."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    script = repo / 'deploy/preview.py'
    script.parent.mkdir()
    (repo / 'pyproject.toml').write_text(
        '[project]\nname = "preview-worker-fixture"\nversion = "0.0.1"\nrequires-python = ">=3.14"\n'
    )
    script.write_text(
        """\
import os
import sys
from pathlib import Path

def selected_main(tree, sha, *, reset, executable):
    assert Path(sys.prefix).resolve() == (tree.parent / 'venv').resolve()
    assert not (tree / '.venv').exists()
    assert executable.endswith('/fixture-flyctl')
    assert 'DATABASE_PASSWORD' not in os.environ
    if reset:
        print('target: retry_in_2_seconds', file=sys.stderr)
        return 7
    print(f'https://committed.fly.dev {sha} acceptance_complete')
    return 0
"""
    )

    git(repo, 'init', '--quiet')
    git(repo, 'config', 'user.name', 'Preview Fixture')
    git(repo, 'config', 'user.email', 'preview-fixture@example.invalid')
    git(repo, 'config', 'commit.gpgsign', 'false')
    git(repo, 'config', 'core.hooksPath', '/dev/null')
    preview.command('uv', 'lock', '--offline', cwd=repo, env=preview.subprocess_environment())
    git(repo, 'add', '.')
    git(repo, 'commit', '--quiet', '-m', 'commit the worker')
    sha = git(repo, 'rev-parse', 'HEAD')
    script.write_text('raise RuntimeError("Dirty worktree code ran")\n')

    env = dict(os.environ) | {'DATABASE_PASSWORD': 'synthetic-parent-installer-secret', 'TMPDIR': str(tmp_path)}
    executable = tmp_path / 'fixture-flyctl'
    for args, code, stdout, stderr in (
        ((), 0, f'https://committed.fly.dev {sha} acceptance_complete\n', ''),
        (('--reset',), 7, '', 'target: retry_in_2_seconds\n'),
    ):
        result = run(
            _bootstrap(repo, executable, sha, *args),
            cwd=preview.ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert (result.returncode, result.stdout, result.stderr) == (code, stdout, stderr)
        assert not list(tmp_path.glob('qarness-preview-*'))


@pytest.mark.parametrize('interrupt', [SIGTERM, SIGINT])
def test_preview_signals_stop_selected_worker(
    deployment_repo: Path,
    tmp_path: Path,
    interrupt: Signals,
) -> None:
    """Signal the original PID while the selected worker waits before its next step."""
    script = deployment_repo / 'deploy/preview.py'
    script.write_bytes((preview.ROOT / 'deploy/preview.py').read_bytes())
    with script.open('a') as worker:
        worker.write(
            """
async def deploy_preview(tree, sha, *, reset, executable):
    from time import sleep

    print(os.getpid(), flush=True)
    sleep(30)
    Path(executable).with_name('later-stage').touch()
    return 'https://fixture.fly.dev', 'initialized'
"""
        )
    for module in ('preview_bootstrap.py', 'preview_target.py'):
        path = f'deploy/{module}'
        (deployment_repo / path).write_bytes((preview.ROOT / path).read_bytes())
    git(deployment_repo, 'add', 'deploy')
    git(deployment_repo, 'commit', '--quiet', '-m', 'commit the signal fixture')
    sha = git(deployment_repo, 'rev-parse', 'HEAD')
    env = dict(os.environ) | {'TMPDIR': str(tmp_path)}
    with Popen(
        _bootstrap(deployment_repo, tmp_path / 'fixture-flyctl', sha),
        cwd=preview.ROOT,
        env=env,
        stdin=PIPE,
        stdout=PIPE,
        stderr=PIPE,
        text=True,
    ) as process:
        try:
            assert process.stdout is not None
            assert select([process.stdout], [], [], 60)[0], 'Selected worker did not become ready'
            assert process.stdout.readline().strip() == str(process.pid)
            (workspace,) = tmp_path.glob('qarness-preview-*')
            process.send_signal(interrupt)
            process.wait(timeout=10)
            stdout, stderr = process.communicate(timeout=10)
            assert not stdout and not (tmp_path / 'later-stage').exists()
            assert process.returncode == 1 and stderr == 'preview: interrupted\n'
            assert not workspace.exists()
        finally:
            if process.poll() is None:
                process.kill()


def test_failed_exec_cleans_up_untransferred_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Release the bootstrap workspace and restore cwd when process replacement fails."""
    cwd = Path.cwd()
    monkeypatch.setattr(preview, 'export_commit', Mock(return_value='a' * 40))
    monkeypatch.setattr(preview, 'command', Mock())
    monkeypatch.setattr(preview.os, 'execve', Mock(side_effect=OSError('fixture exec failure')))
    monkeypatch.setenv('TMPDIR', str(tmp_path))
    monkeypatch.setattr('tempfile.tempdir', None)
    assert preview.main([], executable=str(tmp_path / 'fixture-flyctl')) == 1
    assert capsys.readouterr().err == 'source: failed\n'
    assert Path.cwd() == cwd
    assert not list(tmp_path.glob('qarness-preview-*'))


def test_storage_client_uses_verified_target_and_supplied_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Send a signed bulk delete that the preview S3 endpoint can parse."""
    target = preview_target.read_target(preview.ROOT / preview.CONFIG_FILE)
    factory = Mock(wraps=preview_target.boto3.client)
    monkeypatch.setattr(preview_target.boto3, 'client', factory)
    access_key = 'synthetic-preview-access-key'
    secret_key = 'synthetic-preview-secret-key'
    client = preview_target.storage_client(target, access_key, secret_key)

    def respond_to_delete(_session: URLLib3Session, request: AWSPreparedRequest) -> AWSResponse:
        assert request.url == f'{target.storage_url}/{target.bucket}?delete'
        authorization = str(request.headers['Authorization'])
        assert f'Credential={access_key}/' in authorization
        assert f'/{target.region}/s3/' in authorization
        if request.headers.get('Content-Type') != b'application/xml':
            body = b"<Error><Code>InvalidRequest</Code><Message>must have required property 'Body'</Message></Error>"
            return AWSResponse(request.url, 400, HTTPHeaders(), Mock(stream=Mock(return_value=[body])))
        body = b'<DeleteResult><Deleted><Key>owner-evidence</Key></Deleted></DeleteResult>'
        return AWSResponse(request.url, 200, HTTPHeaders(), Mock(stream=Mock(return_value=[body])))

    monkeypatch.setattr(URLLib3Session, 'send', respond_to_delete)
    try:
        assert factory.call_args.kwargs['verify'] is True
        assert factory.call_args.kwargs['aws_secret_access_key'] == secret_key
        assert factory.call_args.kwargs['config'].read_timeout == 30
        result = client.delete_objects(Bucket=target.bucket, Delete={'Objects': [{'Key': 'owner-evidence'}]})
        assert result['Deleted'] == [{'Key': 'owner-evidence'}]
    finally:
        client.close()


@pytest.mark.parametrize(
    ('item', 'value', 'reason'),
    [
        (preview_target.ADMIN_EMAIL, None, 'keychain: item_missing (qarness-preview-admin-email)'),
        (preview_target.ADMIN_PASSWORD, None, 'keychain: item_missing (qarness-preview-admin-password)'),
        (preview_target.ADMIN_EMAIL, 'invalid-email', 'admin_input: invalid_email'),
        (preview_target.ADMIN_PASSWORD, 'no-digits-here', 'admin_input: invalid_password'),
        (preview_target.ADMIN_PASSWORD, 'abc12345\nsecond-line', 'admin_input: invalid_password'),
    ],
    ids=['missing_email', 'missing_password', 'invalid_email', 'invalid_password', 'multiline_password'],
)
def test_preview_rejects_admin_input_before_build(
    item: str, value: str | None, reason: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fail before connecting or writing when a required value is missing or invalid."""
    security = FakeSecurity('synthetic-installer-secret')
    if value is None:
        del security.items[item]
    else:
        security.items[item] = value
    monkeypatch.setattr(preview_target, 'run', security)
    connect = Mock()
    monkeypatch.setattr(preview, 'connect_database', connect)
    assert preview.selected_main(preview.ROOT, 'a' * 40, reset=False, executable='fixture-only') == 1
    captured = capsys.readouterr()
    assert captured.err == reason + '\n' and not captured.out
    connect.assert_not_called()
    assert security.writes == 0


@pytest.mark.parametrize('outcome', ['success', 'interrupted', 'preexisting', 'remove_failed'])
def test_preview_registry_login_uses_disposable_config(
    outcome: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep registry auth temporary and remove only the digest this invocation pulled."""
    calls = []
    image = 'registry.fly.io/qarness-preview@sha256:' + '1' * 64
    other = image[:-1] + '2'
    local_images = {other, image} if outcome == 'preexisting' else {other}

    def command(*args: str, cwd: Path, env: dict[str, str] | None = None, timeout: int = 60) -> bytes:
        assert cwd == tmp_path and timeout > 0
        if args[:3] == ('docker', 'image', 'inspect'):
            assert env is None and args[3:] == (image,)
            if image not in local_images:
                raise RuntimeError
            return b''
        if args[:3] == ('docker', 'image', 'rm'):
            assert env is None and args[3:] == ('--no-prune', image)
            if outcome == 'remove_failed':
                raise RuntimeError
            local_images.remove(image)
            return b''
        assert env is not None and env['DOCKER_HOST'] == 'unix:///fixture/docker.sock'
        config_dir = Path(env['DOCKER_CONFIG'])
        config = config_dir / 'config.json'
        calls.append((args, config_dir))
        if args == ('fixture-flyctl', 'auth', 'docker'):
            assert not list(config_dir.iterdir())
            config.write_text('synthetic-registry-credential')
        else:
            assert args == ('docker', 'pull', '--platform', 'linux/amd64', image)
            assert config.is_file()
            local_images.add(image)
        return b''

    monkeypatch.setattr(preview_bootstrap, 'command', command)
    resource = preview_bootstrap.pull_image(tmp_path, 'fixture-flyctl', image, {}, host='unix:///fixture/docker.sock')
    if outcome == 'interrupted':
        with pytest.raises(KeyboardInterrupt), resource:
            assert image in local_images
            raise KeyboardInterrupt
    else:
        with resource:
            assert image in local_images
    assert len(calls) == 2 and calls[0][1] == calls[1][1]
    assert not calls[0][1].exists()
    assert local_images == ({other, image} if outcome in ('preexisting', 'remove_failed') else {other})


def test_preview_server_reaps_attach_when_pipe_close_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retry an empty Docker port and preserve the original error despite a broken stdin pipe."""
    process = Mock()
    process.poll.return_value = None
    process.stdin.close.side_effect = BrokenPipeError
    ports = iter((b'', b'127.0.0.1:49152\n'))
    local = preview_bootstrap.LocalImage(tmp_path, 'fixture-image', {})
    monkeypatch.setattr(preview_bootstrap, 'Popen', Mock(return_value=process))
    monkeypatch.setattr(preview_bootstrap, 'create_default_context', Mock())
    monkeypatch.setattr(preview_bootstrap, 'sleep', Mock())
    monkeypatch.setattr(local, 'certificate', Mock(return_value=('fixture-certificate', 'fixture-key')))
    monkeypatch.setattr(
        preview_bootstrap,
        'command',
        lambda *args, **_: next(ports) if args[:2] == ('docker', 'port') else b'',
    )

    with pytest.raises(preview.PreviewError, match=r'^examples: sut_failed$'), local.server() as (origin, _):
        assert origin == 'https://127.0.0.1:49152'
        raise preview.PreviewError('examples: sut_failed')
    assert process.mock_calls[-4:] == [call.stdin.close(), call.poll(), call.kill(), call.wait(timeout=10)]
