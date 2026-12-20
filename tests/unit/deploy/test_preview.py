from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from deploy import preview, preview_target
from tests.support.preview_security import FakeSecurity

if TYPE_CHECKING:
    from pathlib import Path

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
    keychain = Mock()
    monkeypatch.setattr(preview, 'Keychain', keychain)

    assert preview.main([], executable=str(tmp_path / 'missing-flyctl')) == 1
    assert capsys.readouterr().err == 'config: target_mismatch\n'
    keychain.assert_not_called()
