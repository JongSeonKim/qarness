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
        ('DATABASE_SSL_CA_FILE', None),
    ],
)
def test_invalid_public_deployment(name: str, value: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject invalid public origins, build revisions and cookie settings."""
    from backend.core.conf import Settings

    monkeypatch.setenv('PUBLIC_ORIGIN', 'HTTPS://Qa.Example:443/')
    monkeypatch.setenv('BUILD_COMMIT', 'a' * 40)
    monkeypatch.setenv('COOKIE_SECURE', 'true')
    monkeypatch.setenv('DATABASE_SSL_CA_FILE', '/test/ca.crt')
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError, match=name):
        Settings.from_environment()


def test_public_origin_replaces_web_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the canonical address even when local redirect configuration is unusable."""
    from backend.core.conf import Settings

    monkeypatch.setenv('PUBLIC_ORIGIN', 'HTTPS://Qa.Example:443/')
    monkeypatch.setenv('BUILD_COMMIT', 'a' * 40)
    monkeypatch.setenv('COOKIE_SECURE', 'true')
    monkeypatch.setenv('DATABASE_SSL_CA_FILE', '/test/ca.crt')
    monkeypatch.setenv('WEB_HOST', 'unused.example')
    settings = Settings.from_environment()
    assert settings.PUBLIC_ORIGIN == 'https://qa.example'
    assert not settings.WEB_HOST


def test_http_public_origin_requires_full_build_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Require the full controller build revision for HTTP deployments."""
    from backend.core.conf import Settings

    monkeypatch.setenv('PUBLIC_ORIGIN', 'http://qa.example')
    monkeypatch.setenv('BUILD_COMMIT', 'a' * 7)
    with pytest.raises(ValidationError, match='BUILD_COMMIT'):
        Settings.from_environment()


def test_non_default_database_schema_requires_ca(monkeypatch: pytest.MonkeyPatch) -> None:
    """Require verified TLS for a custom schema, including without a public HTTP origin."""
    from backend.core.conf import Settings

    monkeypatch.setenv('DATABASE_SCHEMA', 'sample_qa')
    monkeypatch.delenv('DATABASE_SSL_CA_FILE', raising=False)
    with pytest.raises(ValidationError, match='DATABASE_SSL_CA_FILE'):
        Settings.from_environment()

    monkeypatch.setenv('DATABASE_SSL_CA_FILE', '/test/ca.crt')
    assert Settings.from_environment().DATABASE_SCHEMA == 'sample_qa'


@pytest.mark.parametrize('name', ['two schemas', 'schema,public', '"quoted"', '0schema', 's' * 64, 'schema\n'])
def test_database_schema_requires_safe_identifier(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject SQL fragments and names PostgreSQL would truncate."""
    from backend.core.conf import Settings

    monkeypatch.setenv('DATABASE_SCHEMA', name)
    monkeypatch.setenv('DATABASE_SSL_CA_FILE', '/test/ca.crt')
    with pytest.raises(ValidationError, match='DATABASE_SCHEMA'):
        Settings.from_environment()
