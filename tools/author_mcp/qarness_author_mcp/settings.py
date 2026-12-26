from __future__ import annotations

import re
import sys
import warnings

from getpass import GetPassWarning, getpass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from httpx import URL, InvalidURL

if TYPE_CHECKING:
    from keyring.backend import KeyringBackend

_SERVICE = 'qarness-author-mcp'
_KEY = re.compile(r'qwa_[A-HJ-NP-Za-km-z2-9_-]{44}')


class ConfigurationError(Exception):
    # The CLI displays this message directly, so it must not echo configuration values.
    pass


def https_origin(value: str) -> str:
    if any(char.isspace() or ord(char) < 32 or char in '\\?#%' for char in value):
        raise ConfigurationError('Enter an HTTPS origin without a path, credentials, query, or fragment.')
    try:
        parts = urlsplit(value)
        if (
            parts.scheme != 'https'
            or not parts.hostname
            or parts.path not in ('', '/')
            or parts.username is not None
            or parts.port == 0
        ):
            raise ValueError
        canonical = URL(value)
        if not canonical.host:
            raise ValueError
    except (ValueError, InvalidURL):
        raise ConfigurationError('Enter an HTTPS origin without a path, credentials, query, or fragment.') from None
    return str(canonical.copy_with(path='')).removesuffix('/')


def _vault() -> KeyringBackend:
    if sys.platform == 'darwin':
        from keyring.backends.macOS import Keyring

        return Keyring()
    if sys.platform == 'win32':
        from keyring.backends.Windows import WinVaultKeyring

        return WinVaultKeyring()
    from keyring.backends.SecretService import Keyring as SecretServiceKeyring

    return SecretServiceKeyring()


def read_key(origin: str) -> str | None:
    try:
        token = _vault().get_password(_SERVICE, origin)
    except Exception:
        raise ConfigurationError('The operating system credential store is unavailable.') from None
    return token if token and _KEY.fullmatch(token) else None


def configure_key(origin: str) -> None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', GetPassWarning)
            token = getpass('Author key: ')
    except (GetPassWarning, EOFError, OSError):
        raise ConfigurationError('Key registration requires a terminal with hidden input.') from None
    if not _KEY.fullmatch(token):
        raise ConfigurationError('Enter a valid personal author key.')
    try:
        _vault().set_password(_SERVICE, origin, token)
    except Exception:
        raise ConfigurationError('The operating system credential store is unavailable.') from None
