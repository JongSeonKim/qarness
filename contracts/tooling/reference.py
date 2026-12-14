"""계약 벡터의 참조 판정기. 묶음 파일만 읽고, 벡터가 계약과 서로 맞는지 확인한다.

- 스키마 검증은 Draft 2020-12에 format 검사를 켠다(date-time 오프셋 필수, uri, uuid).
- 릴리스 판정과 서명 검증은 E05 x-release와 E01 x-headers의 규칙을 그대로 따른다.
- `http`·`state` 벡터는 D/* 경로를 흉내 내는 작은 참조 모델로 돌린다. 운영 서버가 아니며, 서버(PR-09)와
  대몬은 같은 벡터를 각자의 구현으로 돌린다.
"""

import copy
import datetime as dt
import re
import uuid

from dataclasses import dataclass, field
from threading import Lock
from typing import TYPE_CHECKING, Any, cast

import rfc8785

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from contracts.tooling.common import (
    E01_ID,
    E05_ID,
    PROTOCOL,
    SCHEMA_FILES,
    Json,
    b64_decode,
    b64url,
    b64url_decode,
    read_json,
    sha256_hex,
    strict_loads,
)
from contracts.tooling.keys import ECDSA, TestKey, load_keys, load_public_p256

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

FORMATS = Draft202012Validator.FORMAT_CHECKER
_DIGEST = re.compile(r'^[0-9a-f]{64}$')
# 태그 없이 digest로만 고정한 참조. 저장소 이름이 계약 경로와 같은지는 image_repository가 따로 본다.
_IMAGE = re.compile(r'^(?P<repo>[a-z0-9.-]+(?:/[a-z0-9._-]+)+)@sha256:(?P<digest>[0-9a-f]{64})$')
ROLES = ('daemon', 'tc', 'review')


class Schemas:
    """묶음의 두 스키마. `$defs` 이름으로 검증기를 만든다."""

    def __init__(self, bundle: Path) -> None:
        self.documents = {schema_id: read_json(bundle / path) for schema_id, path in SCHEMA_FILES.items()}
        resources = [(schema_id, Resource.from_contents(doc)) for schema_id, doc in self.documents.items()]
        self.registry: Registry[Any] = Registry().with_resources(resources)
        for doc in self.documents.values():
            Draft202012Validator.check_schema(doc)

    def validator(self, ref: str) -> Draft202012Validator:
        return Draft202012Validator({'$ref': ref}, registry=self.registry, format_checker=FORMATS)

    def is_valid(self, ref: str, instance: Json) -> bool:
        return self.validator(ref).is_valid(instance)

    def defs(self, schema_id: str) -> dict[str, Json]:
        return cast('dict[str, Json]', self.documents[schema_id]['$defs'])


def schema_ref(target: str) -> str:
    """`schemas/e05.schema.json#/$defs/Release` 같은 벡터 target을 스키마 `$id` 기준 참조로 바꾼다."""
    path, _, fragment = target.partition('#')
    by_path = {file: schema_id for schema_id, file in SCHEMA_FILES.items()}
    return f'{by_path[path]}#{fragment}'


def canonical(value: Json) -> bytes:
    return rfc8785.dumps(value)


def verify(algorithm: str, public_raw: bytes, data: bytes, signature: bytes) -> bool:
    """Ed25519(원시 32바이트 공개키) 또는 ECDSA P-256 SHA-256 X9.62 DER(X9.63 65바이트 공개키) 검증."""
    try:
        if algorithm == 'Ed25519':
            Ed25519PublicKey.from_public_bytes(public_raw).verify(signature, data)
        elif algorithm == 'ECDSA-P256-SHA256':
            load_public_p256(public_raw).verify(signature, data, ECDSA)
        else:
            return False
    except InvalidSignature, ValueError:
        return False
    return True


def _decode_sig(text: object) -> bytes | None:
    try:
        return b64url_decode(text) if isinstance(text, str) else None
    except ValueError:
        return None


# ---------------------------------------------------------------- 릴리스 판정


@dataclass(frozen=True)
class ReleasePolicy:
    """받는 쪽의 판정 조건. 대몬은 allowlist가 없고(None), 서버는 승인 목록 행을 대조한다."""

    mode: str  # test | production
    trusted_keys: list[dict[str, str]]  # [{key_id, key}] key는 시험 키 파일의 key_id
    contract_sha256: str
    platform: str
    allowlist: list[dict[str, Json]] | None = None

    @classmethod
    def from_json(cls, value: Mapping[str, Json]) -> ReleasePolicy:
        return cls(
            mode=value['mode'],
            trusted_keys=value['trusted_keys'],
            contract_sha256=value['contract_sha256'],
            platform=value['platform'],
            allowlist=value.get('allowlist'),
        )


def production_trust_allowed(entries: list[tuple[str, str]], keys: Mapping[str, TestKey], prefix: str) -> bool:
    """운영 신뢰 목록의 모든 항목을 묶음 공개키에서 다시 계산한 SPKI 지문과 대조한다."""
    test_spkis = {sha256_hex(key.spki_der) for key in keys.values()}
    return all(not key_id.startswith(prefix) and fingerprint not in test_spkis for key_id, fingerprint in entries)


def _release_trust_allowed(policy: ReleasePolicy, keys: Mapping[str, TestKey], prefix: str) -> bool:
    try:
        entries = [(entry['key_id'], sha256_hex(keys[entry['key']].spki_der)) for entry in policy.trusted_keys]
    except KeyError:
        return False
    return production_trust_allowed(entries, keys, prefix)


def check_release(  # ruff:ignore[complex-structure] - 계약 검사 목록을 한 곳에 나열한다
    data: bytes, signature: Json, policy: ReleasePolicy, keys: Mapping[str, TestKey], schemas: Schemas
) -> set[str]:
    """릴리스 명세 바이트와 분리 서명을 판정해 실패한 검사 이름을 모두 돌려준다. 빈 집합이면 통과다.

    검사 이름은 E05 x-release.required_checks에 `schema`(엄격 JSON·스키마·RFC 8785 바이트)와
    `allowlist`(서버 승인 목록)를 더한 것이다. `image_manifest_type`은 레지스트리 응답이 있어야 하므로
    `manifest` 벡터(`check_manifest`)가 맡고, 역할 표지 대조는 실제 이미지 설정이 필요해 여기서 보지 않는다.
    """
    rules = schemas.documents[E05_ID]['x-release']
    failures: set[str] = set()
    try:
        release = strict_loads(data)
    except ValueError:
        return {'schema'}
    if canonical(release) != data or not schemas.is_valid(f'{E05_ID}#/$defs/Release', release):
        failures.add('schema')
    release = cast('dict[str, Json]', release) if isinstance(release, dict) else {}

    key_id = signature.get('key_id') if isinstance(signature, dict) else None
    sig = _decode_sig(signature.get('signature')) if isinstance(signature, dict) else None
    trusted = next((entry for entry in policy.trusted_keys if entry['key_id'] == key_id), None)
    key = keys.get(trusted['key']) if trusted else None
    if key is None or (
        policy.mode == 'production'
        and not _release_trust_allowed(policy, keys, rules['production_trust']['reject_key_id_prefix'])
    ):
        failures.add('issuer')
    if (
        not schemas.is_valid(f'{E05_ID}#/$defs/Signature', signature)
        or sig is None
        or key is None
        or not verify(key.algorithm, key.raw_public, data, sig)
    ):
        failures.add('signature')

    if release.get('protocol') != PROTOCOL or release.get('worker_protocol') != PROTOCOL:
        failures.add('exact_version')
    if release.get('contract_sha256') != policy.contract_sha256:
        failures.add('contract_sha256')
    if release.get('linux_platform') != policy.platform:
        failures.add('platform')
    images = release.get('images')
    images = cast('dict[str, Json]', images) if isinstance(images, dict) else {}
    matches = {role: _IMAGE.match(ref) if isinstance(ref, str) else None for role, ref in images.items()}
    if set(images) != set(ROLES) or not all(matches.values()):
        failures.add('image_digest')
    found = {role: match for role, match in matches.items() if match}
    channel = release.get('channel')
    if any(
        channel not in {'test', 'production'}
        or match.group('repo') != rules['image_repository'].format(channel=channel, role=role)
        for role, match in found.items()
    ):
        failures.add('image_repository')
    if len({match.group('digest') for match in found.values()}) != len(found):
        failures.add('role')
    if release.get('channel') != ('test' if policy.mode == 'test' else 'production'):
        failures.add('channel')
    if policy.allowlist is not None:
        row = {name: release.get(name) for name in ('protocol', 'contract_sha256', 'runner_release', 'linux_platform')}
        row |= {'manifest_sha256': sha256_hex(data), 'channel': release.get('channel')}
        if not any(
            {k: v for k, v in entry.items() if k != 'enabled'} == row and entry['enabled'] for entry in policy.allowlist
        ):
            failures.add('allowlist')
    return failures


def check_manifest(reference: str, raw: bytes, schemas: Schemas) -> bool:
    """레지스트리에서 받은 매니페스트 원본이 참조 digest와 같고 단일 플랫폼 이미지 유형인지 본다."""
    policy = schemas.documents[E05_ID]['x-release']['image_verification']
    try:
        body = strict_loads(raw)
    except ValueError:
        return False
    return (
        isinstance(body, dict)
        and reference.endswith('@sha256:' + sha256_hex(raw))
        and body.get('mediaType') in policy['allowed_manifest_types']
        and 'manifests' not in body
    )


def check_release_files(names: list[str], schemas: Schemas) -> bool:
    """명세 ORAS 산출물의 파일 이름 목록이 정확히 release.json과 release.sig 한 개씩인지 본다."""
    return sorted(names) == sorted(schemas.documents[E05_ID]['x-release']['artifact']['files_exactly'])


# ---------------------------------------------------------------- D/* 참조 모델


@dataclass
class Response:
    status: int
    body: Json = None

    @property
    def code(self) -> str | None:
        return self.body.get('code') if self.status >= 400 and isinstance(self.body, dict) else None


class Reject(Exception):  # ruff:ignore[error-suffix-on-exception-name] - 응답으로 바뀌는 흐름 제어
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass
class _Nonce:
    purpose: str
    fingerprint: str
    issued_at_ms: int
    used: bool = False


@dataclass
class _Session:
    session_id: str
    device_id: str
    generation: int
    boot_public: bytes
    manifest: str
    issued_at_ms: int
    last_seq: int = 0
    last_body: bytes = b''
    last_seen_at_ms: int | None = None
    request_ids: set[str] = field(default_factory=set[str])


@dataclass
class Request:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes


class ReferenceServer:
    """D/* 경로의 헤더·본문·서명·난수·세션 규칙을 흉내 내는 시험용 모델.

    판정 순서: 경로(404) → 프로토콜·릴리스 헤더(409 UPDATE_REQUIRED) → 본문 스키마(422 INVALID_PAYLOAD)
    → 인증(401) → 상태(409). 요청마다 시계와 상태 변경을 한 임계 구역에서 처리한다.
    """

    def __init__(self, http: Json, fixtures: Json, schemas: Schemas, keys: Mapping[str, TestKey]) -> None:
        self.http = http
        self.fixtures = fixtures
        self.schemas = schemas
        self.keys = keys
        self.server = fixtures['server']
        self.clock_start = dt.datetime.fromisoformat(fixtures['clock_start'])
        self.now_ms = 0
        self._request_lock = Lock()
        self.counter = 0
        self.nonces: dict[str, _Nonce] = {}
        self.sessions: dict[str, _Session] = {}
        self.devices = {
            device['device_id']: device
            | {'public': keys[device['key']].raw_public, 'daemon_key': fixtures['daemon_key']}
            for device in self.server['devices']
        }
        self.timing = http['timing_seconds']

    # ---- 보조
    def _time(self, offset: int) -> str:
        return (self.clock_start + dt.timedelta(milliseconds=self.now_ms, seconds=offset)).strftime(
            '%Y-%m-%dT%H:%M:%SZ'
        )

    def _random(self, label: str) -> str:
        self.counter += 1
        return b64url(bytes.fromhex(sha256_hex(f'reference {label} {self.counter}'.encode())))

    def _uuid(self, label: str) -> str:
        self.counter += 1
        return str(uuid.UUID(bytes=bytes.fromhex(sha256_hex(f'{label} {self.counter}'.encode())[:32]), version=4))

    def _route(self, request: Request) -> dict[str, Json]:
        for route in self.http['routes']:
            pattern = re.sub(r'\\\{[^}]+\\\}', '[^/]+', re.escape(route['path']))
            if route['method'] == request.method and re.fullmatch(pattern, request.path):
                return route
        raise Reject(404, 'NOT_FOUND')

    def _check_release_header(self, headers: Mapping[str, str]) -> str:
        if headers.get('x-qarness-protocol') != PROTOCOL:
            raise Reject(409, 'UPDATE_REQUIRED')
        manifest = headers.get('x-qarness-release', '')
        approved = any(
            row['enabled']
            and row['manifest_sha256'] == manifest
            and row['protocol'] == PROTOCOL
            and row['contract_sha256'] == self.server['contract_sha256']
            for row in self.server['allowlist']
        )
        if not _DIGEST.fullmatch(manifest) or not approved:
            raise Reject(409, 'UPDATE_REQUIRED')
        return manifest

    def _body(self, route: Mapping[str, Json], body: bytes) -> dict[str, Json]:
        if 'input' not in route:
            return {}
        try:
            value = strict_loads(body)
        except ValueError:
            raise Reject(422, 'INVALID_PAYLOAD') from None
        if not self.schemas.is_valid(f'{E01_ID}#/$defs/{route["input"]}', value):
            raise Reject(422, 'INVALID_PAYLOAD')
        return value

    def _signed(self, route: Mapping[str, Json], request: Request, body: Mapping[str, Json]) -> bytes | None:
        """기기 서명과 기동 서명(필요한 경우)이 모두 유효하면 난수를 소비한다."""
        headers = request.headers
        nonce = self.nonces.get(headers.get('x-qarness-nonce', ''))
        if nonce is None or not 0 <= self.now_ms - nonce.issued_at_ms < self.timing['nonce'] * 1000:
            raise Reject(401, 'INVALID_PROOF')
        if nonce.used:
            raise Reject(401, 'NONCE_REPLAY')
        if route['purpose'] == 'pair':
            try:
                public = b64url_decode(body['public_key'])
                load_public_p256(public)
            except ValueError:
                raise Reject(401, 'INVALID_PROOF') from None
        else:
            device = self.devices.get(cast('str', body.get('device_id')))
            if device is None:
                raise Reject(401, 'INVALID_PROOF')
            public = device['public']
        if nonce.purpose != route['purpose'] or nonce.fingerprint != sha256_hex(public):
            raise Reject(401, 'INVALID_PROOF')
        release = next(r for r in self.server['allowlist'] if r['manifest_sha256'] == headers['x-qarness-release'])
        signed: dict[str, Json] = {
            'protocol': PROTOCOL,
            'runner_release': release['runner_release'],
            'instance_id': self.server['instance_id'],
            'origin': self.server['origin'],
            'purpose': route['purpose'],
            'nonce': headers['x-qarness-nonce'],
            'fingerprint': nonce.fingerprint,
            'method': request.method,
            'path': request.path,
            'body_sha256': sha256_hex(request.body),
        }
        if 'idempotency-key' in headers:
            signed['idempotency_key'] = headers['idempotency-key']
        data = canonical(signed)
        signature = _decode_sig(headers.get('x-qarness-signature'))
        if signature is None or not verify('ECDSA-P256-SHA256', public, data, signature):
            raise Reject(401, 'INVALID_PROOF')
        boot = self._boot_proof(headers, body, data, public) if route['auth'] == 'key_signed' else None
        nonce.used = True
        return boot

    @staticmethod
    def _boot_proof(headers: Mapping[str, str], body: Mapping[str, Json], data: bytes, public: bytes) -> bytes:
        boot = b64url_decode(body['boot_public_key'])
        signature = _decode_sig(headers.get('x-qarness-boot-signature'))
        if boot == public or signature is None or not verify('ECDSA-P256-SHA256', boot, data, signature):
            raise Reject(401, 'INVALID_PROOF')
        return boot

    def _session(self, request: Request, manifest: str) -> _Session:
        headers = request.headers
        auth = headers.get('authorization', '')
        session = self.sessions.get(auth.removeprefix('Bearer ')) if auth.startswith('Bearer ') else None
        if session is None:
            raise Reject(401, 'INVALID_PROOF')
        if self.now_ms >= session.issued_at_ms + self.timing['session'] * 1000:
            raise Reject(401, 'SESSION_EXPIRED')
        request_id = headers.get('x-qarness-request-id', '')
        if not self.schemas.is_valid(f'{E01_ID}#/$defs/Id', request_id) or request_id in session.request_ids:
            raise Reject(401, 'INVALID_PROOF')
        if manifest != session.manifest:
            raise Reject(409, 'UPDATE_REQUIRED')
        metadata = {
            name: headers[name].strip() for name in self.http['session_proof']['metadata_keys'] if name in headers
        }
        proof = {
            'protocol': PROTOCOL,
            'manifest_sha256': manifest,
            'session_id': session.session_id,
            'request_id': request_id,
            'method': request.method,
            'path': request.path,
            'body_sha256': sha256_hex(request.body),
            'metadata_sha256': sha256_hex(canonical(metadata)),
        }
        signature = _decode_sig(headers.get('x-qarness-boot-signature'))
        if signature is None or not verify('ECDSA-P256-SHA256', session.boot_public, canonical(proof), signature):
            raise Reject(401, 'INVALID_PROOF')
        session.request_ids.add(request_id)
        return session

    # ---- 경로
    def handle(self, at_ms: int, request: Request) -> Response:
        with self._request_lock:
            self.now_ms = at_ms
            try:
                return self._handle(request)
            except Reject as reject:
                body: dict[str, Json] = {
                    'code': reject.code,
                    'reason': 'rejected',
                    'retryable': reject.code == 'SESSION_IN_USE',
                }
                if reject.code == 'UPDATE_REQUIRED':
                    release = self.fixtures['release']
                    body['target'] = {
                        'required_release': release['runner_release'],
                        'install_url': release['install_url'],
                    }
                return Response(reject.status, body)

    def _handle(self, request: Request) -> Response:  # ruff:ignore[complex-structure] - 경로별 분기
        route = self._route(request)
        manifest = self._check_release_header(request.headers)
        body = self._body(route, request.body)
        name = route['route']
        if name == 'POST D/challenges':
            nonce = self._random('nonce')
            self.nonces[nonce] = _Nonce(body['purpose'], body['fingerprint'], self.now_ms)
            output = {
                'nonce': nonce,
                'instance_id': self.server['instance_id'],
                'expires_at': self._time(self.timing['nonce']),
            }
            return Response(201, output)
        if name == 'POST D/pairings':
            self._signed(route, request, body)
            code = 'ABCD-2345'
            return Response(201, {'request_id': self._uuid('pairing'), 'code': code, 'expires_at': self._time(300)})
        if name == 'POST D/sessions':
            device = self.devices.get(body['device_id'])
            if device is None or request.headers.get('authorization') != f'Bearer {device["daemon_key"]}':
                raise Reject(401, 'INVALID_PROOF')
            boot = self._signed(route, request, body)
            assert boot is not None  # key_signed 경로는 기동 키를 반환한다.
            if body['generation'] != device['generation']:
                raise Reject(409, 'STALE_GENERATION')
            if body['manifest_sha256'] != manifest:
                raise Reject(409, 'UPDATE_REQUIRED')
            token = self._random('session')
            session_id = self._uuid('session')
            self.sessions[token] = _Session(
                session_id, body['device_id'], body['generation'], boot, manifest, self.now_ms
            )
            return Response(201, {'session_id': session_id, 'token': token, 'expires_at': self._time(900)})
        if name == 'POST D/heartbeat':
            session = self._session(request, manifest)
            if body['session_id'] != session.session_id or body['device_id'] != session.device_id:
                raise Reject(401, 'INVALID_PROOF')
            if body['generation'] != session.generation:
                raise Reject(409, 'STALE_GENERATION')
            replay = body['seq'] == session.last_seq and request.body == session.last_body
            if body['seq'] < session.last_seq or (body['seq'] == session.last_seq and not replay):
                raise Reject(409, 'SEQUENCE_CONFLICT')
            if not replay:
                session.last_seq, session.last_body = body['seq'], request.body
                session.last_seen_at_ms = self.now_ms
            output = {
                'server_time': self._time(0),
                'accepted_seq': body['seq'],
                'desired_versions': {'tc': 0, 'review': 0},
            }
            return Response(200, output)
        if name == 'POST D/sessions/close':
            session = self._session(request, manifest)
            self.sessions = {token: s for token, s in self.sessions.items() if s is not session}
            return Response(204)
        raise NotImplementedError(f'참조 모델이 다루지 않는 경로: {name}')


# ---------------------------------------------------------------- 요청 만들기(벡터의 auth 지시)


def substitute(value: Json, variables: Mapping[str, Json]) -> Json:
    """`{"$var": 이름}`을 앞 단계에서 받아 둔 값으로 바꾼다."""
    if isinstance(value, dict):
        node = cast('dict[str, Json]', value)
        if set(node) == {'$var'}:
            return variables[node['$var']]
        return {key: substitute(item, variables) for key, item in node.items()}
    if isinstance(value, list):
        return [substitute(item, variables) for item in cast('list[Json]', value)]
    return value


class RequestBuilder:
    """벡터의 요청을 실제 바이트와 헤더로 만든다. `auth`가 있으면 서명 헤더를 계산해 넣는다.

    서명 대상은 계약대로 만든다: SignedRequest(E01 x-headers.X-Qarness-Signature), SessionProof(x-runtime
    session_proof_headers). `signed_request`·`session_proof`의 값은 계산한 필드를 덮어써 변조 사례를 만든다.
    """

    def __init__(self, http: Json, fixtures: Json, keys: Mapping[str, TestKey]) -> None:
        self.http = http
        self.fixtures = fixtures
        self.keys = keys

    def _purpose(self, method: str, path: str) -> str:
        for route in self.http['routes']:
            pattern = re.sub(r'\\\{[^}]+\\\}', '[^/]+', re.escape(route['path']))
            if route['method'] == method and re.fullmatch(pattern, path) and 'purpose' in route:
                return route['purpose']
        raise ValueError(f'서명 목적이 없는 경로: {method} {path}')

    def build(self, spec: Mapping[str, Json], variables: Mapping[str, Json]) -> Request:
        spec = cast('dict[str, Json]', substitute(copy.deepcopy(dict(spec)), variables))
        body = canonical(spec['body_json']) if 'body_json' in spec else b64_decode(spec.get('body_b64', ''))
        if spec.get('trailing_space'):
            body += b' '
        headers = {name.lower(): value for name, value in spec.get('headers', {}).items()}
        if auth := spec.get('auth'):
            headers |= self._auth(auth, spec['method'], spec['path'], body, headers)
        return Request(spec['method'], spec['path'], headers, body)

    def _auth(
        self, auth: Mapping[str, Json], method: str, path: str, body: bytes, headers: Mapping[str, str]
    ) -> dict[str, str]:
        server = self.fixtures['server']
        if auth['type'] == 'session':
            boot = self.keys[auth['boot_key']]
            metadata = {
                name: headers[name].strip() for name in self.http['session_proof']['metadata_keys'] if name in headers
            }
            proof = {
                'protocol': PROTOCOL,
                'manifest_sha256': headers.get('x-qarness-release'),
                'session_id': auth['session_id'],
                'request_id': auth['request_id'],
                'method': method,
                'path': path,
                'body_sha256': sha256_hex(body),
                'metadata_sha256': sha256_hex(canonical(metadata)),
            } | auth.get('session_proof', {})
            return {
                'authorization': f'Bearer {auth["token"]}',
                'x-qarness-request-id': auth['request_id'],
                'x-qarness-boot-signature': b64url(boot.sign(canonical(proof))),
            }
        key = self.keys[auth['key']]
        release = self.fixtures['release']
        signed = {
            'protocol': PROTOCOL,
            'runner_release': release['runner_release'],
            'instance_id': server['instance_id'],
            'origin': server['origin'],
            'purpose': self._purpose(method, path),
            'nonce': auth['nonce'],
            'fingerprint': sha256_hex(key.raw_public),
            'method': method,
            'path': path,
            'body_sha256': sha256_hex(body),
        }
        if 'idempotency-key' in headers:
            signed['idempotency_key'] = headers['idempotency-key']
        data = canonical(signed | auth.get('signed_request', {}))
        result = {'x-qarness-nonce': auth['nonce'], 'x-qarness-signature': b64url(key.sign(data))}
        if auth['type'] == 'key_signed':
            result['authorization'] = f'Bearer {auth.get("daemon_key", self.fixtures["daemon_key"])}'
            result['x-qarness-boot-signature'] = b64url(self.keys[auth['boot_key']].sign(data))
        return result


# ---------------------------------------------------------------- 벡터 실행


@dataclass
class Bundle:
    path: Path
    schemas: Schemas
    keys: dict[str, TestKey]
    http: Json
    fixtures: Json

    @classmethod
    def load(cls, path: Path) -> Bundle:
        return cls(
            path,
            Schemas(path),
            load_keys(path),
            read_json(path / 'http.json'),
            read_json(path / 'vectors/fixtures.json'),
        )


def _pointer(document: Json, pointer: str) -> Json:
    node = document
    for part in pointer.lstrip('/').split('/'):
        node = node[part.replace('~1', '/').replace('~0', '~')]
    return node


def _check_response(bundle: Bundle, route: Mapping[str, Json] | None, response: Response) -> str | None:
    """참조 모델의 응답이 계약 스키마를 지키는지 스스로 확인한다."""
    if response.status >= 400:
        ok = bundle.schemas.is_valid(bundle.http['error_body'], response.body)
        return None if ok else f'오류 본문이 Error 스키마에 맞지 않습니다: {response.body}'
    if route is None or response.status not in route['status']:
        return f'경로표에 없는 상태 {response.status}'
    output = route.get('output')
    if output and not bundle.schemas.is_valid(f'{E01_ID}#/$defs/{output}', response.body):
        return f'{output} 스키마에 맞지 않는 응답: {response.body}'
    return None


def _find_route(bundle: Bundle, request: Request) -> dict[str, Json] | None:
    for route in bundle.http['routes']:
        pattern = re.sub(r'\\\{[^}]+\\\}', '[^/]+', re.escape(route['path']))
        if route['method'] == request.method and re.fullmatch(pattern, request.path):
            return route
    return None


def _run_requests(bundle: Bundle, steps: list[Json]) -> list[str]:
    server = ReferenceServer(bundle.http, bundle.fixtures, bundle.schemas, bundle.keys)
    builder = RequestBuilder(bundle.http, bundle.fixtures, bundle.keys)
    variables: dict[str, Json] = {}
    problems: list[str] = []
    for index, step in enumerate(steps):
        request = builder.build(step['request'], variables)
        token = request.headers.get('authorization', '').removeprefix('Bearer ')
        session = server.sessions.get(token)
        last_seen = session.last_seen_at_ms if session else None
        response = server.handle(step.get('at_ms', step.get('at_s', 0) * 1000), request)
        expect = step['expect']
        got = {'accept': 200 <= response.status < 300, 'status': response.status, 'code': response.code}
        for name in ('target', 'accepted_seq'):
            if name in expect:
                got[name] = response.body.get(name) if isinstance(response.body, dict) else None
        if 'nonce_consumed' in expect:
            got['nonce_consumed'] = server.nonces[request.headers['x-qarness-nonce']].used
        if 'liveness_updated' in expect:
            got['liveness_updated'] = session is not None and session.last_seen_at_ms != last_seen
        if got != expect:
            problems.append(f'단계 {index}: 기대 {expect}, 결과 {got}')
            break
        if problem := _check_response(bundle, _find_route(bundle, request), response):
            problems.append(f'단계 {index}: {problem}')
        for name, pointer in step.get('capture', {}).items():
            variables[name] = _pointer(response.body, pointer)
    return problems


def _compare(kind: str, got: Json, want: Json) -> list[str]:
    return [] if got == want else [f'{kind} 판정 {got}, 기대 {want}']


def _run_release(bundle: Bundle, input_: Json, expect: Json) -> list[str]:
    policy = ReleasePolicy.from_json(input_['policy'])
    data = b64_decode(input_['release_b64'])
    failures = check_release(data, input_['signature'], policy, bundle.keys, bundle.schemas)
    got = {'accept': not failures, 'reject': sorted(failures)}
    return _compare('release', got, {'accept': expect['accept'], 'reject': sorted(expect.get('reject', []))})


def _run_state(bundle: Bundle, vector: Json) -> list[str]:
    input_, expect = vector['input'], vector['expect']
    rules = bundle.http['request_validation']
    if vector['target'] == 'request_validation.nonce.daemon_retry':
        retry = rules['nonce']['daemon_retry']
        allowed = (
            input_['response'] == retry['trigger']
            and input_['auth'] in retry['auth']
            and input_['retries'] < retry['max_retries_per_operation']
        )
        return _compare('nonce_retry', allowed, expect['accept'])
    if vector['target'] == 'request_validation.heartbeat.on_sequence_conflict':
        recovery = rules['heartbeat']['on_sequence_conflict']
        steps = recovery['steps'] if input_['response'] == recovery['trigger'] else []
        return _compare('heartbeat_recovery', steps, expect['steps'])
    return _run_requests(bundle, input_['steps'])


def _run_release_vector(bundle: Bundle, vector: Json) -> list[str]:
    if vector['target'] == 'x-release.production_trust':
        trust = bundle.schemas.documents[E05_ID]['x-release']['production_trust']
        entries = [(entry['key_id'], entry['spki_sha256']) for entry in vector['input']['trusted_keys']]
        accepted = production_trust_allowed(entries, bundle.keys, trust['reject_key_id_prefix'])
        return _compare('production_trust', accepted, vector['expect']['accept'])
    return _run_release(bundle, vector['input'], vector['expect'])


_RUNNERS: dict[str, Any] = {
    'schema': lambda b, v: _compare(
        'schema', b.schemas.is_valid(schema_ref(v['target']), v['input']), v['expect']['accept']
    ),
    'canonical': lambda b, v: _compare(
        'canonical',
        b64url(canonical(strict_loads(b64url_decode(v['input']['json_b64'])))),
        v['expect']['canonical_b64'],
    ),
    'signature': lambda b, v: _run_signature(b, v['input'], v['expect']),
    'release': _run_release_vector,
    'manifest': lambda b, v: _compare(
        'manifest',
        check_manifest(v['input']['reference'], b64_decode(v['input']['manifest_b64']), b.schemas),
        v['expect']['accept'],
    ),
    'release-files': lambda b, v: _compare(
        'release-files', check_release_files(v['input']['files'], b.schemas), v['expect']['accept']
    ),
    'transition': lambda b, v: _compare(
        'transition', b.http['session']['transition'][v['input']['from']].get(v['input']['event']), v['expect']['to']
    ),
    'http': lambda b, v: _run_requests(b, [{'request': v['input']['request'], 'expect': v['expect']}]),
    'state': _run_state,
}


def run_vector(bundle: Bundle, vector: Json) -> list[str]:
    """벡터 하나를 판정한다. 기대와 다르면 문제 목록을 돌려준다."""
    if vector['enforced_by'] not in {'server', 'daemon', 'both'}:
        return [f'enforced_by 값이 잘못되었습니다: {vector["enforced_by"]}']
    runner = _RUNNERS.get(vector['kind'])
    return runner(bundle, vector) if runner else [f'알 수 없는 kind: {vector["kind"]}']


def _run_signature(bundle: Bundle, input_: Json, expect: Json) -> list[str]:
    problems: list[str] = []
    data = b64url_decode(input_['canonical_b64'])
    if (canonical(input_['document']) == data) != expect['canonical_match']:
        problems.append('정규화 바이트 일치 여부가 기대와 다릅니다')
    key = bundle.keys[input_['key']]
    signature = _decode_sig(input_['signature'])
    valid = signature is not None and verify(input_['algorithm'], key.raw_public, data, signature)
    if valid != expect['valid']:
        problems.append(f'서명 검증 {valid}, 기대 {expect["valid"]}')
    if 'schema' in input_ and not bundle.schemas.is_valid(schema_ref(input_['schema']), input_['document']):
        problems.append('서명 대상 문서가 스키마에 맞지 않습니다')
    return problems
