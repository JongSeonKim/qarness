import hashlib
import json

from collections.abc import Mapping
from pathlib import Path
from typing import get_type_hints

import pytest

from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from qarness_release.anchors import TrustAnchors, load_anchors, spki_sha256
from qarness_release.errors import ErrorCode, ReleaseError

pytestmark = pytest.mark.unit


@pytest.fixture
def anchor() -> dict[str, str]:
    """Construct an anchor from an ephemeral Ed25519 key."""
    key = Ed25519PrivateKey.generate().public_key()
    pem = key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    der = key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    assert spki_sha256(key) == hashlib.sha256(der).hexdigest()
    return {'key_id': 'key', 'public_key_pem': pem.decode('ascii'), 'spki_sha256': spki_sha256(key)}


def _write_anchors(tmp_path: Path, payload: object) -> Path:
    path = tmp_path / 'anchors.json'
    path.write_text(json.dumps(payload), encoding='utf-8')
    return path


def test_load_pinned_ed25519_anchor(tmp_path: Path, anchor: dict[str, str]) -> None:
    """Load an Ed25519 anchor with the expected public-key fingerprint."""
    path = _write_anchors(tmp_path, {'keys': [anchor]})
    anchors = load_anchors(path, 'production')
    assert anchors.channel == 'production'
    assert spki_sha256(anchors.keys['key']) == anchor['spki_sha256']


def test_reject_duplicate_key_ids(tmp_path: Path, anchor: dict[str, str]) -> None:
    """Reject repeated key IDs in the trust anchors."""
    path = _write_anchors(tmp_path, {'keys': [anchor, anchor]})
    with pytest.raises(ReleaseError, match='duplicate anchor key ID') as caught:
        load_anchors(path, 'test')
    assert caught.value.code == ErrorCode.MALFORMED


@pytest.mark.parametrize(
    ('field', 'value'),
    [
        ('key_id', 1),
        ('public_key_pem', 'A' * 43),
        ('public_key_pem', '-----BEGIN PUBLIC KEY-----\ninvalid\n-----END PUBLIC KEY-----'),
        ('spki_sha256', 'A' * 64),
        ('spki_sha256', '0' * 63),
        ('extra', True),
    ],
)
def test_reject_malformed_anchors(tmp_path: Path, anchor: dict[str, str], field: str, value: object) -> None:
    """Reject malformed trust anchors before they authorize a release."""
    path = _write_anchors(tmp_path, {'keys': [anchor | {field: value}]})
    with pytest.raises(ReleaseError) as caught:
        load_anchors(path, 'test')
    assert caught.value.code == ErrorCode.MALFORMED


def test_reject_mismatched_spki_fingerprint(tmp_path: Path, anchor: dict[str, str]) -> None:
    """Reject a fingerprint that differs from the public key."""
    other = Ed25519PrivateKey.generate().public_key()
    path = _write_anchors(tmp_path, {'keys': [anchor | {'spki_sha256': spki_sha256(other)}]})
    with pytest.raises(ReleaseError, match='does not match its SPKI fingerprint') as caught:
        load_anchors(path, 'test')
    assert caught.value.code == ErrorCode.MALFORMED


def test_reject_non_ed25519_anchor(tmp_path: Path) -> None:
    """Reject a public key using a different algorithm."""
    key = generate_private_key(SECP256R1()).public_key()
    pem = key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    der = key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    entry = {
        'key_id': 'ec-key',
        'public_key_pem': pem.decode('ascii'),
        'spki_sha256': hashlib.sha256(der).hexdigest(),
    }
    path = _write_anchors(tmp_path, {'keys': [entry]})
    with pytest.raises(ReleaseError, match='public key must be Ed25519') as caught:
        load_anchors(path, 'test')
    assert caught.value.code == ErrorCode.MALFORMED


def test_reject_old_raw_public_key_format(tmp_path: Path) -> None:
    """Reject the legacy raw public-key format."""
    path = _write_anchors(tmp_path, {'keys': [{'key_id': 'key', 'public_key': 'A' * 43}]})
    with pytest.raises(ReleaseError) as caught:
        load_anchors(path, 'test')
    assert caught.value.code == ErrorCode.MALFORMED


def test_anchor_annotations_resolve_at_runtime() -> None:
    """Resolve the concrete annotations used by consumers that inspect the public API."""
    assert get_type_hints(load_anchors)['path'] is Path
    assert get_type_hints(TrustAnchors)['keys'] == Mapping[str, Ed25519PublicKey]
