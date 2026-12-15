import pytest

from backend.scripts.migrate_local import LocalDatabaseResetError, needs_install

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ('empty', 'installed_digest', 'install'),
    [(True, None, True), (False, 'current', False), (False, None, None), (False, 'old', None)],
)
def test_baseline_install_decision(*, empty: bool, installed_digest: str | None, install: bool | None) -> None:
    """Install only on an empty database and require a rebuild for an unverified baseline."""
    if install is None:
        with pytest.raises(LocalDatabaseResetError, match=r'docker compose -p qarness-web-local .* down -v'):
            needs_install(empty=empty, installed_digest=installed_digest, baseline_digest='current')
    else:
        assert needs_install(empty=empty, installed_digest=installed_digest, baseline_digest='current') is install
