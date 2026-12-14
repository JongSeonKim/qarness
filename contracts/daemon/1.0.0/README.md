# 대몬 계약 묶음 1.0.0

qarness 컨트롤러(qarness-web)와 대몬(qarness-runner)이 함께 쓰는 기기 프로토콜 `1.0.0`의 계약이다. 두 저장소는 서로의 소스를 참조하지 않고, 게시된 이 묶음의 digest만 고정해 같은 계약을 검증한다.

## 범위

기기 쪽만 담는다(E05 계약 `x-bundle`).

- `D/*` 경로(`/api/v1/daemon/...`)의 메서드·경로·인증·입출력 타입·상태·오류 코드, 대몬 공통 헤더, 시한
- `SignedRequest`, `SessionProof`, `Release`, `Signature`, `AssignmentModel`, `Observation`, 공통 `Error`와 이들이 참조하는 모든 타입
- 콘솔·초기 설정·작성 키·작성 도구 타입은 넣지 않는다. 이들은 웹 OpenAPI에서 다룬다.

## 파일

| 경로 | 내용 |
| --- | --- |
| `schemas/e05.schema.json` | `$id` `urn:qarness:contract:daemon:1.0.0:e05`. `Release`, `Signature`와 참조 타입, `x-bundle`, `x-release`(서명·GHCR 이름·이미지 검증 규칙) |
| `schemas/e01.schema.json` | `$id` `urn:qarness:contract:daemon:1.0.0:e01`. `D/*` 입출력과 서명 대상, `Error` 등 기기 메시지 타입 |
| `http.json` | `D/*` 경로표, 헤더 스키마, 인증 구성, 세션 증명 메타데이터 규칙, 오류 코드, `UPDATE_REQUIRED` 규칙, 시한, 세션 전이, 요청 검증 규칙 |
| `vectors/` | 정상·거절 벡터와 공용 고정값. 형식은 `vectors/README.md` |
| `release/test-keys/` | **시험 전용** 공개 키(Ed25519 릴리스 서명 키, P-256 기기·기동 키). `release/test-keys/README.md` |
| `release/examples/` | 이 묶음 digest를 담은 test 채널 `release.json`(RFC 8785 바이트, 끝 개행 없음), 정상 `release.sig`, 변조 `release.tampered.sig` |
| `SOURCE.json` | 이 묶음을 만든 볼트 설계 계약의 커밋과 원본 파일 SHA-256 |
| `SHA256SUMS` | 파일 목록과 SHA-256 |

스키마는 JSON Schema Draft 2020-12이다. 검증할 때는 `format` 검사를 켠다(`date-time`은 시간대 오프셋 필수, `uri`, `uuid`). 묶음 안의 스키마 참조는 위 `$id`로 해석한다.

## digest

- `SHA256SUMS`의 각 줄은 `<소문자 hex 64자><공백 2칸><묶음 루트 기준 POSIX 경로>\n`이다. 경로 바이트 순으로 정렬하고, 줄바꿈은 LF이며 마지막 줄도 LF로 끝난다.
- 목록에서 빼는 파일은 `SHA256SUMS` 자신과 `release/examples/`의 세 파일(서명된 명세 실물과 분리 서명)뿐이다. 그 밖의 파일이 목록에 없거나 해시가 다르면 묶음을 거절한다.
- **`contract_sha256`** = `SHA256SUMS` 파일 원본 바이트의 SHA-256, 소문자 hex.
- **`manifest_sha256`** = RFC 8785로 정규화한 `Release`(`release.json` 원본 바이트)의 SHA-256, 소문자 hex. `X-Qarness-Release` 헤더 값이다.
- 프로토콜은 정확히 일치해야 한다(`protocol_match: exact`). 기기 메시지를 더하는 변경은 새 `1.1.0` 묶음과 새 승인 조합으로 간다. 게시한 후보는 덮어쓰지 않는다.

## 게시와 고정

- 후보는 ORAS 산출물 `ghcr.io/jongseonkim/qarness-web/contract-daemon:1.0.0-rc.N`(결정적 `contract-daemon-1.0.0.tar.gz` 하나)으로 게시한다. `N`은 후보 번호이고, 메시지의 프로토콜 값은 `1.0.0`이다.
- Runner는 lock 파일에 `ghcr.io/jongseonkim/qarness-web/contract-daemon@sha256:<산출물 digest>`를 고정하고, 받은 뒤 `SHA256SUMS`로 파일마다 검증하고 `contract_sha256`을 대조한다.
- tar는 경로 바이트 순, mtime 0, uid/gid 0, 사용자·그룹 이름 없음, 권한 0644(파일)·0755(디렉터리)이며, gzip 헤더에 파일 이름과 시각을 넣지 않는다(`gzip -n`과 같음). 같은 파일에서 다시 만들면 같은 바이트가 나온다.

## 원본

볼트 설계 계약 커밋 `d68f22d`(E05·E01 `contract.yaml`, `contract-tests.yaml`, 아키텍처 문서)에서 만들었다. 파일별 SHA-256은 `SOURCE.json`에 있다.

qarness-web 저장소의 `contracts/source/`에 기계 판독 원본 사본을 두고, `python -m contracts.tooling generate`로 이 묶음을 다시 만든다. CI(`python -m contracts.tooling check`)는 다시 만든 결과가 이 묶음과 바이트 단위로 같은지, 두 `contract-tests.yaml`의 모든 사례가 원본 계약에서 통과하는지, 모든 벡터가 참조 판정기에서 기대대로 나오는지를 확인한다.

## 시험 키 경고

`release/test-keys/`의 키는 누구나 다시 만들 수 있는 **공개 시험 키**다. key_id는 모두 `test-`로 시작한다. 운영 설정은 digest로 고정한 묶음의 공개키에서 SPKI DER SHA-256 지문을 다시 계산한다. 항목 하나라도 `test-`로 시작하거나 시험 지문과 일치하면 운영 신뢰 목록 전체를 거절한다.
