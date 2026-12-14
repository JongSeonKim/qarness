# 시험 전용 키 — 운영에 쓰지 않는다

이 디렉터리의 개인키는 **공개된 시험 키**다. 고정 문구에서 유도했으므로 누구나 같은 키를 다시 만들 수 있다. 비밀이 아니며 아무것도 보호하지 않는다.

| key_id | 알고리즘 | 쓰임 |
| --- | --- | --- |
| `test-ed25519-1` | Ed25519 | test 채널 `release.json`(RFC 8785 바이트) 서명 |
| `test-p256-device-1` | ECDSA P-256 SHA-256 | 기기 서명 `X-Qarness-Signature` 벡터 |
| `test-p256-boot-1` | ECDSA P-256 SHA-256 | 기동 서명 `X-Qarness-Boot-Signature` 벡터 |

- 개인키는 PKCS#8 PEM, 공개키는 SPKI PEM이다. `keys.json`에 원시 공개키(Ed25519 32바이트, P-256 X9.63 비압축 65바이트, 패딩 없는 base64url), SPKI DER SHA-256, P-256 기기 지문(공개키 바이트의 SHA-256)을 적었다.
- key_id는 모두 `test-`로 시작한다. 운영 신뢰 목록에 넣지 않는다. 운영 설정은 `test-` key_id 또는 이 공개키의 SPKI DER SHA-256 지문을 포함한 신뢰 목록 전체를 거절한다(`vectors/release.json`의 `release-production-trust-*` 벡터).
- 운영 서명키와 운영 신뢰 공개키는 저장소와 묶음 밖에서만 다룬다. 이 키에서 만들거나 이 키와 섞지 않는다.
- 저장소의 비밀 검사(gitleaks)는 이 경로(`contracts/daemon/*/release/test-keys/`)만 예외로 둔다.
