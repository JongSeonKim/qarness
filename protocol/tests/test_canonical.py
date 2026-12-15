import hashlib
import struct

import pytest

from qarness_protocol.canonical import canonical_bytes, manifest_sha256, parse_json
from qarness_protocol.errors import ErrorCode, ReleaseError

pytestmark = pytest.mark.unit


def test_keys_sort_by_utf16_code_units() -> None:
    # U+1F600 sorts before U+FB33 in UTF-16, reversing their code point order.
    """Sort object keys by their UTF-16 code units."""
    obj = {'דּ': 4, '😀': 3, '€': 2, '\r': 1}
    assert canonical_bytes(obj) == '{"\\r":1,"€":2,"😀":3,"דּ":4}'.encode()


def test_unicode_escape_serialization() -> None:
    """Encode JSON string escapes in their canonical form."""
    raw = rb'"\u00e9\ud83d\ude00\/\u000F\u000a\u0022\u005c"'
    assert canonical_bytes(parse_json(raw)) == '"é😀/\\u000f\\n\\"\\\\"'.encode()


def test_number_normalization() -> None:
    """Canonicalize equivalent JSON number representations."""
    assert canonical_bytes([1.0, 1e21, -0.0, 9007199254740991]) == b'[1,1e+21,0,9007199254740991]'


@pytest.mark.parametrize(
    ('hex_bits', 'expected'),
    [
        ('8000000000000000', b'0'),
        ('0000000000000001', b'5e-324'),
        ('7fefffffffffffff', b'1.7976931348623157e+308'),
        ('4340000000000000', b'9007199254740992'),
        ('4430000000000000', b'295147905179352830000'),
        ('44b52d02c7e14af6', b'1e+23'),
        ('444b1ae4d6e2ef4f', b'999999999999999900000'),
        ('3eb0c6f7a0b5ed8d', b'0.000001'),
        ('43143ff3c1cb0959', b'1424953923781206.2'),
    ],
)
def test_rfc8785_appendix_b(hex_bits: str, expected: bytes) -> None:
    """Match RFC 8785 Appendix B number vectors."""
    value: float = struct.unpack('>d', bytes.fromhex(hex_bits))[0]
    assert canonical_bytes(value) == expected
    assert canonical_bytes(parse_json(expected)) == expected


def test_python_integer_outside_safe_domain_is_rejected() -> None:
    """Reject an integer outside the safe JSON number range."""
    with pytest.raises(ReleaseError) as caught:
        canonical_bytes(2**53 + 1)
    assert caught.value.code == ErrorCode.MALFORMED


def test_manifest_hash_ignores_whitespace_and_order() -> None:
    """Keep the manifest digest stable across JSON whitespace and key order."""
    first = parse_json(b'{"z":0,"a":{"b":1,"a":2}}')
    second = parse_json(b'{ "a": { "a": 2, "b": 1.0 }, "z": -0 } \n')
    expected = hashlib.sha256(b'{"a":{"a":2,"b":1},"z":0}').hexdigest()
    assert manifest_sha256(first) == manifest_sha256(second) == expected
