import hashlib
import json

from typing import TYPE_CHECKING

import pytest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from qarness_release._encoding import encode_base64url
from qarness_release.anchors import Channel, TrustAnchors, load_anchors, spki_sha256
from qarness_release.canonical import canonical_bytes, manifest_sha256
from qarness_release.errors import ErrorCode, ReleaseError
from qarness_release.signature import DetachedSignature, parse_signature, verify

if TYPE_CHECKING:
    from pathlib import Path


pytestmark = pytest.mark.unit


@pytest.fixture
def key() -> Ed25519PrivateKey:
    """Generate an ephemeral Ed25519 signing key."""
    return Ed25519PrivateKey.generate()


def _sign(obj: object, key: Ed25519PrivateKey, key_id: str = 'release-key') -> DetachedSignature:
    signature = encode_base64url(key.sign(canonical_bytes(obj)))
    return parse_signature(json.dumps({'key_id': key_id, 'signature': signature}).encode())


def _anchors(key: Ed25519PrivateKey, channel: Channel = 'test', key_id: str = 'release-key') -> TrustAnchors:
    return TrustAnchors(channel, {key_id: key.public_key()})


def test_verify_authenticates_canonical_file_bytes(key: Ed25519PrivateKey) -> None:
    """Return the digest and bytes authenticated by the signature."""
    obj = {'value': 1, 'channel': 'test'}
    sig = _sign(obj, key)
    raw = b'{"channel":"test","value":1}'
    result = verify(raw, sig, _anchors(key), 'test')
    assert result == verify(obj, sig, _anchors(key), 'test')
    assert result.manifest_sha256 == manifest_sha256(obj) == hashlib.sha256(raw).hexdigest()
    assert result.key_id == 'release-key'
    assert result.canonical_bytes == raw


@pytest.mark.parametrize('raw', [b'{ "value":1}', b'{"value":1.0}', b'{"value":1}\n', b'{"z":0,"a":1}'])
def test_noncanonical_manifest_is_rejected_even_with_a_valid_signature(key: Ed25519PrivateKey, raw: bytes) -> None:
    """Reject a signed manifest file whose bytes are not canonical."""
    sig = DetachedSignature('release-key', key.sign(raw))
    with pytest.raises(ReleaseError) as caught:
        verify(raw, sig, _anchors(key), 'test')
    assert caught.value.code == ErrorCode.NON_CANONICAL


def test_changing_one_value_byte_fails(key: Ed25519PrivateKey) -> None:
    """Reject a manifest that differs from the signed bytes by one value."""
    sig = _sign({'value': 1}, key)
    with pytest.raises(ReleaseError) as caught:
        verify(b'{"value":2}', sig, _anchors(key), 'test')
    assert caught.value.code == ErrorCode.SIGNATURE_INVALID


def test_different_key_fails(key: Ed25519PrivateKey) -> None:
    """Reject a signature from a different private key."""
    sig = _sign({}, key)
    with pytest.raises(ReleaseError) as caught:
        verify({}, sig, _anchors(Ed25519PrivateKey.generate()), 'test')
    assert caught.value.code == ErrorCode.SIGNATURE_INVALID


def test_unknown_key_id_fails(key: Ed25519PrivateKey) -> None:
    """Reject a signature whose key ID is absent from the anchors."""
    sig = _sign({}, key, key_id='unknown')
    with pytest.raises(ReleaseError) as caught:
        verify({}, sig, _anchors(key), 'test')
    assert caught.value.code == ErrorCode.ISSUER_UNKNOWN


def test_production_rejects_test_id_even_if_anchored(key: Ed25519PrivateKey) -> None:
    """Reject a test key ID in production even when it is anchored."""
    sig = _sign({}, key, key_id='test-key')
    anchors = _anchors(key, 'production', key_id='test-key')
    with pytest.raises(ReleaseError) as caught:
        verify({}, sig, anchors, 'production')
    assert caught.value.code == ErrorCode.TEST_KEY_IN_PRODUCTION


def test_production_requires_its_own_anchor(key: Ed25519PrivateKey, tmp_path: Path) -> None:
    """Verify production releases only with production anchors."""
    obj = {'channel': 'test'}
    sig = _sign(obj, key)
    anchor_file = tmp_path / 'anchors.json'
    public_key = key.public_key()
    entry = {
        'key_id': 'release-key',
        'public_key_pem': public_key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode('ascii'),
        'spki_sha256': spki_sha256(public_key),
    }
    anchor_file.write_text(json.dumps({'keys': [entry]}), encoding='utf-8')
    test_anchors = load_anchors(anchor_file, 'test')
    verify(obj, sig, test_anchors, 'test')

    anchor_file.write_text('{"keys":[]}', encoding='utf-8')
    with pytest.raises(ReleaseError) as caught:
        verify(obj, sig, load_anchors(anchor_file, 'production'), 'production')
    assert caught.value.code == ErrorCode.ISSUER_UNKNOWN

    with pytest.raises(ReleaseError) as caught:
        verify(obj, sig, test_anchors, 'production')
    assert caught.value.code == ErrorCode.ISSUER_UNKNOWN


def test_production_rejects_a_test_channel_manifest(key: Ed25519PrivateKey) -> None:
    """Reject a test manifest when the verifier expects production."""
    obj = {'channel': 'test'}
    with pytest.raises(ReleaseError) as caught:
        verify(obj, _sign(obj, key), _anchors(key, 'production'), 'production')
    assert caught.value.code == ErrorCode.CHANNEL_MISMATCH


@pytest.mark.parametrize(
    'raw',
    [b'{"nested":{"x":1, "x":2}}', b'{"value":NaN}', b'{"value":1e999}', rb'{"\ud800":1}', b'\xff'],
)
def test_verifier_rejects_malformed_raw_manifest(key: Ed25519PrivateKey, raw: bytes) -> None:
    """Reject malformed raw manifest bytes before accepting a signature."""
    with pytest.raises(ReleaseError) as caught:
        verify(raw, _sign({}, key), _anchors(key), 'test')
    assert caught.value.code == ErrorCode.MALFORMED


_ENCODED_ZERO_SIGNATURE = 'A' * 86


@pytest.mark.parametrize(
    'raw',
    [
        b'not JSON',
        b'{"key_id":"first","key_id":"second","signature":"invalid"}',
        json.dumps({'key_id': 'key', 'signature': _ENCODED_ZERO_SIGNATURE, 'extra': 0}).encode(),
        json.dumps({'key_id': '', 'signature': _ENCODED_ZERO_SIGNATURE}).encode(),
        json.dumps({'key_id': 'k' * 81, 'signature': _ENCODED_ZERO_SIGNATURE}).encode(),
        *(
            json.dumps({'key_id': 'key', 'signature': signature}).encode()
            for signature in (
                'A' * 85,
                'A' * 85 + 'B',
                'A' * 85 + '+',
                'A' * 85 + '/',
                'A' * 86 + '==',
            )
        ),
    ],
)
def test_parse_signature_rejects_malformed_envelopes(raw: bytes) -> None:
    """Reject malformed detached signature envelopes."""
    with pytest.raises(ReleaseError) as caught:
        parse_signature(raw)
    assert caught.value.code == ErrorCode.MALFORMED


@pytest.mark.parametrize(
    'obj',
    [{'value': 1}, [], ['channel', 'test'], 'test', 1, None],
    ids=['missing-channel', 'empty-array', 'array', 'string', 'number', 'null'],
)
@pytest.mark.parametrize('channel', ['test', 'production'])
def test_verifier_requires_an_object_manifest_with_a_channel(
    key: Ed25519PrivateKey, obj: object, channel: Channel
) -> None:
    """Require an authenticated manifest to be an object with a channel."""
    anchors = _anchors(key, channel)
    raw = canonical_bytes(obj)
    for manifest in (obj, raw):
        with pytest.raises(ReleaseError) as caught:
            verify(manifest, _sign(obj, key), anchors, channel)
        assert caught.value.code == ErrorCode.MALFORMED
