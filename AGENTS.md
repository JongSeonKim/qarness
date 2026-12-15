# qarness

## 제품 설명

개발 저장소 `qarness`(`~/VscodeProjects/qarness`, GitHub `JongSeonKim/qarness`)는 `qarness-web` 컨트롤러 서버·웹 콘솔, 작성 Agent용 `author` MCP, 대몬과 역할별 워커를 담는다. 컨트롤러와 콘솔은 QA 회차와 TC 실행·검토·확정을 관리하고, 작성 MCP는 카탈로그를 읽고 변경을 제안한다. 대몬과 워커는 사용자의 PC에서 실행·검토를 수행한다. 새 스택은 빈 데이터로 시작한다.

## 요구사항

기획 저장소 `qarness-bmad`(`~/VscodeProjects/qarness-bmad`, GitHub `JongSeonKim/qarness-bmad`)의 `Project/initiative-qarness-web-daemon/`을 읽기 전용으로 사용한다. 현재 기획 기준은 `406ba3f`이며, 출처는 해당 자료를 가져온 기획 저장소 커밋으로 기록한다. 티켓이나 설계와 다르게 구현해야 하면 BMAD 오케스트레이터를 거쳐 PO에게 알린다.

- 제품 범위는 `prd-qarness-web-daemon.md`, 공통 설계와 에픽별 계약·시험 벡터는 스파인 `arch-spine-qarness-web-daemon.md`의 「계약 색인」에서 찾는다. 구현과 인수는 담당 에픽·스토리 계약을 따른다.
- 새 화면의 시각 기준은 `ux-system-qarness-web-daemon/DESIGN.md`, 상태·행동·문구는 같은 폴더의 `EXPERIENCE.md`를 따른다. Penpot 시안은 새 화면의 근거로 사용하지 않는다.

## 기술 스택

| 구성 | 도구 |
| --- | --- |
| 서버·데이터 | Python, FastAPI, PostgreSQL, SQLAlchemy, Alembic |
| 웹 | Node.js, React, TanStack Router·Query, Tailwind CSS, Radix |
| 증거 저장·배포 | SeaweedFS의 S3 API, Docker, Compose |
| Python 도구 | uv, hatchling, Ruff, ty, Import Linter, prek, pytest |
| 웹 도구 | pnpm, Vite, ESLint, Prettier, openapi-typescript, Vitest, Testing Library, MSW |

시작 버전은 스파인 「기술 스택」을 따른다. 계약 검증 라이브러리는 `rfc8785==0.1.4`, `cryptography==51.0.1`, `jsonschema==4.26.0`, `rfc3339-validator==0.1.4`, `rfc3986-validator==0.1.1`로 동일하게 고정하고 `jsonschema[format]` extra는 사용하지 않는다.

## 프로젝트 구조

코드를 추가할 때 아래 구조를 따른다.

| 경로 | 책임 |
| --- | --- |
| `backend/main.py`, `backend/core/` | FastAPI 진입점, 설정과 앱 조립 |
| `backend/common/`, `backend/database/` | 공통 타입·오류·권한 평가, DB 연결·세션 |
| `backend/alembic/`, `backend/scripts/` | 마이그레이션, 초기화와 운영 명령 |
| `backend/app/<feature>/` | 기능별 API·스키마·도메인·서비스·CRUD·모델 |
| `frontend/` | React 콘솔 |
| `protocol/contracts/daemon/<version>/`, `protocol/contracts/source/`, `protocol/contracts/tooling/` | 대몬 계약 묶음, 출처를 기록한 계약 원본 사본, 생성·검증 도구 |
| `protocol/` | 컨트롤러와 대몬의 공용 프로토콜 검증 패키지와 시험 |
| `daemon/` | 대몬, Runner 실행 관리자와 시험 |
| `workers/` | TC·검토의 역할별 워커 이미지와 공용 작업 파일 |
| `deploy/controller/`, `deploy/compose.*.yml` | 컨트롤러 이미지와 로컬·테스트 스택 |
| `deploy/daemon/` | 대몬 이미지, 세 역할 이미지의 빌드·배포·스모크 도구 |
| `tools/author_mcp/` | 독립 설치 가능한 stdio MCP wheel |
| `tests/` | 서버 및 계약 테스트 |
| `.agents/skills/`, `.claude/skills` | 개발 스킬과 이를 가리키는 심볼릭 링크 |

| 모듈 | 코드 배치 기준 |
| --- | --- |
| `system`, `release` | 각각 설치·감사와 릴리스 명세·검사·승인 목록 |
| `user` | 사람 세션·권한·프로젝트 할당, 작성 키, 대몬 연결과 기기 상태·설정 |
| `guide`, `catalog` | 각각 역할 지침·증거 기준과 TC·Tool 리비전·SUT 기본값 |
| `execution` | 회차·회차 TC·Run, 고정 컨텍스트·증거, 작업 배정과 중단 |
| `review` | 검토·열람 기록, 사람 판단, 확인 대상과 확정 차단 |
| `proposal` | 변경 제안과 사람 결정, 회차 확정과 첨부 고정 |
| `console` | 웹 API의 서비스 조합과 SSE |
| `qarness_daemon` | 서버 연결, 로컬 로그인·설정, 작업 배정·슬롯·일지 관리 |
| `qarness_exec` | 작업별 컨테이너·프로바이더·도구 입출력·종료 관리 |

에픽별 작업 범위는 스파인 「기능과 에픽 매핑」, 계층과 import 규칙은 [API 아키텍처](.agents/skills/qarness-web-api/references/architecture.md)를 따른다.

## 구성 요소와 다른 저장소의 경계

컨트롤러와 대몬은 이 저장소에서 독립적으로 빌드·게시한다. 산출물과 실행 시 호환 판정은 스파인 AD-1과 E01/E05를 따른다.

`qarness-legacy`를 import하거나 상대 경로·서브모듈·Git 소스 의존성으로 연결하지 않는다. 옛 코드 저장소 `qarness-legacy`(`~/VscodeProjects/qarness-legacy`, `main@10eed96d`)는 읽기 전용이다. 새 요구에 맞고 구 데이터나 설치 상태 없이 독립적으로 시험할 수 있는 단위만 선별 이식한다.

## 로컬 스택

| 환경 | Compose 프로젝트 | 호스트 포트 |
| --- | --- | --- |
| 새 로컬 스택 | `qarness-web-local` | API 59010, DB 59011, S3 59012 |
| 새 테스트 스택 | `qarness-web-ci` | DB 59432, S3 59333 |

## 브랜치와 커밋

- 장기 브랜치는 `main` 하나다. 작업마다 최신 `main`에서 작업 브랜치를 만들고 PR로 `main`에 병합한다. 병합은 병합 커밋으로 하고, 병합한 브랜치와 워크트리는 지운다.
- 작업 브랜치 이름은 `<종류>/<내용>`이다. 종류는 `feat`, `fix`, `refactor`, `test`, `docs`, `chore` 중 하나이고, 내용은 영문 소문자 kebab-case로 짧게 쓴다. 예: `feat/setup-first-admin`.
- 작업 브랜치는 `.worktrees/` 아래 워크트리에서 다룬다. 워크트리는 `wt switch --create <브랜치>`나 paseo로 만들고, 새 워크트리는 `paseo.json`의 준비 명령(`backend/.env` 복사, Python·웹 의존성 설치, CodeGraph 색인)을 거친 뒤 쓴다.
- PR 하나는 한 가지 목적만 담는다. 앞 PR에 의존하는 PR은 앞 PR의 브랜치를 기준으로 열고, 앞 PR이 병합되면 기준을 `main`으로 바꾼다.
- 커밋 메시지와 PR 제목은 Conventional Commits 형식으로 쓴다. 종류와 범위는 영문, 설명은 한국어다. 예: `feat(user): 첫 관리자 설정을 한 번에 처리한다`.

## 절차 규칙

- `main`에 직접 push하지 않는다. 소유자가 명시적으로 승인한 뒤에만 병합한다. 에이전트는 스스로 병합하지 않는다.
- CI는 원칙적으로 `main`에 병합된 뒤와 `main`의 수동 `workflow_dispatch`에서만 실행한다. 단, `daemon/`, `workers/`, `deploy/daemon/`을 바꾸는 PR은 병합 전에 작업 브랜치에서 `gh workflow run ci.yml --ref <브랜치>`로 반복 실행할 수 있다. 실행했다면 PR head와 같은 SHA에서 R5가 선택되어 통과한 실행 링크를 PR 본문에 기록한다. 앞 PR에 의존하는 경우에는 기준을 `main`으로 바꾼 뒤 다시 실행한 링크를 기록한다.
- 병합을 요청하기 전에 PR 본문에 로컬 `uv run prek run --all-files` 결과와 `qarness-web-ci`에서 실행한 `QARNESS_WEB_TEST_POSTGRES=1 uv run pytest` 결과를 기록한다.
- `main`의 CI가 실패하면 다른 작업보다 먼저 복구한다.
- 게시할 때마다 소유자가 대상 SHA·검사 결과·산출물 digest를 확인해 승인한다. 게시 실행은 소유자가 `main`에서 수동 `workflow_dispatch`로 시작한다. 재실행에도 새 승인이 필요하다. PR, 일반 push, 태그 push는 게시를 시작하지 않는다.
- 소유자 승인 없이 태그·릴리스·패키지를 만들거나 변경하지 않는다. 저장소 설정도 승인 없이 변경하지 않는다.

## 개발 규칙

- 서버·DB·작성 MCP는 [API 스킬](.agents/skills/qarness-web-api/SKILL.md), 서버·계약 테스트는 [API 테스트 스킬](.agents/skills/qarness-web-api-test/SKILL.md)을 읽는다.
- `daemon/`, `protocol/`, `deploy/daemon/`, `workers/`는 [대몬 스킬](.agents/skills/qarness-web-daemon/SKILL.md)을 읽는다.
- React 콘솔은 [프런트엔드 스킬](.agents/skills/qarness-web-frontend/SKILL.md), 콘솔 테스트는 [프런트엔드 테스트 스킬](.agents/skills/qarness-web-frontend-test/SKILL.md)을 읽는다.

- 호출자와 사용자가 의존하는 동작을 가장 좁은 계층에서 테스트한다. 선언·구현·기존 테스트를 되풀이하지 않는다.
- Python 서식과 import 순서는 Ruff, 웹은 Prettier와 ESLint를 따른다.
- 자격 증명과 구독 로그인 자료를 프로세스 인자·로그·에이전트 출력에 남기지 않는다. 자격 증명 파일 내용을 출력하거나 사용자 PC의 실제 설정을 바꾸지 않는다. 테스트에는 임시 설정과 합성 데이터를 쓴다.
