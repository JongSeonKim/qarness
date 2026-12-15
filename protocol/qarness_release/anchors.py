"""Channel-specific release trust anchors loaded from external configuration."""

import hashlib
import re

from collections.abc import (
    Mapping,  # ruff:ignore[typing-only-standard-library-import] -- Required by runtime type introspection.
)
from dataclasses import dataclass
from pathlib import Path  # ruff:ignore[typing-only-standard-library-import] -- Required by runtime type introspection.
from types import MappingProxyType
from typing import Literal, cast

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_public_key

from ._encoding import parse_key_id
from .canonical import parse_json
from .errors import ErrorCode, ReleaseError

type Channel = Literal['test', 'production']
CHANNELS = ('test', 'production')
_SPKI_FINGERPRINT = re.compile(r'[0-9a-f]{64}')


@dataclass(frozen=True, slots=True)
class TrustAnchors:
    channel: Channel
    keys: Mapping[str, Ed25519PublicKey]


def check_key_channel(key_id: str, channel: Channel) -> None:
    if channel == 'production' and key_id.startswith('test-'):
        raise ReleaseError(ErrorCode.TEST_KEY_IN_PRODUCTION, 'production forbids test keys')


def spki_sha256(public_key: Ed25519PublicKey) -> str:
    """Fingerprint the DER SubjectPublicKeyInfo representation of a public key."""
    der = public_key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()


def _load_public_key(pem: object) -> Ed25519PublicKey:
    if not isinstance(pem, str):
        raise ReleaseError(ErrorCode.MALFORMED, 'expected a PEM SubjectPublicKeyInfo public key')
    pem = pem.strip()
    lines = pem.splitlines()
    if (
        len(lines) < 3
        or lines[0] != '-----BEGIN PUBLIC KEY-----'
        or lines[-1] != '-----END PUBLIC KEY-----'
        or any(line.startswith('-----') for line in lines[1:-1])
    ):
        raise ReleaseError(ErrorCode.MALFORMED, 'expected a PEM SubjectPublicKeyInfo public key')
    try:
        public_key = load_pem_public_key(pem.encode('ascii'))
    except ValueError, UnsupportedAlgorithm:
        raise ReleaseError(ErrorCode.MALFORMED, 'invalid PEM public key') from None
    if not isinstance(public_key, Ed25519PublicKey):
        raise ReleaseError(ErrorCode.MALFORMED, 'public key must be Ed25519')
    return public_key


@dataclass(frozen=True, slots=True)
class AnchorEntry:
    public_key: Ed25519PublicKey
    fingerprint: str


def parse_anchor_entries(data: bytes) -> dict[str, AnchorEntry]:
    """Decode external anchor configuration, keeping its claimed fingerprints."""
    obj = parse_json(data)
    if not isinstance(obj, dict) or obj.keys() != {'keys'}:
        raise ReleaseError(ErrorCode.MALFORMED, 'anchor file must contain a keys array')
    entries = cast('dict[str, object]', obj)['keys']
    if not isinstance(entries, list):
        raise ReleaseError(ErrorCode.MALFORMED, 'anchor file must contain a keys array')

    keys: dict[str, AnchorEntry] = {}
    for entry in cast('list[object]', entries):
        if not isinstance(entry, dict) or entry.keys() != {
            'key_id',
            'public_key_pem',
            'spki_sha256',
        }:
            raise ReleaseError(ErrorCode.MALFORMED, 'anchor must contain a key ID, PEM and SPKI hash')
        fields = cast('dict[str, object]', entry)
        key_id = parse_key_id(fields['key_id'])
        if key_id in keys:
            raise ReleaseError(ErrorCode.MALFORMED, 'duplicate anchor key ID')
        fingerprint = fields['spki_sha256']
        if not isinstance(fingerprint, str) or _SPKI_FINGERPRINT.fullmatch(fingerprint) is None:
            raise ReleaseError(ErrorCode.MALFORMED, 'invalid SPKI SHA-256 fingerprint')
        keys[key_id] = AnchorEntry(_load_public_key(fields['public_key_pem']), fingerprint)
    return keys


def load_anchors(path: Path, channel: Channel) -> TrustAnchors:
    """Read and validate a trust anchor set for the given channel."""
    try:
        data = path.read_bytes()
    except OSError:
        raise ReleaseError(ErrorCode.MALFORMED, 'could not read the anchor file') from None
    keys: dict[str, Ed25519PublicKey] = {}
    for key_id, entry in parse_anchor_entries(data).items():
        if spki_sha256(entry.public_key) != entry.fingerprint:
            raise ReleaseError(ErrorCode.MALFORMED, 'public key does not match its SPKI fingerprint')
        keys[key_id] = entry.public_key
    return TrustAnchors(channel, MappingProxyType(keys))
