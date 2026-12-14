# qarness-web

이 저장소에서 일하는 모든 에이전트가 먼저 읽는 안내다. 저장소에는 qarness 컨트롤러 서버(`backend/`), 웹 화면(`frontend/`), 대몬과 함께 쓰는 계약 묶음(`contracts/daemon/`), 작성 MCP 자리(`tools/`)가 있다. 대몬·Runner·워커 이미지는 별도 저장소 `qarness-runner`가 맡는다. 제품 요구 · 화면 명세 · 진행 기록은 저장소 밖의 소유자 Obsidian 볼트에 둔다.

## 지금 저장소에 있는 것

| 경로 | 내용 |
| --- | --- |
| `backend/` | 서버 패키지. `main.py`(앱 진입점), `core/`(설정 `conf.py`, 앱 조립, `/health`, `/ready`), `database/`(엔진, Alembic 실행), `middleware/setup_gate.py`(초기 설정 전 진입 제한), `app/system`(설치·감사), `app/user`(계정·세션·역할·권한 모델과 시드), `alembic/versions/`(0001부터 새 이력), `scripts/`(`init_stack`, `setup_secret`). 나머지 기능 자리(`release`, `guide`, `catalog`, `console`)는 비어 있다 |
| `deploy/local/` | 로컬 빈 스택 Compose(`qarness-web-local`)와 설정 준비 스크립트. 절차는 `deploy/local/README.md` |
| `deploy/ci/` | 통합 시험용 Compose(`qarness-web-ci`): PostgreSQL, SeaweedFS, 미끼 버킷 |
| `Dockerfile` | 컨트롤러 이미지(API와 초기화 명령). 빌드만 하고 게시하지 않는다 |
| `frontend/` | Vite + React 19 + TypeScript 빈 앱. ESLint, Prettier, Vitest |
| `contracts/daemon/1.0.0/` | 대몬 계약 묶음(스키마, `http.json`, 벡터, 시험 키, 릴리스 예시, `SHA256SUMS`). 직접 고치지 않고 아래 도구로 다시 만든다 |
| `contracts/source/` | 묶음을 만드는 볼트 설계 계약 사본(E05·E01 `contract.yaml`, `contract-tests.yaml`)과 원본 커밋·해시(`provenance.json`) |
| `contracts/tooling/` | 묶음 생성·검사·결정적 tar 도구와 벡터 참조 판정기(`python -m contracts.tooling`) |
| `tests/` | pytest 시험. 마커별 묶음(아래 "시험") |
| `scripts/ci/` | CI 보조 검사: `no_cross_repo.py`(다른 저장소 의존 검사), `workflow_guard.py`(워크플로 절차 규칙 검사) |
| `tools/` | 작성 MCP 자리(README만) |
| `.github/workflows/ci.yml` | PR과 `main` push 검사 |
| `.github/workflows/contract-publish.yml` | 계약 묶음 후보 게시(`workflow_dispatch` 전용, 소유자 승인 후 `main`에서만) |

## 다른 저장소와의 경계

- `qarness-runner`와 옛 `qarness` 저장소의 소스를 import하지 않는다. 경로로 참조하지 않고, git submodule로 넣지 않고, git 소스 의존성(`uv.lock`, `pnpm-lock.yaml`)으로 받지 않는다. 워크플로에서 다른 저장소를 checkout하거나 clone하지 않는다. CI의 `no-cross-repo`와 import-linter 계약이 이를 검사한다.
- runner와 주고받는 것은 게시된 계약 묶음(GHCR에 올린 불변 digest)과 아래 공용 라이브러리 버전뿐이다.
- 옛 `qarness` 저장소(`main@10eed96d`)는 읽기 전용 참고 자료다. 필요한 부분은 읽고 새로 써서 옮긴다. 옛 저장소의 파일을 고치지 않는다.

## 옛 스택 보호

옛 qarness 스택은 소유자가 계속 쓰고 있다. 다음은 읽지도 고치지도 멈추지도 않는다.

- 포트 58010(컨트롤러)과 58021을 비롯한 옛 스택의 포트(DB 58011, S3 58012, SUT 58020~58022, 개발 DB 55432, S3 55000)에서 도는 서비스
- Compose 프로젝트 `qarness-controller`와 그 볼륨(`controller_postgres_data`, `controller_seaweedfs_data`), DB, 버킷
- 옛 스택의 키, 쿠키, 로그인 자료, 비밀 파일. 새 스택은 이 값을 재사용하지 않는다.

이 저장소의 로컬 스택은 Compose 프로젝트 `qarness-web-local`(시험용 `qarness-web-ci`), 포트 59010~59012(시험용 DB 59432, S3 59333)를 쓴다. `docker compose`를 실행할 때는 항상 `-p`로 이 프로젝트 이름을 준다. 자격 증명과 토큰 파일(예: `~/.claude.json`)을 출력하거나 로그에 남기지 않는다.

## 모듈 경계

`pyproject.toml`의 import-linter 계약이 강제한다(`uv run lint-imports`).

- 기능 층: `console → catalog → guide`. 아래 층은 위 층을 import하지 않는다.
- `user`, `system`, `release`는 다른 기능을 import하지 않는다.
- `common`은 `app`을 import하지 않는다.
- CRUD와 모델은 소유 기능 안에서만 쓴다.
- 라우트(`api`)는 pydantic을 직접 쓰지 않는다. 입력 검증은 스키마에 둔다.
- `domain`은 schema, crud, service, model에 의존하지 않는다.
- `backend`는 `contracts`(계약 도구 포함), `qarness_runner`, 옛 저장소의 패키지(`qarness_mcp`)를 import하지 않는다. 서버는 계약 묶음을 파일로 읽는다.

## 공용 라이브러리 버전

대몬 계약을 검증하는 라이브러리는 `qarness-runner`가 같은 버전을 쓴다. `pyproject.toml`에 정확한 버전으로 고정하며, 바꿀 때는 runner 쪽 변경과 함께 바꾸고 PR에 두 저장소의 버전을 적는다.

| 라이브러리 | 버전 | 쓰임 |
| --- | --- | --- |
| `rfc8785` | 0.1.4 | JSON 정규화(RFC 8785) |
| `cryptography` | 51.0.1 | Ed25519 서명 검증 |
| `jsonschema` | 4.26.0 | 계약 스키마 검증(Draft 2020-12) |
| `rfc3339-validator` | 0.1.4 | `format: date-time` 검사(오프셋 필수) |
| `rfc3986-validator` | 0.1.1 | `format: uri` 검사 |

`format: uuid`와 `format: email`은 `jsonschema` 자체 검사를 쓴다. `email` 검사는 `@`가 있는지만 본다. format 검사를 쓰려면 검증기에 `format_checker`를 넘긴다. `tests/unit/test_shared_libs.py`가 이 조합을 확인한다.

## 시험

pytest 시험은 다음 마커 중 하나 이상을 단다. 마커가 없으면 수집 단계에서 실패한다.

| 마커 | 대상 |
| --- | --- |
| `unit` | 외부 서비스 없이 도는 빠른 시험 |
| `integration` | CI Compose 스택(PostgreSQL, SeaweedFS)을 쓰는 시험 |
| `api` | HTTP 클라이언트로 FastAPI를 부르는 시험 |
| `contract` | 대몬 계약 묶음의 벡터와 계약 시험기 |
| `isolation` | 옛 58010 스택 값과 겹치지 않는지 보는 격리 시험 |

시험은 필수 동작만 다룬다. 선언을 되풀이하거나 구현을 그대로 옮기거나 다른 시험과 겹치는 시험은 쓰지 않는다. 시험 함수에는 무엇을 확인하는지 docstring을 단다.

## 검사 실행

처음 한 번:

```sh
uv sync
pnpm --dir frontend install --frozen-lockfile
uv run prek install        # 커밋마다 .pre-commit-config.yaml의 훅을 실행
```

CI와 같은 검사:

```sh
uv lock --check
uv run ruff check --no-fix && uv run ruff format --check
uv run basedpyright -p pyproject.toml
uv run lint-imports
uv run pytest -m unit
uv run python scripts/ci/no_cross_repo.py --self-test && uv run python scripts/ci/no_cross_repo.py
uv run python scripts/ci/workflow_guard.py --self-test && uv run python scripts/ci/workflow_guard.py
uv run python -m contracts.tooling check && uv run pytest -m contract   # 계약 묶음
pnpm --dir frontend lint && pnpm --dir frontend format:check && pnpm --dir frontend typecheck && pnpm --dir frontend test
gitleaks git . --config .gitleaks.toml --redact   # gitleaks 8.30.1
uv run prek run --all-files                       # 위 검사 대부분을 한 번에
```

통합 시험(`integration`, `api`, `isolation`)은 CI 스택을 띄운 뒤 실행하고, 끝나면 내린다. 다른 프로젝트 이름이나 포트를 쓰지 않는다.

```sh
docker compose -p qarness-web-ci -f deploy/ci/compose.yaml up -d --wait postgres seaweedfs
docker compose -p qarness-web-ci -f deploy/ci/compose.yaml run --rm buckets
uv run pytest -m "integration or api or isolation"
docker compose -p qarness-web-ci -f deploy/ci/compose.yaml down -v
```

웹 도구는 Node 24와 `frontend/package.json`의 `packageManager`에 적힌 pnpm을 쓴다.

## 계약 묶음

- 묶음 파일은 손으로 고치지 않는다. 설계 계약이 바뀌면 `uv run python -m contracts.tooling import-vault --vault <볼트> --commit <커밋>`으로 `contracts/source/`를 갱신하고, `uv run python -m contracts.tooling generate`로 묶음을 다시 만든다. README는 사람이 고치고 다시 `generate`한다.
- CI `contract` 작업이 SHA256SUMS, 원본에서 다시 만든 결과와의 바이트 일치, 두 `contract-tests.yaml`의 모든 사례, 모든 벡터, 결정적 tar를 검사한다.
- 게시한 후보(`1.0.0-rc.N`)는 덮어쓰지 않는다. 계약을 바꾸면 새 후보 번호로 게시한다.

## 비밀과 시험 키

- gitleaks가 저장소 전체 이력을 검사한다. 예외는 공개 시험 키 경로 `contracts/daemon/*/release/test-keys/` 하나뿐이며 넓히지 않는다.
- 시험 키의 `key_id`는 `test-`로 시작한다. 시험 키를 운영 신뢰 목록에 넣지 않는다.
- 실제 비밀(JWT 키, DB 암호, 설정 비밀 등)은 저장소 밖 `~/.config/qarness-web/`에 두고 커밋하지 않는다.

## 절차 규칙

GitHub Free의 private 저장소라서 브랜치 보호와 보호 환경을 쓸 수 없다. 소유자 결정에 따라 다음을 절차로 지키며, 에이전트도 따른다.

- `main`에 직접 push하지 않는다. 모든 변경은 작업 브랜치와 PR로 들어간다.
- 병합은 PR에서 `ci.yml`의 모든 작업이 녹색이고 소유자가 명시적으로 승인한 뒤에만 한다. 에이전트는 스스로 병합하지 않는다.
- 게시(계약 묶음 등)는 `main`에서 수동 실행(`workflow_dispatch`)하는 워크플로로만 하며, 실행할 때마다 소유자가 먼저 승인한다. 승인 기록(누가, 언제, 어떤 버전과 커밋)과 실행 링크를 PR이나 승격 기록에 남긴다.
- 태그, GitHub Release, 패키지를 만들거나 저장소 설정을 바꾸는 일은 소유자 승인 없이 하지 않는다.
- CI의 `workflow-guard`가 이 규칙의 일부를 검사한다. 게시 워크플로는 `workflow_dispatch`로만 실행되고 `main` ref 확인과 조상 커밋 확인을 거쳐야 하며, 그 밖의 워크플로는 쓰기 권한을 갖지 않는다. 모든 서드파티 액션은 커밋 SHA로 고정한다.
