from typing import TYPE_CHECKING, Any, Never
from unittest.mock import Mock

import pytest

from deploy import preview, preview_target
from tests.fixtures.preview_deploy import git
from tests.support.preview_security import FakeSecurity

if TYPE_CHECKING:
    from pathlib import Path

    from botocore.awsrequest import AWSPreparedRequest

pytestmark = [pytest.mark.unit, pytest.mark.preview]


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


def test_preview_invokes_only_the_committed_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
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
        print('target: first_install_not_empty', file=sys.stderr)
        return 1
    print(f'https://committed.fly.dev {sha} initializing')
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

    installer_password = 'synthetic-parent-installer-secret'
    monkeypatch.setenv('DATABASE_PASSWORD', installer_password)
    monkeypatch.setattr(preview, 'ROOT', repo)
    command = preview.command

    def checked_command(*args: str, **kwargs: Any) -> bytes:
        if args[:2] == ('uv', 'sync'):
            assert installer_password not in kwargs['env'].values()
            assert '--locked' in args
        return command(*args, **kwargs)

    monkeypatch.setattr(preview, 'command', checked_command)
    executable = str(tmp_path / 'fixture-flyctl')
    assert preview.main([sha], executable=executable) == 0
    assert preview.main([sha, '--reset'], executable=executable) == 1
    captured = capsys.readouterr()
    assert captured.out == f'https://committed.fly.dev {sha} initializing\n'
    assert captured.err == 'target: first_install_not_empty\n'


def test_storage_client_uses_verified_target_and_supplied_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bind the actual S3 client to the preview HTTPS endpoint, signing credentials and operation timeout."""
    target = preview_target.read_target(preview.ROOT / preview.CONFIG_FILE)
    factory = Mock(wraps=preview_target.boto3.client)
    monkeypatch.setattr(preview_target.boto3, 'client', factory)
    access_key = 'synthetic-preview-access-key'
    secret_key = 'synthetic-preview-secret-key'
    client = preview_target.storage_client(target, access_key, secret_key)

    def inspect_request(request: AWSPreparedRequest, **_: object) -> Never:
        assert request.url == f'{target.storage_url}/{target.bucket}'
        authorization = str(request.headers['Authorization'])
        assert f'Credential={access_key}/' in authorization
        assert f'/{target.region}/s3/' in authorization
        raise OSError('fixture: no network')

    client.meta.events.register('before-send.s3.HeadBucket', inspect_request)
    try:
        assert factory.call_args.kwargs['verify'] is True
        assert factory.call_args.kwargs['aws_secret_access_key'] == secret_key
        assert factory.call_args.kwargs['config'].read_timeout == 30
        with pytest.raises(OSError, match='fixture: no network'):
            client.head_bucket(Bucket=target.bucket)
    finally:
        client.close()
