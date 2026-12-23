"""Validate and normalize the controller origin used by the mock daemon."""

import ipaddress

from urllib.parse import urlsplit

from qarness_mock_daemon.errors import MockDaemonError


def normalize_origin(value: str) -> str:
    text = value.strip()
    if not text or any(ord(char) <= 0x20 for char in text):
        raise MockDaemonError('the server origin is not valid')
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in ('http', 'https') or not parts.hostname:
        raise MockDaemonError('the server origin must be https or loopback http')
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ('', '/'):
        raise MockDaemonError('the server origin must contain only scheme, host and optional port')
    try:
        port = parts.port
    except ValueError as exc:
        raise MockDaemonError('the server origin port is not valid') from exc
    host = parts.hostname.lower()
    if scheme == 'http' and not _is_loopback(host):
        raise MockDaemonError('plain http is accepted only for a loopback host')
    default_port = 443 if scheme == 'https' else 80
    if port == default_port:
        port = None
    host_text = f'[{host}]' if ':' in host else host
    netloc = f'{host_text}:{port}' if port is not None else host_text
    return f'{scheme}://{netloc}'


def _is_loopback(host: str) -> bool:
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
