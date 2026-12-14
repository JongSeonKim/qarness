"""묶음의 기계 생성 파일을 만든다: 스키마, 경로표, 원본 기록, 시험 키, 공용 고정값, 벡터.

모든 출력은 입력(`contracts/source/` 사본과 이 파일의 사례)에서 결정적으로 나온다. ECDSA 서명은
RFC 6979 결정적 서명을 써서 다시 만들어도 같은 바이트가 나온다. README는 사람이 쓴 파일이라 여기서 만들지 않는다.
"""

import copy
import json

from typing import TYPE_CHECKING, Any

from contracts.tooling.common import PROTOCOL, Json, b64, b64url, sha256_hex, write_json
from contracts.tooling.keys import BOOT_KEY, DEVICE_KEY, RELEASE_KEY, TestKey, derive, write_keys
from contracts.tooling.reference import canonical
from contracts.tooling.vault import (
    E01_DIR,
    E05_DIR,
    Source,
    build_http,
    build_schemas,
    manifest_body,
    source_cases,
    source_transitions,
)

if TYPE_CHECKING:
    from pathlib import Path

E05 = 'schemas/e05.schema.json#/$defs/'
E01 = 'schemas/e01.schema.json#/$defs/'
PREFIX = '/api/v1/daemon'
DEVICE_ID = '01010101-0101-4101-8101-010101010101'
INSTANCE_ID = '03030303-0303-4303-8303-030303030303'
SESSION_ID = '04040404-0404-4404-8404-040404040404'
ORIGIN = 'https://qa.example.org'
OTHER_DIGEST = 'e' * 64
# 시험 대몬 키. 엔트로피가 낮은 고정값이라 비밀이 아니다.
DAEMON_KEY = 'qwd_' + ('TESTONLY' * 6)[:43]
# 받는 쪽(서버·대몬)이 판정할 때 어느 쪽이 거절해야 하는지. 요청 본문은 서버, 응답은 대몬이 거절한다.
SIDE = {
    'Release': 'both',
    'Signature': 'both',
    'SignedRequest': 'both',
    'SessionProof': 'both',
    'Error': 'daemon',
    'AssignmentModel': 'daemon',
    'Observation': 'server',
    'ChallengeRequest': 'server',
    'Pair': 'server',
    'Proof': 'server',
    'Connect': 'server',
    'StatusRequest': 'server',
    'Heartbeat': 'server',
    'Change': 'server',
    'Applied': 'server',
    'Challenge': 'daemon',
    'PairRef': 'daemon',
    'Claimed': 'daemon',
    'Session': 'daemon',
    'Registration': 'daemon',
    'Receipt': 'daemon',
    'Setting': 'daemon',
    'SettingView': 'daemon',
}


def _vector(id_: str, kind: str, target: str, enforced_by: str, input_: Json, expect: Json, **extra: Json) -> Json:
    return {
        'id': id_,
        'kind': kind,
        'target': target,
        'enforced_by': enforced_by,
        'input': input_,
        'expect': expect,
    } | extra


class Author:
    def __init__(self, source: Source) -> None:
        self.source = source
        self.e05 = source.yaml(f'{E05_DIR}/contract.yaml')
        self.e01 = source.yaml(f'{E01_DIR}/contract.yaml')
        self.e01_tests = source.yaml(f'{E01_DIR}/contract-tests.yaml')
        self.e05_tests = source.yaml(f'{E05_DIR}/contract-tests.yaml')
        self.release: dict[str, Any] = copy.deepcopy(self.e05_tests['fixtures']['release'])
        self.manifest = sha256_hex(canonical(self.release))
        self.release_key = derive(RELEASE_KEY, 'Ed25519')
        self.device = derive(DEVICE_KEY, 'ECDSA-P256-SHA256')
        self.boot = derive(BOOT_KEY, 'ECDSA-P256-SHA256')

    # ------------------------------------------------------------ 공용 고정값
    def fixtures(self) -> Json:
        row = {name: self.release[name] for name in ('protocol', 'contract_sha256', 'runner_release', 'linux_platform')}
        row |= {'manifest_sha256': self.manifest, 'channel': self.release['channel'], 'enabled': True}
        return {
            'description': 'http·state·release 벡터가 함께 쓰는 고정값. 모든 값은 합성 시험값이다.',
            'clock_start': '2000-01-01T00:00:00Z',
            'release': self.release,
            'release_manifest_sha256': self.manifest,
            'daemon_key': DAEMON_KEY,
            'server': {
                'origin': ORIGIN,
                'instance_id': INSTANCE_ID,
                'contract_sha256': self.release['contract_sha256'],
                'allowlist': [row],
                'devices': [{'device_id': DEVICE_ID, 'generation': 2, 'key': DEVICE_KEY}],
            },
        }

    # ------------------------------------------------------------ schema
    def schema_vectors(self) -> list[Json]:
        vectors = [
            _vector(
                f'schema-{label.lower()}-case-{index + 1:02d}',
                'schema',
                f'{E05 if label == "E05" else E01}{name}',
                SIDE[name],
                value,
                {'accept': ok},
                source=f'{label} contract-tests.yaml cases[{index}]',
            )
            for label, _, index, name, ok, value in source_cases(self.source)
        ]
        login = {
            'login': 'authenticated',
            'models': ['example_a'],
            'checked_at': '2000-01-01T00:00:05Z',
            'quota': 'available',
        }
        heartbeat = self.heartbeat_body(SESSION_ID, 1) | {'providers': {'codex': login, 'claude': login}}
        naive = copy.deepcopy(heartbeat)
        naive['providers']['codex']['checked_at'] = '2000-01-01T00:00:05'
        update = {
            'code': 'UPDATE_REQUIRED',
            'reason': 'update required',
            'retryable': False,
            'target': {'required_release': 'candidate', 'install_url': 'https://qa.example.org/runner'},
        }
        signed = self.signed_request('pair', f'{PREFIX}/pairings', b'{}')
        observation = {
            'launch_id': SESSION_ID,
            'seq': 1,
            'provider': 'codex',
            'cli_version': 'test',
            'observed_model': 'example_a',
            'source': 'codex_thread',
        }
        assignment = {
            'device_id': DEVICE_ID,
            'generation': 2,
            'role': 'tc',
            'revision': 1,
            'owner_id': INSTANCE_ID,
            'job_id': SESSION_ID,
            'assignment_no': 1,
            'provider': 'codex',
            'requested_model': 'example_a',
        }
        extra: list[tuple[str, str, Json, bool, str]] = [
            ('heartbeat-ok', 'Heartbeat', heartbeat, True, ''),
            ('heartbeat-datetime-without-offset', 'Heartbeat', naive, False, '오프셋 없는 date-time(format 검사 필수)'),
            ('heartbeat-unknown-field', 'Heartbeat', heartbeat | {'extra': 1}, False, '알 수 없는 필드'),
            ('heartbeat-other-protocol', 'Heartbeat', heartbeat | {'protocol': '1.1.0'}, False, '지원하지 않는 버전'),
            (
                'challenge-datetime-without-offset',
                'Challenge',
                {'nonce': 'A' * 43, 'instance_id': INSTANCE_ID, 'expires_at': '2000-01-01T00:01:00'},
                False,
                '오프셋 없는 date-time',
            ),
            (
                'session-datetime-offset',
                'Session',
                {'session_id': SESSION_ID, 'token': 'A' * 43, 'expires_at': '2000-01-01T09:15:00+09:00'},
                True,
                '오프셋이 있으면 Z가 아니어도 받는다',
            ),
            ('error-update-required', 'Error', update, True, ''),
            (
                'error-update-required-without-target',
                'Error',
                {k: v for k, v in update.items() if k != 'target'},
                False,
                '',
            ),
            ('error-update-required-retryable', 'Error', update | {'retryable': True}, False, ''),
            (
                'error-update-required-http-install-url',
                'Error',
                update | {'target': {'required_release': 'candidate', 'install_url': 'http://qa.example.org/runner'}},
                False,
                '설치 주소는 https만',
            ),
            (
                'error-unknown-field',
                'Error',
                {'code': 'NOT_FOUND', 'reason': 'x', 'retryable': False, 'detail': 'x'},
                False,
                '',
            ),
            ('signed-request-ok', 'SignedRequest', signed, True, ''),
            ('signed-request-unknown-field', 'SignedRequest', signed | {'extra': 'x'}, False, '알 수 없는 필드'),
            (
                'signed-request-other-protocol',
                'SignedRequest',
                signed | {'protocol': '1.1.0'},
                False,
                '지원하지 않는 버전',
            ),
            (
                'signed-request-defaults-without-idempotency-key',
                'SignedRequest',
                signed | {'purpose': 'defaults', 'method': 'PUT', 'path': f'{PREFIX}/defaults/tc'},
                False,
                'defaults 목적은 idempotency_key 필수',
            ),
            (
                'signed-request-pair-with-idempotency-key',
                'SignedRequest',
                signed | {'idempotency_key': SESSION_ID},
                False,
                '',
            ),
            ('signed-request-console-path', 'SignedRequest', signed | {'path': '/api/v1/console/me/daemon'}, False, ''),
            ('observation-codex', 'Observation', observation, True, ''),
            (
                'observation-unknown-with-reason',
                'Observation',
                observation | {'source': 'unknown', 'observed_model': None, 'reason': 'missing'},
                True,
                '',
            ),
            ('observation-codex-with-reason', 'Observation', observation | {'reason': 'missing'}, False, ''),
            ('observation-claude-from-codex-source', 'Observation', observation | {'provider': 'claude'}, False, ''),
            ('assignment-model-ok', 'AssignmentModel', assignment, True, ''),
            ('assignment-model-unknown-field', 'AssignmentModel', assignment | {'extra': 1}, False, ''),
            ('assignment-model-generation-zero', 'AssignmentModel', assignment | {'generation': 0}, False, ''),
        ]
        for slug, name, value, ok, note in extra:
            schema = E05 if name in {'Release', 'Signature'} else E01
            vector = _vector(f'schema-{slug}', 'schema', f'{schema}{name}', SIDE[name], value, {'accept': ok})
            vectors.append(vector | ({'note': note} if note else {}))
        return vectors

    # ------------------------------------------------------------ canonical
    def canonical_vectors(self) -> list[Json]:
        texts = [
            ('key-order-utf16', '{"b":1,"a":2,"é":3,"€":4,"😀":5,"A":6,"דּ":7}'),
            ('numbers', '[1.0, -0.0, 1e21, 1e-7, 0.000001, 123456789012345.6, 333333333.33333329, 4.5e-10]'),
            ('string-escapes', '["\\u0000\\u001f\\"\\\\/\\u007f", "\\u00e9\\u2028", "\\ud83d\\ude00"]'),
            ('whitespace-and-nesting', '{ "z" : [ true , false , null ] ,\n "a" : { "y" : "x" , "b" : [ ] } }'),
            ('release-pretty', json.dumps(self.release, indent=2, ensure_ascii=True)),
        ]
        return [
            _vector(
                f'canonical-{slug}',
                'canonical',
                'RFC8785',
                'both',
                {'json_b64': b64url(text.encode())},
                {'canonical_b64': b64url(canonical(json.loads(text)))},
            )
            for slug, text in texts
        ]

    # ------------------------------------------------------------ signature
    def signed_request(self, purpose: str, path: str, body: bytes, **extra: str) -> dict[str, Any]:
        return {
            'protocol': PROTOCOL,
            'runner_release': self.release['runner_release'],
            'instance_id': INSTANCE_ID,
            'origin': ORIGIN,
            'purpose': purpose,
            'nonce': b64url(bytes.fromhex(sha256_hex(b'fixed nonce'))),
            'fingerprint': sha256_hex(self.device.raw_public),
            'method': 'PUT' if purpose == 'defaults' else 'POST',
            'path': path,
            'body_sha256': sha256_hex(body),
        } | extra

    def signature_vectors(self) -> list[Json]:
        vectors: list[Json] = []

        def add(
            slug: str, target: str, key: TestKey, document: Json, data: bytes, signature: bytes, **expect: bool
        ) -> None:
            if target == 'release.sig':
                schema = {'schema': f'{E05}Release'}
            else:
                schema = {'schema': f'{E01}{"SessionProof" if "session_id" in document else "SignedRequest"}'}
            input_ = {
                'algorithm': key.algorithm,
                'key': key.key_id,
                'document': document,
                'canonical_b64': b64url(data),
                'signature': b64url(signature),
            } | schema
            vectors.append(_vector(f'signature-{slug}', 'signature', target, 'both', input_, expect))

        release_bytes = canonical(self.release)
        release_sig = self.release_key.sign(release_bytes)
        tampered = self.release | {'runner_release': 'other'}
        pretty = json.dumps(self.release, indent=2).encode()
        add(
            'release-ok',
            'release.sig',
            self.release_key,
            self.release,
            release_bytes,
            release_sig,
            canonical_match=True,
            valid=True,
        )
        add(
            'release-tampered-document',
            'release.sig',
            self.release_key,
            tampered,
            canonical(tampered),
            release_sig,
            canonical_match=True,
            valid=False,
        )
        add(
            'release-tampered-signature',
            'release.sig',
            self.release_key,
            self.release,
            release_bytes,
            bytes([release_sig[0] ^ 1]) + release_sig[1:],
            canonical_match=True,
            valid=False,
        )
        add(
            'release-signed-non-canonical-bytes',
            'release.sig',
            self.release_key,
            self.release,
            release_bytes,
            self.release_key.sign(pretty),
            canonical_match=True,
            valid=False,
        )
        add(
            'release-non-canonical-bytes',
            'release.sig',
            self.release_key,
            self.release,
            pretty,
            self.release_key.sign(pretty),
            canonical_match=False,
            valid=True,
        )

        pair_body = canonical(self.pair_body())
        signed = self.signed_request('pair', f'{PREFIX}/pairings', pair_body)
        data = canonical(signed)
        der = self.device.sign(data)
        add(
            'device-signed-request-ok',
            'X-Qarness-Signature',
            self.device,
            signed,
            data,
            der,
            canonical_match=True,
            valid=True,
        )
        moved = signed | {'path': f'{PREFIX}/sessions'}
        add(
            'device-tampered-path',
            'X-Qarness-Signature',
            self.device,
            moved,
            canonical(moved),
            der,
            canonical_match=True,
            valid=False,
        )
        add(
            'device-raw-r-s-not-der',
            'X-Qarness-Signature',
            self.device,
            signed,
            data,
            _der_to_raw(der),
            canonical_match=True,
            valid=False,
        )
        add(
            'device-signed-by-boot-key',
            'X-Qarness-Signature',
            self.device,
            signed,
            data,
            self.boot.sign(data),
            canonical_match=True,
            valid=False,
        )
        defaults = self.signed_request('defaults', f'{PREFIX}/defaults/tc', b'{}', idempotency_key=SESSION_ID)
        add(
            'device-defaults-with-idempotency-key',
            'X-Qarness-Signature',
            self.device,
            defaults,
            canonical(defaults),
            self.device.sign(canonical(defaults)),
            canonical_match=True,
            valid=True,
        )
        session = self.signed_request('session', f'{PREFIX}/sessions', canonical(self.connect_body()))
        data = canonical(session)
        add(
            'boot-signed-request-ok',
            'X-Qarness-Boot-Signature',
            self.boot,
            session,
            data,
            self.boot.sign(data),
            canonical_match=True,
            valid=True,
        )
        proof = {
            'protocol': PROTOCOL,
            'manifest_sha256': self.manifest,
            'session_id': SESSION_ID,
            'request_id': DEVICE_ID,
            'method': 'POST',
            'path': f'{PREFIX}/heartbeat',
            'body_sha256': sha256_hex(b'{}'),
            'metadata_sha256': sha256_hex(canonical({'content-type': 'application/json'})),
        }
        proof_sig = self.boot.sign(canonical(proof))
        add(
            'boot-session-proof-ok',
            'X-Qarness-Boot-Signature',
            self.boot,
            proof,
            canonical(proof),
            proof_sig,
            canonical_match=True,
            valid=True,
        )
        changed = proof | {'metadata_sha256': sha256_hex(canonical({}))}
        add(
            'boot-session-proof-tampered-metadata',
            'X-Qarness-Boot-Signature',
            self.boot,
            changed,
            canonical(changed),
            proof_sig,
            canonical_match=True,
            valid=False,
        )
        return vectors

    # ------------------------------------------------------------ release
    def release_vectors(self) -> list[Json]:
        vectors: list[Json] = []
        test_trust = [{'key_id': RELEASE_KEY, 'key': RELEASE_KEY}]
        base_policy = {
            'mode': 'test',
            'trusted_keys': test_trust,
            'contract_sha256': self.release['contract_sha256'],
            'platform': self.release['linux_platform'],
        }
        row = {name: self.release[name] for name in ('protocol', 'contract_sha256', 'runner_release', 'linux_platform')}
        row |= {'manifest_sha256': self.manifest, 'channel': self.release['channel'], 'enabled': True}

        def add(
            slug: str,
            data: bytes,
            reject: list[str],
            *,
            key_id: str = RELEASE_KEY,
            signature: bytes | None = None,
            policy: Json = None,
            enforced_by: str = 'both',
            note: str = '',
        ) -> None:
            sig = self.release_key.sign(data) if signature is None else signature
            input_ = {
                'release_b64': b64(data),
                'signature': {'key_id': key_id, 'signature': b64url(sig)},
                'policy': base_policy | (policy or {}),
            }
            expect: Json = {'accept': not reject} | (
                {'reject': reject, 'status': 409, 'code': 'UPDATE_REQUIRED'} if reject else {}
            )
            vector = _vector(f'release-{slug}', 'release', 'Release', enforced_by, input_, expect)
            vectors.append(vector | ({'note': note} if note else {}))

        def variant(**changes: Json) -> bytes:
            return canonical(self.release | changes)

        good = canonical(self.release)
        images = self.release['images']
        add('test-channel-ok', good, [])
        add('server-allowlisted', good, [], policy={'allowlist': [row]}, enforced_by='server')
        fixtures = self.e05_tests['fixtures']
        production_images = fixtures['production']
        add(
            'amd64-ok',
            variant(linux_platform='linux/amd64', images=fixtures['amd64']),
            [],
            policy={'platform': 'linux/amd64'},
        )
        add(
            'tampered-bytes',
            variant(runner_release='other'),
            ['signature'],
            signature=self.release_key.sign(good),
            note='서명 뒤 바꾼 명세',
        )
        sig = self.release_key.sign(good)
        add('tampered-signature', good, ['signature'], signature=bytes([sig[0] ^ 1]) + sig[1:])
        add(
            'digest-tamper',
            variant(images=images | {'daemon': images['daemon'][:-1] + '0'}),
            ['signature'],
            signature=sig,
            note='서명 뒤 대몬 이미지 digest 변조',
        )
        add('signature-encoding', good, ['signature'], signature=b'', note='빈 서명')
        add(
            'non-canonical-bytes',
            json.dumps(self.release, indent=2).encode(),
            ['schema'],
            note='RFC 8785 바이트가 아닌 명세',
        )
        duplicate = good[:-1] + b',"channel":"test"}'
        add('duplicate-key', duplicate, ['schema'], note='중복 키')
        add('unknown-field', variant(extra_platform_field='unsupported'), ['schema'])
        add('unsupported-version', variant(protocol='1.1.0'), ['exact_version', 'schema'])
        add('other-worker-protocol', variant(worker_protocol='1.1.0'), ['exact_version', 'schema'])
        add('unapproved-contract-digest', good, ['contract_sha256'], policy={'contract_sha256': OTHER_DIGEST})
        add('platform-mismatch', good, ['platform'], policy={'platform': 'linux/amd64'})
        root = images['tc'].split('/test/')[0]
        tc_digest = images['tc'].split('@')[1]
        add(
            'mutable-tag', variant(images=images | {'daemon': f'{root}/test/daemon:latest'}), ['image_digest', 'schema']
        )
        add(
            'tag-and-digest',
            variant(images=images | {'tc': f'{root}/test/tc:latest@{tc_digest}'}),
            ['image_digest', 'schema'],
        )
        add(
            'missing-role',
            variant(images={k: v for k, v in images.items() if k != 'review'}),
            ['image_digest', 'schema'],
        )
        add(
            'role-swap',
            variant(images=images | {'tc': images['review'], 'review': images['tc']}),
            ['image_repository', 'schema'],
            note='tc와 review 교체',
        )
        add(
            'role-reuse',
            variant(images=images | {'review': images['tc']}),
            ['image_repository', 'role', 'schema'],
            note='같은 이미지를 두 역할에',
        )
        add(
            'role-digest-reuse',
            variant(images=images | {'review': f'{root}/test/review@{tc_digest}'}),
            ['role'],
            note='역할마다 다른 digest여야 한다',
        )
        add(
            'other-owner',
            variant(images=images | {'tc': images['tc'].replace('/jongseonkim/', '/other/')}),
            ['image_repository', 'schema'],
        )
        add(
            'nested-path',
            variant(images=images | {'tc': images['tc'].replace('/test/tc@', '/test/nested/tc@')}),
            ['image_repository', 'schema'],
        )
        add(
            'channel-mix',
            variant(images=images | {'daemon': production_images['daemon']}),
            ['image_repository', 'schema'],
            note='test 명세에 production 이미지',
        )
        add('http-install-url', variant(install_url='http://qa.example.org/runner'), ['schema'])
        add('production-release-on-test-instance', variant(channel='production', images=production_images), ['channel'])
        prod = {'mode': 'production', 'trusted_keys': []}
        production = variant(channel='production', images=production_images)
        add(
            'test-key-in-production-by-prefix',
            production,
            ['issuer'],
            policy=prod | {'trusted_keys': test_trust},
            note='운영 신뢰 목록에 잘못 들어간 시험 키도 key_id 접두사 test-로 거절',
        )
        add(
            'test-key-in-production-not-trusted',
            production,
            ['issuer', 'signature'],
            key_id='release-1',
            policy=prod,
            note='접두사를 바꿔도 운영 신뢰 목록에 없는 키라 거절',
        )
        add(
            'test-key-bytes-in-production-trust',
            production,
            ['issuer'],
            key_id='release-1',
            policy=prod | {'trusted_keys': [{'key_id': 'release-1', 'key': RELEASE_KEY}]},
            note='이름을 바꿔 신뢰 목록에 넣은 시험 공개키 바이트도 거절',
        )
        add(
            'test-channel-on-production',
            good,
            ['channel', 'issuer', 'signature'],
            policy=prod,
            note='운영 설정은 test 채널과 시험 키를 모두 거절',
        )
        add(
            'not-allowlisted',
            good,
            ['allowlist'],
            policy={'allowlist': []},
            enforced_by='server',
            note='승인 목록에 없는 조합',
        )
        add(
            'unapproved-runner-release',
            good,
            ['allowlist'],
            policy={'allowlist': [row | {'runner_release': 'other'}]},
            enforced_by='server',
        )
        add(
            'disabled-allowlist-row',
            good,
            ['allowlist'],
            policy={'allowlist': [row | {'enabled': False}]},
            enforced_by='server',
        )
        vectors.extend(
            _vector(
                f'release-production-trust-{index + 1:02d}',
                'release',
                'x-release.production_trust',
                'both',
                {'trusted_keys': [{'key_id': key_id, 'spki_sha256': spki} for key_id, spki in entries]},
                {'accept': ok},
                source=f'E05 contract-tests.yaml production_trust[{index}]',
            )
            for index, (ok, entries) in enumerate(self.e05_tests['production_trust'])
        )
        return vectors

    # ------------------------------------------------------------ http
    def headers(self, *, protocol: str | None = PROTOCOL, release: str | None = 'fixture') -> dict[str, str]:
        """대몬 공통 헤더. None을 넘기면 그 헤더를 뺀다. release의 기본값은 고정 명세의 해시다."""
        values = {
            'X-Qarness-Protocol': protocol,
            'X-Qarness-Release': self.manifest if release == 'fixture' else release,
            'Content-Type': 'application/json',
        }
        return {name: value for name, value in values.items() if value is not None}

    def pair_body(self) -> Json:
        return {
            'name': 'test',
            'public_key': b64url(self.device.raw_public),
            'os': 'Linux',
            'runtime': 'docker_rootless',
            'linux_platform': 'linux/arm64',
            'manifest_sha256': self.manifest,
        }

    def challenge_body(self, purpose: str = 'pair', key: TestKey | None = None) -> Json:
        return {'purpose': purpose, 'fingerprint': sha256_hex((key or self.device).raw_public)}

    def heartbeat_body(self, session_id: Json, seq: int, **changes: Json) -> dict[str, Any]:
        login = {
            'login': 'authenticated',
            'models': ['example_a'],
            'checked_at': '2000-01-01T00:00:05Z',
            'quota': 'available',
        }
        role = {'revision': 0, 'selection': None, 'readiness': 'unknown'}
        return {
            'device_id': DEVICE_ID,
            'generation': 2,
            'session_id': session_id,
            'seq': seq,
            'protocol': PROTOCOL,
            'runner_release': self.release['runner_release'],
            'manifest_sha256': self.manifest,
            'integrity': 'verified',
            'docker': {'state': 'ready', 'reason': None},
            'providers': {'codex': login, 'claude': login | {'models': ['example_b']}},
            'roles': {'tc': role, 'review': role},
            'slots': {
                'used': 0,
                'total': 2,
                'by_provider': {'codex': {'used': 0, 'total': 1}, 'claude': {'used': 0, 'total': 1}},
            },
        } | changes

    def http_vectors(self) -> list[Json]:
        def request(path: str, body: bytes, headers: dict[str, str] | None = None, method: str = 'POST') -> Json:
            return {
                'method': method,
                'path': f'{PREFIX}/{path}',
                'headers': headers or self.headers(),
                'body_b64': b64(body),
            }

        challenge = canonical(self.challenge_body())
        heartbeat = canonical(self.heartbeat_body(SESSION_ID, 1))
        cases = [
            (
                'unknown-field',
                'POST D/challenges',
                request('challenges', canonical(self.challenge_body() | {'extra': 'x'})),
                422,
                'INVALID_PAYLOAD',
                '알 수 없는 필드',
            ),
            ('invalid-json', 'POST D/challenges', request('challenges', b'{"purpose":'), 422, 'INVALID_PAYLOAD', ''),
            (
                'duplicate-key',
                'POST D/challenges',
                request('challenges', challenge[:-1] + b',"purpose":"pair"}'),
                422,
                'INVALID_PAYLOAD',
                '중복 키',
            ),
            (
                'unknown-purpose',
                'POST D/challenges',
                request('challenges', canonical(self.challenge_body('unlock'))),
                422,
                'INVALID_PAYLOAD',
                '',
            ),
            ('unknown-path', 'POST D/unknown', request('unknown', challenge), 404, 'NOT_FOUND', ''),
            (
                'pairing-without-signature',
                'POST D/pairings',
                request('pairings', canonical(self.pair_body())),
                401,
                'INVALID_PROOF',
                '',
            ),
            (
                'session-without-daemon-key',
                'POST D/sessions',
                request('sessions', canonical(self.connect_body())),
                401,
                'INVALID_PROOF',
                '',
            ),
            (
                'heartbeat-without-session',
                'POST D/heartbeat',
                request('heartbeat', heartbeat),
                401,
                'INVALID_PROOF',
                '',
            ),
            (
                'heartbeat-datetime-without-offset',
                'POST D/heartbeat',
                request('heartbeat', canonical(self.naive_heartbeat(SESSION_ID))),
                422,
                'INVALID_PAYLOAD',
                '오프셋 없는 date-time',
            ),
        ]
        target = {'required_release': self.release['runner_release'], 'install_url': self.release['install_url']}
        approved = self.e01_tests['fixtures']['digest']
        vectors = [
            _vector(
                f'http-release-headers-{index + 1:02d}',
                'http',
                'POST D/challenges',
                'server',
                {
                    'request': request(
                        'challenges',
                        challenge,
                        self.headers(protocol=protocol, release='fixture' if digest == approved else digest),
                    )
                },
                {'accept': status < 300, 'status': status, 'code': code}
                | ({'target': target} if code == 'UPDATE_REQUIRED' else {}),
                source=f'E01 contract-tests.yaml release_headers[{index}]',
            )
            for index, (protocol, digest, status, code) in enumerate(self.e01_tests['release_headers'])
        ]
        for slug, target, req, status, code, note in cases:
            expect = {'accept': status < 300, 'status': status, 'code': code}
            vector = _vector(f'http-{slug}', 'http', target, 'server', {'request': req}, expect)
            vectors.append(vector | ({'note': note} if note else {}))
        return vectors

    def connect_body(self, generation: int = 2, boot: TestKey | None = None) -> Json:
        return {
            'device_id': DEVICE_ID,
            'generation': generation,
            'manifest_sha256': self.manifest,
            'boot_public_key': b64url((boot or self.boot).raw_public),
        }

    def naive_heartbeat(self, session_id: Json) -> Json:
        body = self.heartbeat_body(session_id, 1)
        body['providers']['codex'] = body['providers']['codex'] | {'checked_at': '2000-01-01T00:00:05'}
        return body

    # ------------------------------------------------------------ state
    def _challenge(self, at_s: int, purpose: str = 'pair', key: TestKey | None = None, expect: int = 201) -> Json:
        return {
            'at_s': at_s,
            'request': {
                'method': 'POST',
                'path': f'{PREFIX}/challenges',
                'headers': self.headers(),
                'body_b64': b64(canonical(self.challenge_body(purpose, key))),
            },
            'expect': {'accept': True, 'status': expect, 'code': None},
            'capture': {'nonce': '/nonce'},
        }

    def _pairing(self, at_s: int, status: int, code: str | None, **auth: Json) -> Json:
        return {
            'at_s': at_s,
            'request': {
                'method': 'POST',
                'path': f'{PREFIX}/pairings',
                'headers': self.headers(),
                'body_b64': b64(canonical(self.pair_body())),
                'auth': {'type': 'signed', 'key': DEVICE_KEY, 'nonce': {'$var': 'nonce'}} | auth,
            },
            'expect': {'accept': status < 300, 'status': status, 'code': code},
        }

    def _session(
        self, at_s: int, status: int = 201, code: str | None = None, generation: int = 2, **auth: Json
    ) -> list[Json]:
        return [self._challenge(at_s, 'session'), self._connect(at_s, status, code, generation, **auth)]

    def _connect(
        self,
        at_s: int,
        status: int,
        code: str | None,
        generation: int = 2,
        *,
        boot: TestKey | None = None,
        **auth: Json,
    ) -> Json:
        step = {
            'at_s': at_s,
            'request': {
                'method': 'POST',
                'path': f'{PREFIX}/sessions',
                'headers': self.headers(),
                'body_b64': b64(canonical(self.connect_body(generation, boot))),
                'auth': {'type': 'key_signed', 'key': DEVICE_KEY, 'boot_key': BOOT_KEY, 'nonce': {'$var': 'nonce'}}
                | auth,
            },
            'expect': {'accept': status < 300, 'status': status, 'code': code},
        }
        if status == 201:
            step['capture'] = {'session_id': '/session_id', 'token': '/token'}
        return step

    def _heartbeat(self, at_s: int, seq: int, status: int, code: str | None, body: Json = None, **auth: Json) -> Json:
        return {
            'at_s': at_s,
            'request': {
                'method': 'POST',
                'path': f'{PREFIX}/heartbeat',
                'headers': self.headers(),
                'body_json': body if body is not None else self.heartbeat_body({'$var': 'session_id'}, seq),
                'auth': {
                    'type': 'session',
                    'token': {'$var': 'token'},
                    'session_id': {'$var': 'session_id'},
                    'request_id': f'05050505-0505-4505-8505-{seq:012d}',
                    'boot_key': BOOT_KEY,
                }
                | auth,
            },
            'expect': {'accept': status < 300, 'status': status, 'code': code},
        }

    def state_vectors(self) -> list[Json]:
        var = {'$var': 'session_id'}
        cases: list[tuple[str, str, list[Json], str]] = [
            (
                'pairing-nonce-replay',
                'POST D/pairings',
                [self._challenge(0), self._pairing(1, 201, None), self._pairing(2, 401, 'NONCE_REPLAY')],
                '같은 난수 재사용',
            ),
            (
                'pairing-nonce-before-expiry',
                'POST D/pairings',
                [self._challenge(0), self._pairing(59, 201, None)],
                '난수 60초 안',
            ),
            (
                'pairing-nonce-expired',
                'POST D/pairings',
                [self._challenge(0), self._pairing(60, 401, 'INVALID_PROOF')],
                '난수 60초 경과',
            ),
            (
                'pairing-bad-signature',
                'POST D/pairings',
                [
                    self._challenge(0),
                    self._pairing(1, 401, 'INVALID_PROOF', signed_request={'path': f'{PREFIX}/sessions'}),
                ],
                '다른 경로에 대한 서명',
            ),
            (
                'pairing-other-origin',
                'POST D/pairings',
                [
                    self._challenge(0),
                    self._pairing(1, 401, 'INVALID_PROOF', signed_request={'origin': 'https://other.example.org'}),
                ],
                '다른 정본 origin에 대한 서명',
            ),
            (
                'pairing-nonce-other-purpose',
                'POST D/pairings',
                [self._challenge(0, 'claim'), self._pairing(1, 401, 'INVALID_PROOF')],
                '다른 목적의 난수',
            ),
            (
                'pairing-nonce-other-fingerprint',
                'POST D/pairings',
                [self._challenge(0, 'pair', self.boot), self._pairing(1, 401, 'INVALID_PROOF')],
                '다른 키 지문에 묶인 난수',
            ),
            ('session-ok', 'POST D/sessions', self._session(0), ''),
            (
                'session-other-generation',
                'POST D/sessions',
                self._session(0, 409, 'STALE_GENERATION', generation=1),
                '다른 세대',
            ),
            (
                'session-boot-key-equals-device-key',
                'POST D/sessions',
                self._session(0, 401, 'INVALID_PROOF', boot=self.device, boot_key=DEVICE_KEY),
                '기동 키와 기기 키가 같음',
            ),
            (
                'session-wrong-daemon-key',
                'POST D/sessions',
                self._session(0, 401, 'INVALID_PROOF', daemon_key='qwd_' + 'X' * 43),
                '',
            ),
            ('session-nonce-replay', 'POST D/sessions', [*self._session(0), self._replayed_session(1)], ''),
            (
                'heartbeat-ok',
                'POST D/heartbeat',
                [*self._session(0), self._heartbeat(5, 1, 200, None), self._heartbeat(10, 2, 200, None)],
                '',
            ),
            (
                'heartbeat-datetime-without-offset',
                'POST D/heartbeat',
                [
                    *self._session(0),
                    self._heartbeat(5, 1, 422, 'INVALID_PAYLOAD', self.naive_heartbeat(var)),
                    self._heartbeat(6, 2, 200, None),
                ],
                '오프셋 없는 date-time',
            ),
            (
                'heartbeat-unknown-field',
                'POST D/heartbeat',
                [
                    *self._session(0),
                    self._heartbeat(5, 1, 422, 'INVALID_PAYLOAD', self.heartbeat_body(var, 1, extra=1)),
                ],
                '알 수 없는 필드',
            ),
            (
                'heartbeat-other-generation',
                'POST D/heartbeat',
                [
                    *self._session(0),
                    self._heartbeat(5, 1, 409, 'STALE_GENERATION', self.heartbeat_body(var, 1, generation=1)),
                ],
                '다른 세대',
            ),
            (
                'heartbeat-session-expired',
                'POST D/heartbeat',
                [
                    *self._session(0),
                    self._heartbeat(899, 1, 200, None),
                    self._heartbeat(901, 2, 401, 'SESSION_EXPIRED'),
                ],
                '세션 900초',
            ),
            (
                'heartbeat-bad-boot-signature',
                'POST D/heartbeat',
                [
                    *self._session(0),
                    self._heartbeat(5, 1, 401, 'INVALID_PROOF', session_proof={'path': f'{PREFIX}/sessions/close'}),
                ],
                '',
            ),
            (
                'heartbeat-signed-by-device-key',
                'POST D/heartbeat',
                [*self._session(0), self._heartbeat(5, 1, 401, 'INVALID_PROOF', boot_key=DEVICE_KEY)],
                '세션 토큰만으로는 통과하지 않음',
            ),
            (
                'heartbeat-sequence-conflict',
                'POST D/heartbeat',
                [*self._session(0), self._heartbeat(5, 2, 200, None), self._heartbeat(6, 1, 409, 'SEQUENCE_CONFLICT')],
                '이미 받은 순번보다 작음',
            ),
            (
                'heartbeat-after-close',
                'POST D/heartbeat',
                [*self._session(0), self._close(5), self._heartbeat(6, 1, 401, 'INVALID_PROOF')],
                '',
            ),
        ]
        cases.append((
            'heartbeat-sequence-per-session',
            'POST D/heartbeat',
            [
                *self._session(0),
                self._heartbeat(5, 2, 200, None),
                self._close(6),
                *self._session(7),
                self._heartbeat(8, 1, 200, None),
            ],
            '첫 세션은 첫 수신 순번 2를 받고 새 세션은 1부터 받는다',
        ))
        vectors = [
            self._state_vector(slug, target, steps, **({'note': note} if note else {}))
            for slug, target, steps, note in cases
        ]
        return vectors + self._nonce_flows() + self._heartbeat_flows() + self._daemon_policies()

    def _state_vector(self, slug: str, target: str, steps: list[Json], **extra: Json) -> Json:
        return _vector(
            f'state-{slug}',
            'state',
            target,
            'server',
            {'clock_start': self.fixtures()['clock_start'], 'steps': steps},
            steps[-1]['expect'],
            **extra,
        )

    def _nonce_flows(self) -> list[Json]:
        fingerprint = sha256_hex(self.device.raw_public)
        configs = {
            'valid': {},
            'bad_device': {'key': BOOT_KEY, 'signed_request': {'fingerprint': fingerprint}},
            'bad_boot': {'boot_key': DEVICE_KEY},
            'bad_binding': {'signed_request': {'fingerprint': sha256_hex(self.boot.raw_public)}},
            'stale_generation': {'generation': 1},
        }
        vectors = []
        for index, flow in enumerate(self.e01_tests['nonce_flows']):
            steps = [self._challenge(0, 'session')]
            for at_ms, proof, status, code, consumed in flow:
                step = self._connect(0, status, code, **configs[proof])
                del step['at_s']
                step['at_ms'] = at_ms
                step['expect']['nonce_consumed'] = consumed
                steps.append(step)
            vectors.append(
                self._state_vector(
                    f'nonce-flow-{index + 1:02d}',
                    'POST D/sessions',
                    steps,
                    source=f'E01 contract-tests.yaml nonce_flows[{index}]',
                )
            )
        return vectors

    def _heartbeat_flows(self) -> list[Json]:
        steps = self._session(0)
        var = {'$var': 'session_id'}
        for index, (rid, seq, marker, status, code, updated) in enumerate(self.e01_tests['heartbeat_flow']):
            body = self.heartbeat_body(var, seq)
            if marker == 'changed_field':
                body['docker'] = {'state': 'not_ready', 'reason': 'socket_unavailable'}
            request_id = f'05050505-0505-4505-8505-{int(rid[1:]):012d}'
            step = self._heartbeat(index + 1, seq, status, code, body, request_id=request_id)
            if marker == 'whitespace_only':
                step['request']['trailing_space'] = True
            self._heartbeat_expect(step, seq, updated=updated)
            steps.append(step)
        flow = self._state_vector(
            'heartbeat-flow', 'POST D/heartbeat', steps, source='E01 contract-tests.yaml heartbeat_flow'
        )

        steps = self._session(0)
        for index, (rid, source_body, status, code, updated) in enumerate(self.e01_tests['heartbeat_same_seq']):
            body = source_body | {
                'session_id': var,
                'generation': 2,
                'device_id': DEVICE_ID,
                'manifest_sha256': self.manifest,
                'runner_release': self.release['runner_release'],
            }
            seq = body['seq']
            step = self._heartbeat(index + 1, seq, status, code, body, request_id=rid)
            self._heartbeat_expect(step, seq, updated=updated)
            steps.append(step)
        return [
            flow,
            self._state_vector(
                'heartbeat-same-seq', 'POST D/heartbeat', steps, source='E01 contract-tests.yaml heartbeat_same_seq'
            ),
        ]

    @staticmethod
    def _heartbeat_expect(step: Json, seq: int, *, updated: bool) -> None:
        step['expect']['liveness_updated'] = updated
        if step['expect']['accept']:
            step['expect']['accepted_seq'] = seq

    def _daemon_policies(self) -> list[Json]:
        retry = [
            _vector(
                f'state-nonce-retry-{index + 1:02d}',
                'state',
                'request_validation.nonce.daemon_retry',
                'daemon',
                {'auth': auth, 'retries': retries, 'response': {'status': status, 'code': code}},
                {'accept': retry},
                source=f'E01 contract-tests.yaml nonce_retry[{index}]',
            )
            for index, (auth, retries, status, code, retry) in enumerate(self.e01_tests['nonce_retry'])
        ]
        return retry + [
            _vector(
                f'state-heartbeat-recovery-{index + 1:02d}',
                'state',
                'request_validation.heartbeat.on_sequence_conflict',
                'daemon',
                {'response': {'status': status, 'code': code}},
                {'steps': steps},
                source=f'E01 contract-tests.yaml heartbeat_recovery[{index}]',
            )
            for index, (status, code, steps) in enumerate(self.e01_tests['heartbeat_recovery'])
        ]

    def _replayed_session(self, at_s: int) -> Json:
        step = self._session(at_s)[1]
        del step['capture']
        return step | {'expect': {'accept': False, 'status': 401, 'code': 'NONCE_REPLAY'}}

    def _close(self, at_s: int) -> Json:
        step = self._heartbeat(at_s, 9, 204, None)
        step['request'] = step['request'] | {'path': f'{PREFIX}/sessions/close', 'body_b64': ''}
        del step['request']['body_json']
        step['request']['auth'] = step['request']['auth'] | {'request_id': '05050505-0505-4505-8505-0000000000ff'}
        return step

    def manifest_vectors(self) -> list[Json]:
        tc = self.release['images']['tc'].split('@')[0]
        vectors = []
        for index, (ok, media, has_index) in enumerate(self.e05_tests['manifest_cases']):
            raw = json.dumps(manifest_body(media, index=has_index)).encode()
            vectors.append(
                _vector(
                    f'manifest-case-{index + 1:02d}',
                    'manifest',
                    'x-release.image_verification',
                    'both',
                    {'reference': f'{tc}@sha256:{sha256_hex(raw)}', 'manifest_b64': b64(raw)},
                    {'accept': ok},
                    source=f'E05 contract-tests.yaml manifest_cases[{index}]',
                )
            )
        raw = json.dumps(manifest_body('application/vnd.oci.image.manifest.v1+json', index=False)).encode()
        vectors.append(
            _vector(
                'manifest-digest-mismatch',
                'manifest',
                'x-release.image_verification',
                'both',
                {'reference': f'{tc}@sha256:{"0" * 64}', 'manifest_b64': b64(raw)},
                {'accept': False},
                note='받은 원본의 SHA-256이 참조 digest와 다름',
            )
        )
        return vectors

    def release_files_vectors(self) -> list[Json]:
        return [
            _vector(
                f'release-files-case-{index + 1:02d}',
                'release-files',
                'x-release.artifact.files_exactly',
                'both',
                {'files': names},
                {'accept': ok},
                source=f'E05 contract-tests.yaml release_files[{index}]',
            )
            for index, (ok, names) in enumerate(self.e05_tests['release_files'])
        ]

    def transition_vectors(self) -> list[Json]:
        return [
            _vector(
                f'transition-{state}-{event}'.replace('_', '-'),
                'transition',
                'session',
                'server',
                {'from': state, 'event': event},
                {'to': expected},
                source=f'E01 contract-tests.yaml transitions[{index}]',
            )
            for index, state, event, expected in source_transitions(self.source)
        ]


def _der_to_raw(der: bytes) -> bytes:
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    r, s = decode_dss_signature(der)
    return r.to_bytes(32) + s.to_bytes(32)


VECTOR_FILES = (
    'schema',
    'canonical',
    'signature',
    'release',
    'manifest',
    'release-files',
    'http',
    'state',
    'transition',
)


def generate(bundle: Path, source: Source) -> None:
    """원본 사본에서 묶음의 기계 생성 파일을 모두 쓴다(README·SHA256SUMS·릴리스 예시 제외)."""
    author = Author(source)
    e05_schema, e01_schema = build_schemas(author.e05, author.e01)
    write_json(bundle / 'schemas/e05.schema.json', e05_schema)
    write_json(bundle / 'schemas/e01.schema.json', e01_schema)
    write_json(bundle / 'http.json', build_http(author.e05, author.e01))
    write_json(bundle / 'SOURCE.json', source.provenance)
    write_keys(bundle)
    write_json(bundle / 'vectors/fixtures.json', author.fixtures())
    producers = {
        'schema': author.schema_vectors,
        'canonical': author.canonical_vectors,
        'signature': author.signature_vectors,
        'release': author.release_vectors,
        'manifest': author.manifest_vectors,
        'release-files': author.release_files_vectors,
        'http': author.http_vectors,
        'state': author.state_vectors,
        'transition': author.transition_vectors,
    }
    for kind in VECTOR_FILES:
        write_json(bundle / f'vectors/{kind}.json', {'protocol': PROTOCOL, 'kind': kind, 'vectors': producers[kind]()})
