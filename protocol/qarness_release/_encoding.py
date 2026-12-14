"""Shared validation for encoded Ed25519 material and key IDs."""

import base64
import re

from .errors import ErrorCode, ReleaseError

_BASE64URL = re.compile(r"[A-Za-z0-9_-]+")


def parse_key_id(value: object) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 80:
        raise ReleaseError(ErrorCode.MALFORMED, "key ID must contain 1 to 80 characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ReleaseError(ErrorCode.MALFORMED, "key ID contains invalid Unicode") from None
    return value


def encode_base64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def decode_base64url(value: object, size: int) -> bytes:
    if (
        not isinstance(value, str)
        or len(value) != (size * 8 + 5) // 6
        or _BASE64URL.fullmatch(value) is None
    ):
        raise ReleaseError(ErrorCode.MALFORMED, "invalid unpadded base64url encoding")

    data = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    # A permissive decoder can ignore nonzero unused bits in the last character.
    if encode_base64url(data) != value:
        raise ReleaseError(ErrorCode.MALFORMED, "non-canonical base64url encoding")
    return data
