# 계약 벡터

kind마다 파일 하나(`<kind>.json`)이고, 파일은 `{"protocol": "1.0.0", "kind": ..., "vectors": [...]}`이다. 모든 값은 합성 시험값이다.

## 공통 필드

| 필드 | 뜻 |
| --- | --- |
| `id` | 묶음 안에서 유일한 이름 |
| `kind` | `schema`, `canonical`, `signature`, `release`, `manifest`, `release-files`, `http`, `state`, `transition` |
| `target` | 대상. 스키마 타입은 `schemas/<파일>#/$defs/<이름>`, 경로는 `POST D/...` |
| `input` | kind별 입력(아래) |
| `expect` | kind별 기대 결과(아래) |
| `enforced_by` | 거절해야 하는 쪽: `server`, `daemon`, `both`. 상대 쪽은 같은 벡터로 형식만 확인해도 된다 |
| `source` | 볼트 `contract-tests.yaml`에서 옮긴 사례면 그 위치 |
| `note` | 사례 설명(선택) |

바이트 인코딩: `body_b64`, `release_b64`, `manifest_b64`는 표준 base64(패딩 있음)이고, `json_b64`, `canonical_b64`, 서명과 공개키는 패딩 없는 base64url이다.

## kind별 형식

**`schema`** — `input`은 검증할 JSON 값, `expect`는 `{accept}`. Draft 2020-12, `format` 검사를 켠다. 두 `contract-tests.yaml`의 `cases` 중 콘솔 타입(`ApprovalView`, `ConsoleView`, `InstallOption`, `Health`, `Ready`)을 뺀 전부와 추가 사례(오프셋 없는 date-time, 알 수 없는 필드, 지원하지 않는 버전 등)다.

**`canonical`** — `input.json_b64`는 JSON 원문 바이트, `expect.canonical_b64`는 RFC 8785 정규화 바이트. 키 순서는 UTF-16 코드 단위, 숫자는 ECMAScript 표기다.

**`signature`** — `input`: `{algorithm, key, document, canonical_b64, signature, schema}`. `key`는 `release/test-keys/keys.json`의 key_id다. `expect`: `{canonical_match, valid}`.
- `canonical_match`: RFC 8785(`document`)가 `canonical_b64` 바이트와 같은지
- `valid`: `canonical_b64` 바이트에 대한 서명 검증 결과. Ed25519는 64바이트 서명, ECDSA는 P-256 SHA-256 X9.62 DER 서명이다(원시 r‖s는 거절).
- ECDSA 서명은 고정 서명 검증이다. 서명자는 RFC 6979 결정적 서명을 썼지만, 검증 쪽은 무작위 서명도 받아야 한다. 한쪽이 서명하고 다른 쪽이 검증하는 교차 시험은 각 저장소의 시험이 맡는다.

**`release`** — 릴리스 명세 판정. `input`: `{release_b64, signature, policy}`.
- `release_b64`: 받은 `release.json` 원본 바이트. `signature`: `release.sig`의 `Signature` 객체.
- `policy`: 받는 쪽 조건 `{mode, trusted_keys, contract_sha256, platform, allowlist?}`. `mode`가 `test`이면 시험 키와 `channel: test`만, `production`이면 `channel: production`만 받고, 어느 항목에든 `test-` key_id나 묶음 시험 키의 SPKI DER SHA-256 지문이 있으면 신뢰 목록 전체를 거절한다. `trusted_keys`는 `[{key_id, key}]`이고 `key`는 실제 키 자료로 쓸 시험 키의 key_id다(이름을 바꿔 넣은 시험 키를 표현한다). `allowlist`가 있으면 서버 판정이다.
- `expect`: `{accept}`. 거절이면 `reject`(실패하는 검사 이름 전부), 서버 응답 `status: 409`, `code: UPDATE_REQUIRED`.
- 검사 이름: `schema`(엄격 JSON·중복 키 금지·RFC 8785 바이트·`Release` 스키마), `issuer`, `signature`, `exact_version`, `contract_sha256`, `platform`, `image_repository`(채널·역할 경로), `image_digest`(digest 고정·세 역할), `role`(역할마다 다른 digest), `channel`, `allowlist`(서버 승인 목록의 정확한 조합, `enabled`). 구현은 `reject` 중 적어도 하나로 거절하면 된다. 참조 판정기는 목록 전체가 같은지 본다.
- `image_manifest_type`과 이미지 설정의 플랫폼·역할 표지 대조는 레지스트리 응답이 필요하므로 `manifest` 벡터와 각 저장소의 실기 시험이 맡는다.

운영 신뢰 목록 검사는 `target: x-release.production_trust`, `input.trusted_keys: [{key_id, spki_sha256}]`, `expect: {accept}`를 쓴다. 입력 지문은 시험 사례의 합성 값이다. 차단 지문은 고정된 묶음의 시험 공개키에서 다시 계산한다.

**`manifest`** — 레지스트리에서 받은 이미지 매니페스트 판정. `input`: `{reference, manifest_b64}`. 원본 SHA-256이 참조 digest와 같고, `mediaType`이 단일 이미지 유형(`x-release.image_verification.allowed_manifest_types`)이며 `manifests` 배열이 없어야 `accept`다.

**`release-files`** — 명세 ORAS 산출물의 파일 이름 목록. `input.files`가 정확히 `release.json`, `release.sig` 한 개씩이어야 `accept`다.

**`http`** — 요청 하나. `input.request`: `{method, path, headers, body_b64}`. `expect`: `{accept, status, code}`. `code`는 오류 본문 `Error.code`이며 성공이면 `null`이다. `UPDATE_REQUIRED` 벡터는 `expect.target`의 `required_release`와 `install_url`도 확인한다. 서버 상태는 `fixtures.json`의 `server`(승인 목록 한 행, 등록 기기 하나, 시각 `clock_start`)에서 시작한다.

**`state`** — 가상 시계 위의 요청 순서. `input`: `{clock_start, steps: [{at_s 또는 at_ms, request, expect, capture?}]}`. 각 단계를 순서대로 보내고 단계마다 `expect`를 확인한다. 벡터의 `expect`는 마지막 단계와 같다. `at_s`는 시작 시각부터 경과한 초, `at_ms`는 경과한 밀리초다.
- `expect.nonce_consumed`는 누적 난수 소비 여부다. `expect.accepted_seq`와 `expect.liveness_updated`는 수신 순번과 마지막 하트비트 수신 시각의 갱신 여부를 확인한다.
- `capture`: `{이름: JSON 포인터}`. 응답 본문의 값을 받아 둔다. 뒤 단계의 `{"$var": 이름}`이 그 값으로 바뀐다.
- `request.body_json`: 본문을 JSON으로 적은 경우. RFC 8785 바이트로 보낸다. 없으면 `body_b64`. `trailing_space: true`는 서명 전에 본문 끝에 ASCII 공백 한 바이트를 붙인다.
- `request.auth`: 서명 헤더를 실행 중에 계산하라는 지시다. 난수와 세션은 서버가 실행 중에 만드므로 서명을 고정할 수 없다.
  - `signed`: `SignedRequest`를 만들어 `key`로 서명하고 `X-Qarness-Nonce`, `X-Qarness-Signature`를 넣는다. 필드는 `protocol` `1.0.0`, `runner_release`(`fixtures.release`), `instance_id`·`origin`(`fixtures.server`), `purpose`(`http.json` 경로의 `purpose`), `nonce`, `fingerprint`(서명 키 공개키의 SHA-256), `method`, `path`, `body_sha256`(보내는 본문 바이트), `Idempotency-Key` 헤더가 있으면 `idempotency_key`다. `signed_request`의 값으로 해당 필드를 덮어쓴다(변조 사례).
  - `key_signed`: `signed`에 더해 `Authorization: Bearer <fixtures.daemon_key 또는 auth.daemon_key>`와, 같은 `SignedRequest`에 `boot_key`로 서명한 `X-Qarness-Boot-Signature`를 넣는다.
  - `session`: `Authorization: Bearer <token>`, `X-Qarness-Request-Id`, `boot_key`로 서명한 `SessionProof`의 `X-Qarness-Boot-Signature`를 넣는다. `SessionProof.manifest_sha256`은 `X-Qarness-Release` 헤더 값, `metadata_sha256`은 `http.json` `session_proof.metadata_keys` 중 보낸 헤더(소문자 이름, 앞뒤 공백 제거)로 만든 객체의 RFC 8785 SHA-256이다. `session_proof`의 값으로 필드를 덮어쓴다.

대몬 상태 벡터의 `request_validation.nonce.daemon_retry`는 `{auth, retries, response: {status, code}}`에서 새 challenge 요청 여부(`expect.accept`)를 확인한다. `request_validation.heartbeat.on_sequence_conflict`는 `{response: {status, code}}`에서 복구 순서(`expect.steps`)를 확인한다.

**`transition`** — 세션 상태 전이. `input`: `{from, event}`, `expect.to`는 다음 상태이며 `null`이면 허용하지 않는 전이다. `http.json`의 `session.transition`과 같다.

## 참조 판정기

`contracts/tooling/reference.py`(qarness-web 저장소)가 모든 벡터를 돌린다. `http`·`state`는 다음 순서로 판정하는 작은 참조 모델로 돌린다: 경로(404 `NOT_FOUND`) → `X-Qarness-Protocol`·`X-Qarness-Release`(409 `UPDATE_REQUIRED`) → 본문 엄격 JSON·스키마(422 `INVALID_PAYLOAD`) → 인증(401 `INVALID_PROOF`, `NONCE_REPLAY`, `SESSION_EXPIRED`) → 상태(409 `STALE_GENERATION`, `SEQUENCE_CONFLICT`). 참조 모델은 응답이 경로표의 상태와 출력 스키마, `Error` 스키마를 지키는지도 스스로 확인한다.
