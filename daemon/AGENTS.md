# qarness-runner 개발 지침

이 저장소는 Linux OCI 대몬 이미지, Docker 워커 실행 관리자, 릴리스 서명 도구를 관리합니다.

- `daemon/`은 서버 연결, 로그인, 설정, 저널, 작업 할당을 담당합니다.
- `runner/`는 실행 관리자와 컨테이너·프로바이더 어댑터를 담습니다.
- `workers/tc/`와 `workers/review/`는 역할별 워커 이미지를 담습니다.
- `deploy/`는 릴리스 서명 검증과 이미지 다이제스트 처리를 담습니다.
- `tools/`는 릴리스 서명, 저장소 경계 검사 등 개발 전용 도구를 담습니다.
- `tests/`는 테스트를 담습니다.

## 개발 명령

```sh
uv sync
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run python tools/boundary.py .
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

Docker에서 `linux/arm64`와 `linux/amd64`를 실행할 수 있도록 네이티브 환경 또는 에뮬레이션을 준비합니다. 포트 80의 로컬 HTTP 레지스트리로 테스트합니다.

```sh
uv sync --locked
docker run -d --name qarness-registry -p 127.0.0.1:80:5000 \
  registry:2@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373
docker buildx create --name qarness-local --driver docker-container \
  --driver-opt network=host --buildkitd-config deploy/images/buildkitd.toml
tag=$(BUILDX_BUILDER=qarness-local uv run python tools/images.py build \
  --registry localhost --channel test --revision "$(git rev-parse HEAD)" --push)
uv run python tools/images.py digests --registry localhost --channel test --tag "$tag" > digests.json
uv run python tools/images.py check --digests digests.json
docker buildx rm qarness-local
docker rm -fv qarness-registry
```

다이제스트 JSON의 `pushed`는 로컬 검증에 쓰고, `release`는 같은 다이제스트를 GHCR 계약 경로로 기록합니다.
릴리스와 실행에서는 이미지를 항상 플랫폼 매니페스트 다이제스트(`registry/path@sha256:…`)로 참조합니다.
