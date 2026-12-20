import logging
import subprocess

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock

import pytest

from deploy import preview

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(('failure', 'status'), [(None, 0), ('keychain', 1), ('storage', 1), ('database', 1)])
def test_prepare_keeps_credentials_private(
    failure: str | None,
    status: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Keep raw Keychain values out of terminal output, logging and child-process arguments."""
    credentials = {
        preview.INSTALLER_PASSWORD: 'synthetic-installer-secret',
        preview.S3_KEY_ID: 'synthetic-storage-id',
        preview.S3_SECRET: 'synthetic-storage-secret',
    }
    secret_text = ' '.join(credentials.values())
    logger = logging.getLogger(__name__)

    def act(step: str) -> None:
        logger.error('Sensitive SDK diagnostic: %s', secret_text)
        if failure == step:
            raise RuntimeError(secret_text)

    def require(name: str) -> str:
        act('keychain')
        return credentials[name]

    def prepare_database(_target: object, _tls: object, _keychain: object, password: str) -> None:
        assert password == credentials[preview.INSTALLER_PASSWORD]
        act('database')

    def s3_client(*args: object, **kwargs: object) -> Mock:
        assert args == ('s3',)
        assert kwargs['endpoint_url'] == preview.read_target(preview.CONFIG_FILE).storage_url
        assert kwargs['aws_access_key_id'] == credentials[preview.S3_KEY_ID]
        assert kwargs['aws_secret_access_key'] == credentials[preview.S3_SECRET]
        return client

    client = Mock()
    client.head_bucket.side_effect = lambda **_: act('storage')
    child = Mock(side_effect=AssertionError('Preview must keep credentials in-process'))
    monkeypatch.setattr(subprocess, 'Popen', child)
    monkeypatch.setattr(preview, 'verified_database_tls', lambda _: object())
    monkeypatch.setattr(preview, 'Keychain', lambda: Mock(require=require))
    monkeypatch.setattr(preview.boto3, 'client', s3_client)
    monkeypatch.setattr(preview, 'prepare_database', AsyncMock(side_effect=prepare_database))

    assert preview.main(['prepare', '--ca-file', str(tmp_path / 'fixture.pem')]) == status
    captured = capsys.readouterr()
    if failure:
        assert not captured.out
        assert captured.err == f'{failure}: failed\n'
    else:
        assert captured.out == 'preview: database TLS, private bucket and app role verified\n'
        client.head_bucket.assert_called_once_with(Bucket=preview.read_target(preview.CONFIG_FILE).bucket)
    for value in credentials.values():
        assert value not in captured.out + captured.err + caplog.text
    child.assert_not_called()


@pytest.mark.parametrize('setting', ['DATABASE_USER', 'S3_ENDPOINT_URL'])
def test_prepare_ref_mismatch_stops_before_keychain(
    setting: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject a pooler or storage ref mismatch before reading credentials or reaching a server."""
    path = tmp_path / 'preview.toml'
    target = preview.read_target(preview.CONFIG_FILE)
    lines = preview.CONFIG_FILE.read_text().splitlines()
    path.write_text(
        '\n'.join(
            line.replace(target.ref, 'abcdefghijklmnopqrst') if line.startswith(setting + ' =') else line
            for line in lines
        )
    )
    monkeypatch.setattr(preview, 'CONFIG_FILE', path)
    keychain = Mock()
    monkeypatch.setattr(preview, 'Keychain', keychain)

    assert preview.main(['prepare']) == 1
    assert capsys.readouterr().err == 'config: target_mismatch\n'
    keychain.assert_not_called()
