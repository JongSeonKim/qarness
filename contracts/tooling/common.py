"""묶음 도구가 함께 쓰는 경로, 인코딩, 엄격한 JSON 읽기."""

import base64
import hashlib
import json
import re

from pathlib import Path
from typing import Any

PROTOCOL = '1.0.0'
CONTRACTS_DIR = Path(__file__).resolve().parents[1]
BUNDLE_DIR = CONTRACTS_DIR / 'daemon' / PROTOCOL
SUMS_NAME = 'SHA256SUMS'
# SHA256SUMS에 넣지 않는 경로. 목록 자신과, 묶음 digest를 담는 서명된 릴리스 예시와 분리 서명이다
# (E05 계약 x-bundle.exclude의 SHA256SUMS, release_instances, detached_signatures).
EXAMPLES_DIR = 'release/examples'
EXAMPLE_FILES = ('release.json', 'release.sig', 'release.tampered.sig')
UNLISTED = frozenset({SUMS_NAME, *(f'{EXAMPLES_DIR}/{name}' for name in EXAMPLE_FILES)})

E01_ID = f'urn:qarness:contract:daemon:{PROTOCOL}:e01'
E05_ID = f'urn:qarness:contract:daemon:{PROTOCOL}:e05'
SCHEMA_FILES = {E01_ID: 'schemas/e01.schema.json', E05_ID: 'schemas/e05.schema.json'}

_B64URL = re.compile(r'^[A-Za-z0-9_-]*$')

type Json = Any


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def b64url(data: bytes) -> str:
    """패딩 없는 base64url."""
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def b64url_decode(text: str) -> bytes:
    """패딩 없는 base64url을 엄격하게 푼다. 패딩, 다른 문자, 정규형이 아닌 끝 비트를 거절한다."""
    if not _B64URL.match(text) or len(text) % 4 == 1:
        raise ValueError('base64url 형식이 아닙니다')
    data = base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))
    if b64url(data) != text:
        raise ValueError('정규형 base64url이 아닙니다')
    return data


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode('ascii')


def b64_decode(text: str) -> bytes:
    return base64.b64decode(text, validate=True)


def _no_duplicates(pairs: list[tuple[str, Json]]) -> dict[str, Json]:
    result: dict[str, Json] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'중복 키: {key}')
        result[key] = value
    return result


def _no_constant(name: str) -> Json:
    raise ValueError(f'JSON이 아닌 상수: {name}')


def strict_loads(data: bytes) -> Json:
    """UTF-8 JSON을 엄격하게 읽는다. BOM, 중복 키, NaN·Infinity를 거절한다."""
    if data.startswith(b'\xef\xbb\xbf'):
        raise ValueError('BOM이 있습니다')
    return json.loads(data.decode('utf-8'), object_pairs_hook=_no_duplicates, parse_constant=_no_constant)


def dump_json(value: Json) -> str:
    """묶음 안 JSON 파일의 고정 표기: 2칸 들여쓰기, 비ASCII 그대로, 끝 개행."""
    return json.dumps(value, ensure_ascii=False, indent=2) + '\n'


def write_json(path: Path, value: Json) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_json(value), encoding='utf-8')


def read_json(path: Path) -> Json:
    return strict_loads(path.read_bytes())
