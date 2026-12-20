import logging

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock

import pytest

from deploy import preview
from tests.support.preview_security import FakeSecurity

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [pytest.mark.unit, pytest.mark.preview]


@pytest.mark.parametrize(('failure', 'status'), [(None, 0), ('keychain', 1), ('storage', 1), ('database', 1)])
def test_prepare_keeps_credentials_private(
    failure: str | None,
    status: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Keep raw Keychain values out of terminal output, logging and child-process arguments."""
    security = FakeSecurity('synthetic-installer-secret')
    security.read_error = failure == 'keychain'
    credentials = security.items
    secret_text = ' '.join(credentials.values())
    logger = logging.getLogger(__name__)

    def act(step: str) -> None:
        logger.error('Sensitive SDK diagnostic: %s', secret_text)
        if failure == step:
            raise RuntimeError(secret_text)

    def prepare_database(_target: object, _tls: object, _keychain: object, password: str) -> None:
        assert password == credentials[preview.INSTALLER_PASSWORD]
        preview.Keychain().store_app_password('a' * 64)
        act('database')

    def s3_client(*args: object, **kwargs: object) -> Mock:
        assert args == ('s3',)
        assert kwargs['endpoint_url'] == preview.read_target(preview.CONFIG_FILE).storage_url
        assert kwargs['aws_access_key_id'] == credentials[preview.S3_KEY_ID]
        assert kwargs['aws_secret_access_key'] == credentials[preview.S3_SECRET]
        return client

    client = Mock()
    client.head_bucket.side_effect = lambda **_: act('storage')
    monkeypatch.setattr(preview, 'run', security)
    monkeypatch.setattr(preview, 'verified_database_tls', lambda _: object())
    monkeypatch.setattr(preview.boto3, 'client', s3_client)
    monkeypatch.setattr(preview, 'prepare_database', AsyncMock(side_effect=prepare_database))

    assert preview.main(['prepare']) == status
    captured = capsys.readouterr()
    if failure:
        assert not captured.out
        expected = 'keychain: read_failed' if failure == 'keychain' else f'{failure}: failed'
        assert captured.err == expected + '\n'
    else:
        assert captured.out == 'preview: database TLS, private bucket and app role verified\n'
        client.head_bucket.assert_called_once_with(Bucket=preview.read_target(preview.CONFIG_FILE).bucket)
    for value in credentials.values():
        assert value not in captured.out + captured.err + caplog.text


def test_keychain_detects_unsaved_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail before changing the database if the Keychain write did not persist."""
    security = FakeSecurity('synthetic-installer-secret')
    security.ignore_write = True
    monkeypatch.setattr(preview, 'run', security)

    with pytest.raises(preview.PreviewError, match=r'^keychain: write_failed$'):
        preview.Keychain().store_app_password('a' * 64)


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
