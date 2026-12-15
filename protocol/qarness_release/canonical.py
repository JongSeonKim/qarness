"""Strict JSON parsing and RFC 8785 canonicalization."""

import hashlib
import json

from collections.abc import Mapping, Sequence
from typing import Never, cast

import rfc8785

from .errors import ErrorCode, ReleaseError

type _JSONValue = bool | int | float | str | Sequence[_JSONValue] | Mapping[str, _JSONValue] | None


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise ReleaseError(ErrorCode.MALFORMED, 'duplicate JSON key')
        obj[key] = value
    return obj


def _reject_constant(_: str) -> Never:
    raise ReleaseError(ErrorCode.MALFORMED, 'non-finite JSON number')


def parse_json(data: bytes) -> object:
    """Decode UTF-8 JSON with unique object keys and standard numeric syntax."""
    try:
        return json.loads(
            data.decode('utf-8'),
            object_pairs_hook=_unique_object,
            # JCS interprets wire numbers as IEEE 754 doubles, including integer tokens.
            parse_int=float,
            parse_constant=_reject_constant,
        )
    except ReleaseError:
        raise
    except ValueError, RecursionError:
        raise ReleaseError(ErrorCode.MALFORMED, 'invalid UTF-8 JSON') from None


def canonical_bytes(obj: object) -> bytes:
    """Serialize a JSON value with the JSON Canonicalization Scheme."""
    try:
        return rfc8785.dumps(cast('_JSONValue', obj))
    except rfc8785.CanonicalizationError, UnicodeError, RecursionError:
        raise ReleaseError(ErrorCode.MALFORMED, 'value cannot be canonicalized as JSON') from None


def hash_canonical_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest_sha256(obj: object) -> str:
    """Return the lowercase SHA-256 fingerprint of the canonical JSON value."""
    return hash_canonical_bytes(canonical_bytes(obj))
