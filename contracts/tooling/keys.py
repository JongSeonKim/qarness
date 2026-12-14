"""묶음의 공개 시험 키. 운영 키가 아니며, 누구나 같은 키를 다시 만들 수 있게 고정 문구에서 유도한다.

키 바이트는 `release/test-keys/`에만 둔다(gitleaks 허용 경로). key_id는 모두 `test-`로 시작한다.
"""

import hashlib

from dataclasses import dataclass
from typing import TYPE_CHECKING

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from contracts.tooling.common import PROTOCOL, b64url, b64url_decode, read_json, sha256_hex, write_json

if TYPE_CHECKING:
    from pathlib import Path

KEYS_DIR = 'release/test-keys'
RELEASE_KEY = 'test-ed25519-1'
DEVICE_KEY = 'test-p256-device-1'
BOOT_KEY = 'test-p256-boot-1'
# (key_id, 알고리즘, 쓰임)
_SPECS = [
    (RELEASE_KEY, 'Ed25519', 'test 채널 release.json 서명(RFC 8785 바이트)'),
    (DEVICE_KEY, 'ECDSA-P256-SHA256', '기기 서명 X-Qarness-Signature(SignedRequest)'),
    (BOOT_KEY, 'ECDSA-P256-SHA256', '기동 서명 X-Qarness-Boot-Signature(SignedRequest·SessionProof)'),
]
_P256_ORDER = int('FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551', 16)
ECDSA = ec.ECDSA(hashes.SHA256(), deterministic_signing=True)

type Signer = Ed25519PrivateKey | ec.EllipticCurvePrivateKey
type Verifier = Ed25519PublicKey | ec.EllipticCurvePublicKey


@dataclass(frozen=True)
class TestKey:
    key_id: str
    algorithm: str
    private: Signer
    public: Verifier

    @property
    def raw_public(self) -> bytes:
        """Ed25519는 32바이트 원시 공개키, P-256은 X9.63 비압축 65바이트."""
        if isinstance(self.public, Ed25519PublicKey):
            return self.public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return self.public.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

    @property
    def spki_der(self) -> bytes:
        return self.public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)

    def sign(self, data: bytes) -> bytes:
        """Ed25519 서명, 또는 ECDSA P-256 SHA-256 X9.62 DER 서명(RFC 6979 결정적 서명)."""
        if isinstance(self.private, Ed25519PrivateKey):
            return self.private.sign(data)
        return self.private.sign(data, ECDSA)


def _seed(key_id: str) -> bytes:
    return hashlib.sha256(f'qarness daemon contract {PROTOCOL} TEST-ONLY public test key {key_id}'.encode()).digest()


def derive(key_id: str, algorithm: str) -> TestKey:
    seed = _seed(key_id)
    if algorithm == 'Ed25519':
        private: Signer = Ed25519PrivateKey.from_private_bytes(seed)
    else:
        private = ec.derive_private_key(int.from_bytes(seed) % (_P256_ORDER - 1) + 1, ec.SECP256R1())
    return TestKey(key_id, algorithm, private, private.public_key())


def write_keys(bundle: Path) -> None:
    directory = bundle / KEYS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    entries = []
    for key_id, algorithm, use in _SPECS:
        key = derive(key_id, algorithm)
        pkcs8 = key.private.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        spki = key.public.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        (directory / f'{key_id}.private.pem').write_bytes(pkcs8)
        (directory / f'{key_id}.public.pem').write_bytes(spki)
        entry = {
            'key_id': key_id,
            'algorithm': algorithm,
            'use': use,
            'test_only': True,
            'private_key_file': f'{key_id}.private.pem',
            'public_key_file': f'{key_id}.public.pem',
            'public_key': b64url(key.raw_public),
            'spki_sha256': sha256_hex(key.spki_der),
        }
        if algorithm != 'Ed25519':
            entry['fingerprint'] = sha256_hex(key.raw_public)
        entries.append(entry)
    write_json(directory / 'keys.json', {'test_only': True, 'keys': entries})


def load_keys(bundle: Path) -> dict[str, TestKey]:
    """묶음 파일에서 시험 키를 읽는다. keys.json의 공개키와 PEM 파일이 서로 맞는지도 확인한다."""
    directory = bundle / KEYS_DIR
    keys: dict[str, TestKey] = {}
    for entry in read_json(directory / 'keys.json')['keys']:
        private = serialization.load_pem_private_key((directory / entry['private_key_file']).read_bytes(), None)
        public = serialization.load_pem_public_key((directory / entry['public_key_file']).read_bytes())
        if not isinstance(private, Ed25519PrivateKey | ec.EllipticCurvePrivateKey) or not isinstance(
            public, Ed25519PublicKey | ec.EllipticCurvePublicKey
        ):
            raise TypeError(f'{entry["key_id"]}: 지원하지 않는 키 형식')
        key = TestKey(entry['key_id'], entry['algorithm'], private, public)
        if not key.key_id.startswith('test-') or b64url_decode(entry['public_key']) != key.raw_public:
            raise ValueError(f'{key.key_id}: key_id 접두사나 공개키가 맞지 않습니다')
        if entry['spki_sha256'] != sha256_hex(key.spki_der):
            raise ValueError(f'{key.key_id}: SPKI 지문이 공개키와 다릅니다')
        if key.private.public_key() != key.public:
            raise ValueError(f'{key.key_id}: 개인키와 공개키가 짝이 아닙니다')
        keys[key.key_id] = key
    return keys


def load_public_p256(raw: bytes) -> ec.EllipticCurvePublicKey:
    """X9.63 비압축 65바이트 P-256 공개키. 곡선 위의 점이 아니면 ValueError."""
    if len(raw) != 65 or raw[0] != 4:
        raise ValueError('X9.63 비압축 P-256 공개키가 아닙니다')
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
