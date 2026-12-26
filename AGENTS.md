# qarness

## 제품 설명

개발 저장소 `qarness`(`~/VscodeProjects/qarness`, GitHub `JongSeonKim/qarness`)는 `qarness-web` 컨트롤러 서버·웹 콘솔, 작성 Agent용 `author` MCP를 담는다. 컨트롤러와 콘솔은 QA 회차와 TC 실행·검토·확정을 관리하고, 작성 MCP는 카탈로그를 읽고 변경을 제안한다.

## 요구사항

기획 저장소 `qarness-bmad`(`~/VscodeProjects/qarness-bmad`, GitHub `JongSeonKim/qarness-bmad`)의 `Project/initiative-qarness-web-daemon/`을 읽기 전용으로 사용한다. 작업 지시서에 명시된 기획 저장소 커밋을 기준으로 삼고 PR 본문에 해당 커밋을 출처로 기록한다. 티켓이나 설계와 다르게 구현해야 하면 BMAD 오케스트레이터를 거쳐 PO에게 알린다.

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

시작 버전은 스파인 「기술 스택」을 따른다.

## 프로젝트 구조

코드를 추가할 때 아래 구조를 따른다.

| 경로 | 책임 |
| --- | --- |
| `backend/main.py`, `backend/core/` | FastAPI 진입점, 설정과 앱 조립 |
| `backend/common/`, `backend/database/` | 공통 타입·오류·권한 평가, DB 연결·세션 |
| `backend/cli/` | 제품 운영 명령의 진입 계층 |
| `backend/alembic/` | DB 마이그레이션 |
| `backend/scripts/` | 개발·인프라 스크립트 |
| `backend/app/<feature>/` | 필요한 계층을 `api/`·`schema/`·`domain/`·`service/`·`crud/`·`model/` 패키지로 둔다. 기능 쿼리와 잠금은 소유 기능의 `crud/`에서 실행한다. |
| `frontend/` | React 콘솔 |
| `deploy/controller/`, `deploy/compose.*.yml` | 컨트롤러 이미지와 로컬·테스트 스택 |
| `tools/author_mcp/` | 독립 설치 가능한 stdio MCP wheel |
| `tests/` | 서버 및 계약 테스트 |
| `.agents/skills/`, `.claude/skills` | 개발 스킬과 이를 가리키는 심볼릭 링크 |

| 모듈 | 코드 배치 기준 |
| --- | --- |
| `system` | 인스턴스·감사 |
| `user` | 사람 세션·권한·프로젝트 할당, 작성 키, 대몬 연결과 기기 상태·설정 |
| `guide`, `catalog` | 각각 역할 지침·증거 기준과 TC·Tool 리비전·SUT 기본값 |
| `execution` | 회차·회차 TC·Run, 고정 컨텍스트·증거, 작업 배정과 중단 |
| `review` | 검토·열람 기록, 사람 판단, 확인 대상과 확정 차단 |
| `proposal` | 변경 제안과 사람 결정, 회차 확정과 첨부 고정 |
| `console` | 웹 API와 대몬 API 유스케이스의 서비스 조합, SSE |
| `author` | 작성 키로 인증하는 작성 도구 API. 다른 기능의 공개 서비스를 조합한다 |
| `daemon` | 실행 환경(PC) 등록·인증·제어 API. 다른 기능의 공개 서비스를 조합한다 |

에픽별 작업 범위는 스파인 「기능과 에픽 매핑」, 계층과 import 규칙은 [API 아키텍처](.agents/skills/qarness-web-api/references/architecture.md)를 따른다.

## 빌드와 게시

컨트롤러 빌드·게시와 작성 MCP 패키징은 담당 스토리 계약을 따른다.

## 데이터와 호환성

소유자가 정식 출시를 승인하기 전까지 로컬과 배포 환경의 데이터를 보존하지 않는다. 소유자가 보면서 쓰는 배포 환경은 첫 운영 배포로 보지 않는다.

- DB 구조를 바꿀 때는 `0001_baseline.py`를 직접 고치고 DB와 증거 저장소를 비운 뒤 다시 만든다. 새 리비전이나 데이터 이관 코드를 추가하지 않는다.
- 이전 API·저장 형식·설정을 위한 호환 코드와 대체 경로를 두지 않는다. 계약을 바꾸면 호출하는 쪽도 같은 변경에서 고친다.
- 제품 기능인 TC·Tool 리비전, 회차 스냅샷, 증거, 감사 기록의 보존 규칙은 그대로 구현하고 시험한다.

## 로컬 스택

| 환경 | Compose 프로젝트 | 호스트 포트 |
| --- | --- | --- |
| 로컬 스택 | `qarness-web-local` | API 59010, DB 59011, S3 59012 |
| 테스트 스택 | `qarness-web-ci` | DB 59432, S3 59333 |

## 브랜치와 커밋

- 작업 브랜치는 최신 `dev`에서 만든다. 저장소의 기본 브랜치가 `main`이므로 PR을 열 때 기준 브랜치로 `dev`를 명시한다. 스토리 통합 브랜치는 쓰지 않는다. 병합한 브랜치와 워크트리는 지운다.
- 기획 번호(에픽 E0n, 스토리 n.n, 요구사항 ID)는 PR 본문의 출처 표기에만 쓴다.
- 작업 브랜치 이름은 `<종류>/<내용>`이다. 종류는 `feat`, `fix`, `refactor`, `test`, `docs`, `chore` 중 하나이고, 내용은 영문 소문자 kebab-case로 짧게 쓴다. 예: `feat/setup-first-admin`.
- 작업 브랜치는 `.worktrees/` 아래 워크트리에서 다룬다. 워크트리는 `wt switch --create <브랜치>`나 paseo로 만들고, 새 워크트리는 `paseo.json`의 준비 명령(`backend/.env` 복사, Python·웹 의존성 설치, CodeGraph 색인)을 거친 뒤 쓴다.
- 앞 PR에 의존하면 해당 PR의 작업 브랜치에서 분기하고 그 브랜치를 기준으로 PR을 연다. 앞 PR이 병합되면 PR의 기준 브랜치를 `dev`로 바꾼다.
- PR 하나는 한 가지 목적만 담는다.
- 서버(`backend/`)와 화면(`frontend/`)을 모두 바꾸는 작업은 둘로 나눠 서로 다른 작업자에게 맡기고 PR도 나눈다. 서버를 먼저 합치고 화면이 그 위에서 이어 간다. 서버만 합치면 지금 화면이 깨지는 변경은 두 PR이 모두 준비된 뒤 이어서 합친다. 한쪽만 바꾸는 작업은 한 명이 맡는다.
- 커밋 메시지와 PR 제목은 Conventional Commits 형식으로 쓴다. 종류와 범위는 영문, 설명은 한국어다. 예: `feat(user): 첫 관리자 설정을 한 번에 처리한다`.

## 절차 규칙

- CI나 시험을 수정할 때 [학습 문서](docs/solutions/)에서 관련 사례를 찾는다. 문서는 주제별로 두며 머리말의 `module`, `problem_type`, `tags`로 검색할 수 있다.
- 오케스트레이터는 다른 모델의 리뷰를 통과한 작업 브랜치를 최신 `dev`에서 만든 모음 브랜치 하나에 병합 커밋으로 합친다. 작업 PR이 하나뿐이면 그 PR이 모음 브랜치 역할을 한다. 모음 브랜치에서 전체 로컬 검사를 한 번 돌리고, 통과한 트리 그대로 `dev`에 병합 커밋으로 병합한다. 실패하면 원인이 된 작업 브랜치를 고치거나 빼고 모음 브랜치에서 다시 검사한다. 개발·리뷰 에이전트는 병합하지 않는다.
- 소유자가 지시할 때만 `dev`를 `main`에 병합한다. `main`에 직접 push하지 않는다.
- CI는 `main` push와 Merge Queue에서 전체 검사를 실행한다. `main` 대상 PR은 변경 경로로 검사 범위를 정한다. 수동 `workflow_dispatch`는 `refs/heads/main`에서만 허용한다. `dev` 대상 PR은 로컬에서 검증한다.
- 작업 PR은 변경과 관련된 시험과 `uv run prek run --all-files`만 돌리고 결과를 본문에 기록한다.
- 모음 PR 본문에 `uv run prek run --all-files`, `qarness-web-ci`에서 실행한 `QARNESS_WEB_TEST_POSTGRES=1 uv run pytest`, `pnpm --dir frontend test` 결과를 기록한다.
- 같은 본문에 독립 wheel 설치 시험 `QARNESS_WEB_TEST_POSTGRES=1 QARNESS_WEB_TEST_FAIL_ON_POSTGRES_SKIP=1 uv run --locked pytest -n0 -p tests.conftest -p tests.integration.conftest tools/author_mcp/tests/test_installed_wheel.py` 명령과 결과도 기록한다.
- `AGENTS.md`와 `docs/`·`.agents/` 아래 `.md` 파일만 바꾼 PR은 `uv run prek run --all-files`만 돌려 본문에 결과를 기록한다. 모음 PR도 이 문서만 바꿨으면 같은 검사로 병합할 트리를 확인한다. 다른 파일이 하나라도 섞이면 모음 브랜치에서 전체 검사를 돌린다. `README.md`는 이미지나 패키지에 들어갈 수 있어 이 예외에 넣지 않는다.
- 모음 PR에 `deploy/preview*`, `deploy/supabase-root-2021-ca.crt`, DB 접속 코드·설정(`backend/database/connection.py`, `backend/database/db.py`, `backend/core/conf.py`의 DB 설정), `backend/alembic/env.py` 변경이 있으면 `QARNESS_WEB_TEST_POSTGRES=1 uv run pytest -m preview` 결과를 본문에 기록한다.
- `main`의 CI가 실패하면 다른 작업보다 먼저 복구한다.
- 게시할 때마다 소유자가 대상 SHA·검사 결과·산출물 digest를 확인해 승인한다. 게시 실행은 소유자가 `main`에서 수동 `workflow_dispatch`로 시작한다. 재실행에도 새 승인이 필요하다. PR, 일반 push, 태그 push는 게시를 시작하지 않는다.
- 소유자용 시험 앱 배포는 정식 게시에서 제외한다. 소유자가 직접 실행하거나 작업 병합 후 오케스트레이터가 소유자 Mac에서 전용 명령으로 실행하고 결과를 보고한다. 최신 `dev` 커밋도 배포할 수 있다. 이 예외로 운영 배포·태그·릴리스·패키지 게시를 허용하지 않는다.
- 소유자 승인 없이 태그·릴리스·패키지를 만들거나 변경하지 않는다. 저장소 설정도 승인 없이 변경하지 않는다.

## 개발 규칙

- 서버·DB·작성 MCP는 [API 스킬](.agents/skills/qarness-web-api/SKILL.md), 서버·계약 테스트는 [API 테스트 스킬](.agents/skills/qarness-web-api-test/SKILL.md)을 읽는다.
- React 콘솔은 [프런트엔드 스킬](.agents/skills/qarness-web-frontend/SKILL.md), 콘솔 테스트는 [프런트엔드 테스트 스킬](.agents/skills/qarness-web-frontend-test/SKILL.md)을 읽는다.

- 요청한 변경에 필요한 코드만 고친다. 주변 코드 정리나 새 추상화가 필요해 보이면 직접 하지 말고 PR 본문이나 보고에 적는다. 계약을 바꿀 때 호출하는 쪽을 함께 고치는 것은 필요한 변경에 든다.
- 주석과 docstring은 기본으로 달지 않는다. 이름과 타입으로 의도를 드러낸다. 설명을 지웠을 때 다음 사람이 코드를 잘못 고칠 만한 이유(순서, 동시성, 보안, 브라우저·라이브러리의 특이 동작)만 한두 줄로 남긴다. 시험으로 막을 수 있는 실수는 시험으로 남긴다.
- 코드를 고칠 때 옆의 주석이 맞지 않으면 함께 고치거나 지운다.
- 작업 중에는 바꾼 부분과 관련된 시험만 돌린다. 전체 검사는 오케스트레이터가 모음 브랜치에서 돌린다. 같은 커밋에서 통과한 시험은 다시 돌리지 않는다. 실패나 흔들림을 조사할 때는 예외다.
- 호출자와 사용자가 의존하는 동작을 가장 좁은 계층에서 테스트한다. 선언·구현·기존 테스트를 되풀이하지 않는다.
- 지운 기능·옛 이름이 없음을 확인하는 시험은 쓰지 않는다. 현행 계약의 동작만 시험한다.
- Python 서식과 import 순서는 Ruff, 웹은 Prettier와 ESLint를 따른다.
- 자격 증명과 구독 로그인 자료를 프로세스 인자·로그·에이전트 출력에 남기지 않는다. 자격 증명 파일 내용을 출력하거나 사용자 PC의 실제 설정을 바꾸지 않는다. 테스트에는 임시 설정과 합성 데이터를 쓴다.
