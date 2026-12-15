---
name: qarness-web-daemon
description: daemon/의 qarness_daemon·qarness_exec, protocol/, deploy/daemon/, workers/를 다룰 때 사용한다.
---

# qarness-web 대몬

[AGENTS.md](../../../AGENTS.md#요구사항)에서 기획 저장소와 스파인 「계약 색인」을 찾는다.
프로토콜·릴리스·설치는 E05와 E01의 `contract.yaml`과 `contract-tests.yaml`을 따른다.
작업 메시지는 해당 버전의 계약을 따른다.

## 패키지 경계

- `qarness_daemon`과 `qarness_exec`는 `backend`, FastAPI, SQLAlchemy, 작성 MCP 내부 구현을 import하지 않는다. `backend`도 대몬·실행 관리자·작성 MCP 내부 구현을 import하지 않는다. 직접·간접 import에 모두 적용한다.
- 컨트롤러와 대몬은 공용 프로토콜 패키지 `qarness_protocol`만 공유한다. 공용 패키지는 스키마·정규화·명세 검증을 맡으며 다른 제품 패키지나 DB·웹 프레임워크에 의존하지 않는다. 런타임 의존성은 해당 패키지의 `pyproject.toml`에 선언하고 루트 `uv.lock`으로 고정한다.
- 워크스페이스 패키지는 설치 이름으로 import한다. 제품 코드의 동적 import, 저장소 밖 소스 경로, 외부 소스 checkout, 서브모듈은 금지한다. 작성 MCP는 작성 API를 HTTP로 사용한다.
- [Import Linter 설정](../../../pyproject.toml)과 [저장소 경계 검사](../../../deploy/daemon/boundary.py)를 적용한다.

## 공용 계약

`protocol/contracts/source/`의 E01·E05 원본 사본에는 기획 저장소 커밋을 기록한다.
[계약 도구](../../../protocol/contracts/tooling/bundle.py)의 `build`로
`protocol/contracts/daemon/<version>/` 형식의 후보 묶음을 생성한다.
검토한 후보에 `adopt`를 실행하면 도구가 묶음을 검증하고 프로토콜 버전·
`contract_sha256`·스키마를 런타임 고정 파일
[`release-contract.json`](../../../protocol/qarness_protocol/release-contract.json)에 기록한다.
`verify`는 원본 사본과 후보 묶음, 런타임 고정 파일이 일치하는지 검사한다.
생성물을 직접 편집하거나 게시된 버전을 덮어쓰지 않는다.

원본을 갱신할 때 저장소 루트에서 새 후보 디렉터리 경로를 `candidate`에 지정하고 실행한다.

```sh
uv run --locked python -m protocol.contracts.tooling.bundle build "$candidate"
uv run --locked python -m protocol.contracts.tooling.bundle adopt "$candidate"
uv run --locked python -m protocol.contracts.tooling.bundle verify "$candidate"
```

컨트롤러와 대몬은 한 CI 실행에서 같은 후보 묶음의 `contract_sha256`과 공통 시험 벡터를 검증한다.

## 릴리스 검증

`qarness-runner release verify`에 `--manifest`, `--channel`과 독립 승인 기록에서 확인한
`--expect-manifest-sha256`을 전달한다. 명세 바이트의 SHA-256을 승인값과 대조하고
RFC 8785 정규형과 채널을 확인한 뒤, 고정 파일의 `Release` 스키마와
`contract_sha256`에 맞는지 검사한다. `qarness-runner daemon start`에도 같은 승인 해시와 채널을 전달한다.
OCI 증거는 `qarness_protocol.images.verify_image_evidence()`로 검사하고 승인한 채널을
키워드 인자 `channel=`로 전달한다.

## 로컬 검사

저장소 루트에서 실행한다. OpenSSL 3을 `PATH`에 둔다.

```sh
uv sync --locked
uv run --locked lint-imports
uv run --locked python deploy/daemon/boundary.py
uv run --locked ruff check --no-fix daemon protocol deploy/daemon
uv run --locked ruff format --check daemon protocol deploy/daemon
uv run --locked ty check daemon protocol deploy/daemon
QARNESS_REQUIRE_OPENSSL3=1 uv run --locked pytest daemon/tests protocol/tests deploy/daemon/tests
```

## 이미지와 스모크

- 대몬·TC·검토 이미지는 각각 깨끗한 빌드 환경에 필요한 런타임 패키지만 설치한다. 대몬 이미지에 컨트롤러·DB·웹 패키지를 포함하지 않는다. 자격 증명과 개인 설정은 빌드 컨텍스트·CI·이미지에 넣지 않는다.
- 기반 이미지와 외부 액션은 각각 digest와 전체 커밋 SHA로 고정한다. 플랫폼은 이미지 메타데이터의 `Os`와 `Architecture`로, 역할·버전·리비전은 이미지 라벨로 확인한다. 비루트 UID `10001`도 검사한다. 게시와 설치는 동일한 역할별 플랫폼 매니페스트 digest를 사용한다. `ghcr.io/jongseonkim/qarness/`는 대몬 제품의 이미지 경로다.
- 전체 스모크의 `--disposable-linux`는 GitHub-hosted Ubuntu 24.04 일회용 VM에서만 실행한다. 이 모드는 `/etc/hosts`, Docker Engine의 레지스트리 CA와 방화벽 규칙을 바꿨다가 복구한다. x86-64 VM의 ARM64 검증은 digest로 고정한 QEMU를 사용한다.
- 전체 스모크는 전용 BuildKit과 격리된 TLS 시험 레지스트리를 사용한다. 대몬 기동, 두 워커의 격리 selftest, 같은 일지 볼륨을 쓰는 대몬 재생성을 확인한다. Docker 기본 hostname을 사용하고 `--hostname`과 `--uts`를 지정하지 않는다. 스모크 임시 파일은 저장소 밖에 둔다.
- macOS에서는 `--trust-only`와 `--prepare-only`만 실행한다. 스크립트의 `OPENSSL`에는 OpenSSL 3 실행 파일을 지정할 수 있다. `--prepare-only`는 로컬 Engine에 고정된 BuildKit 이미지와 두 플랫폼 실행 환경을 준비한 뒤 실행한다.

## CI

[`ci.yml`](../../../.github/workflows/ci.yml)이 변경 경로를 판정하고
[`daemon-ci.yml`](../../../.github/workflows/daemon-ci.yml)을 호출한다.
대몬 CI는 정적 검사·pytest, 세 역할 이미지의 빌드 검증, rootless 소켓 시험을 실행한다.
공용 경로가 바뀌면 컨트롤러 검사도 실행한다.
`daemon/`, `workers/`, `deploy/daemon/` 변경이 있을 때 두 플랫폼의 R5 스모크를 실행한다.
경로 판정은 삭제와 이동 전후 경로를 포함한다.

브랜치 수동 실행 대상과 PR 증빙은 [AGENTS.md 절차 규칙](../../../AGENTS.md#절차-규칙)을 따른다.
수동 브랜치 실행은 `origin/main`과 대상 SHA의 공통 조상부터 변경 범위를 비교한다.
토큰 권한은 `contents: read`로 제한하고 저장소 비밀·게시 권한·배포 작업을 사용하지 않는다.
