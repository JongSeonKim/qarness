# qarness-runner 개발 지침

이 저장소는 Linux OCI 대몬 이미지, Docker 워커 실행 관리자, 릴리스 서명 도구를 관리합니다.

- `daemon/`은 서버 연결, 로그인, 설정, 저널, 작업 할당을 담당합니다.
- `runner/`는 실행 관리자와 컨테이너·프로바이더 어댑터를 담습니다.
- `workers/tc/`와 `workers/review/`는 역할별 워커 이미지를 담습니다.
- `deploy/`는 릴리스 서명 검증과 이미지 다이제스트 처리를 담습니다.
- `tools/`는 릴리스 서명, 저장소 경계 검사 등 개발 전용 도구를 담습니다.
- `tests/`는 테스트를 담습니다.

## 개발 명령

아래 명령은 `JongSeonKim/qarness` 저장소 루트에서 실행합니다.

```sh
uv sync
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run lint-imports
```

## 저장소 경계와 배포

- `qarness-web`과 기존 `qarness` 소스는 가져오기, 체크아웃, 상대 경로 참조를 금지합니다.
- 대몬 프로토콜 계약은 R2에서 추가하는 `contracts.lock`의 다이제스트로만 가져옵니다.
- 비밀값과 자격 증명은 저장소, CI, 배포 이미지에 넣지 않습니다.
- RFC 8785로 정규화한 바이트를 `release.json`에 기록하고 그 바이트에 Ed25519로 서명합니다. 서명용 개인 키는 저장소, CI, 이미지에 넣지 않습니다.
- 프로덕션 신뢰 앵커는 실행 시 지정하는 외부 설정 파일에서만 불러오고, PEM 공개 키의 SPKI SHA-256 지문을 확인합니다.
- 프로덕션 승인을 받기 전에는 테스트 채널로만 배포합니다.
- 외부 GitHub Actions는 전체 커밋 SHA로 고정합니다.

## 로컬 이미지 빌드 및 검증

전체 스모크는 GitHub Actions Ubuntu VM 또는 폐기 가능한 전용 Linux VM에서 실행합니다.
스크립트는 작업 중 `/etc/hosts`와 Engine의 레지스트리 CA 및 방화벽 규칙을 바꿨다가 복구합니다.
ARM64는 x86-64 VM에서 다이제스트로 고정한 QEMU로 실행합니다.

```sh
uv sync --locked
deploy/daemon/smoke/run.sh --disposable-linux linux/amd64
deploy/daemon/smoke/run.sh --disposable-linux linux/arm64
```

먼저 고정한 기반 이미지로 OCI 레이아웃을 준비합니다. 이후 전용 BuildKit으로 내부 브리지의
TLS 레지스트리에 게시합니다. 게시·서명·설치에는 동일한 `ghcr.io/jongseonkim/qarness/test/{role}@sha256:…`
플랫폼 매니페스트 참조를 씁니다. 임시 키·CA와 검증된 릴리스 파일은 저장소 외부 디렉터리에만 둡니다.
릴리스에는 R2의 `contracts.lock`이 생길 때까지 64자리 0 계약 다이제스트를 사용합니다.
스모크는 대몬 기동, 두 워커의 격리 selftest, 동일 일지 볼륨을 사용한 재생성을 실행합니다.
역할·플랫폼·실행 digest·hostname 반례가 `IMAGE_REF_INVALID`를 반환하고 `ready`를 출력하지 않는지 확인합니다.
기동에는 Docker 기본 hostname을 사용하며 E01의 대화형 `daemon connect` 줄 앞에서 멈춥니다.

일반 개발 머신에서는 호스트 설정 변경 없이 다음 검사를 실행할 수 있습니다. `--prepare-only`에는
로컬 Engine에 이미 있는 고정 BuildKit 이미지와 두 플랫폼 실행 환경이 필요합니다. macOS에서는
Homebrew OpenSSL 3 경로를 `OPENSSL`로 지정합니다.

```sh
deploy/daemon/smoke/run.sh --trust-only
deploy/daemon/smoke/run.sh --prepare-only
uv run python deploy/daemon/vault_blocks.py "$E01_SPEC"
```

`E01_SPEC`에는 E01 설계 문서 파일 경로를 지정합니다. 기획 저장소 `JongSeonKim/qarness-bmad`의 `406ba3f`에 있는 세 코드 블록은
`daemon/tests/e01/`의 `host_verify.sh`, `path_pull.sh`, `socket_run.sh`에 보관합니다.
