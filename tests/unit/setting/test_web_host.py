import pytest

from pydantic import ValidationError

pytestmark = pytest.mark.unit


@pytest.mark.parametrize('host', ['example.org', '" invalid.localhost', '10.0.0.1', '[::1%lo0]'])
def test_web_host_rejects_external_or_malformed_destinations(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject off-loopback destinations and malformed local hostnames before serving the SPA."""
    from backend.core.conf import Settings

    monkeypatch.setenv('WEB_HOST', host)
    with pytest.raises(ValidationError, match='WEB_HOST'):
        Settings.from_environment()


@pytest.mark.parametrize(
    ('name', 'value'),
    [
        ('PUBLIC_ORIGIN', 'https://user@qa.example'),
        ('PUBLIC_ORIGIN', 'https://qa.example/path'),
        ('PUBLIC_ORIGIN', 'https://qa.example?'),
        ('PUBLIC_ORIGIN', 'https://qa.example#fragment'),
        ('BUILD_COMMIT', 'A' * 40),
        ('BUILD_COMMIT', 'g' * 40),
        ('COOKIE_SECURE', 'false'),
        ('RUNNER_IMAGE', 'a' * 249),
        ('RUNNER_IMAGE', 'registry/runner@sha256:' + 'f' * 64),
        ('RUNNER_IMAGE', 'registry/Runner'),
        ('RUNNER_IMAGE', 'registry/runner:latest'),
    ],
)
def test_invalid_public_deployment(name: str, value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse settings that would produce unusable public links, cookies or image references."""
    from backend.core.conf import Settings

    monkeypatch.setenv('PUBLIC_ORIGIN', 'HTTPS://Qa.Example:443/')
    monkeypatch.setenv('BUILD_COMMIT', 'a' * 40)
    monkeypatch.setenv('COOKIE_SECURE', 'true')
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError, match=name):
        Settings.from_environment()


def test_public_origin_replaces_web_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the canonical address even when local redirect configuration is unusable."""
    from backend.core.conf import Settings

    monkeypatch.setenv('PUBLIC_ORIGIN', 'HTTPS://Qa.Example:443/')
    monkeypatch.setenv('BUILD_COMMIT', 'a' * 40)
    monkeypatch.setenv('COOKIE_SECURE', 'true')
    monkeypatch.setenv('WEB_HOST', 'unused.example')
    assert Settings.from_environment().PUBLIC_ORIGIN == 'https://qa.example'


@pytest.mark.parametrize('image', ['[::1]:5000/team/runner', 'registry.example/' + 'a' * 250])
def test_registry_image_names(image: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Accept a registry endpoint independently of the repository path length limit."""
    from backend.core.conf import Settings

    monkeypatch.setenv('RUNNER_IMAGE', image)
    assert image == Settings.from_environment().RUNNER_IMAGE


def test_http_public_origin_requires_full_build_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    """HTTP deployments also need a revision that identifies their Runner image."""
    from backend.core.conf import Settings

    monkeypatch.setenv('PUBLIC_ORIGIN', 'http://qa.example')
    monkeypatch.setenv('BUILD_COMMIT', 'a' * 7)
    with pytest.raises(ValidationError, match='BUILD_COMMIT'):
        Settings.from_environment()


def test_default_evidence_storage_targets_new_local_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the isolated stack's S3 port and bucket when no override is supplied."""
    from backend.core.conf import Settings

    monkeypatch.delenv('S3_ENDPOINT_URL', raising=False)
    monkeypatch.delenv('S3_BUCKET', raising=False)

    settings = Settings.from_environment()

    assert settings.S3_ENDPOINT_URL == 'http://127.0.0.1:59012'
    assert settings.S3_BUCKET == 'qarness-web-evidence'
