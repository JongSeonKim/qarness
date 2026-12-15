"""Canonical HTTP origins used at the controller request boundary."""

import re

from pydantic import AnyHttpUrl, ValidationError

_LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
_ORIGIN = re.compile(
    rf'https?://(\[[0-9a-f:.]+\]|{_LABEL}(?:\.{_LABEL})*)(?::[0-9]{{1,5}})?/?', re.ASCII | re.IGNORECASE
)


def normalized_origin(value: str) -> str | None:
    """Validate origin-only syntax before applying browser URL canonicalization."""
    match = _ORIGIN.fullmatch(value)
    if not match or len(match[1]) > 253:
        return None
    try:
        url = AnyHttpUrl(value)
    except ValidationError:
        return None
    return str(url).removesuffix('/') if url.port != 0 else None
