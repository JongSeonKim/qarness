"""대몬 계약 공용 라이브러리가 계약에 필요한 검사를 실제로 하는지 확인한다.

계약 묶음(PR-02)과 서버 검증기(PR-09)는 이 라이브러리 조합에 기대므로, 버전을 바꿔 format 검사가
조용히 꺼지거나 정규화 결과가 달라지면 여기서 먼저 실패한다.
"""

import pytest
import rfc8785

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from jsonschema import Draft202012Validator

pytestmark = pytest.mark.unit

_FORMATS = Draft202012Validator.FORMAT_CHECKER


@pytest.mark.parametrize(
    ['fmt', 'valid', 'invalid'],
    [
        ['uuid', '0b1d6f0e-6c7a-4f43-9d1e-2b7f9f3d1c55', '0b1d6f0e6c7a4f439d1e2b7f9f3d1c55'],
        ['date-time', '2026-12-14T09:30:00+09:00', '2026-12-14T09:30:00'],
        ['uri', 'https://example.com/a?b=1', '/relative/path'],
        ['email', 'owner@example.com', 'owner.example.com'],
    ],
)
def test_format_checker_enforces_contract_formats(fmt: str, valid: str, invalid: str) -> None:
    """계약이 쓰는 format은 검사기가 맞는 값을 통과시키고 틀린 값을 거절한다. date-time은 오프셋이 필수다."""
    schema = {'type': 'string', 'format': fmt}
    validator = Draft202012Validator(schema, format_checker=_FORMATS)

    assert validator.is_valid(valid)
    assert not validator.is_valid(invalid)


def test_ed25519_signature_over_canonical_json() -> None:
    """키 순서와 공백이 달라도 RFC 8785 정규화 바이트가 같고, 그 위의 Ed25519 서명은 변조를 거절한다."""
    key = Ed25519PrivateKey.generate()
    canonical = rfc8785.dumps({'b': [1, 2.5, 'é'], 'a': None})
    signature = key.sign(canonical)

    assert canonical == b'{"a":null,"b":[1,2.5,"\xc3\xa9"]}'
    key.public_key().verify(signature, rfc8785.dumps({'a': None, 'b': [1, 2.5, 'é']}))
    with pytest.raises(InvalidSignature):
        key.public_key().verify(signature, rfc8785.dumps({'a': None, 'b': [1, 2.5, 'e']}))
