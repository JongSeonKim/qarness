# qarness-web

이 저장소에서 일하는 모든 에이전트가 먼저 읽는 안내다.

## 제품 설명

`qarness-web`은 새 qarness의 컨트롤러 서버, 웹 콘솔, 작성 Agent용 `author` MCP다. 사용자는 웹에서 회차를 만들고 TC를 실행한다. 작업은 실행자 본인의 활성 대몬 한 대에만 배정된다. 별도 `qarness-runner` 저장소에서 배포하는 Linux OCI 대몬이 실행 Agent와 검토 Agent를 사용자 본인의 Codex CLI 또는 Claude Code 구독으로 구동한다. 실행 Agent가 1차 판정과 증거를 남기면 검토 Agent가 증거를 열어 대조하고 2차 검토와 변경 제안을 기록한다. 웹은 SSE로 변경을 받는다. 권한 있는 사람이 예외를 판단하고 제안을 승인 또는 거절하며 회차를 확정한다. `author` MCP는 허용된 지침과 카탈로그를 읽고 TC·Tool 변경을 제안한다.

첫 사용자는 소유자이며 새 스택을 직접 써서 검증한 뒤 팀원으로 확대한다. 새 스택의 데이터는 빈 상태에서 시작한다. 옛 코드 저장소 `qarness-legacy`로 운영하는 58010 스택은 폐기 예정이며, E05 5.3에서 소유자가 새 서비스 출시를 승인한 뒤 운영을 종료한다. 기존 데이터·작업·제안은 이관하지 않는다. 구 데이터 보관과 폐기는 별도 결정이다.

## 요구사항

요구사항은 기획 저장소 `qarness`(로컬 `~/VscodeProjects/qarness`, GitHub `JongSeonKim/qarness`)의 `Project/initiative-qarness-web-daemon/`에 있다. 구현과 인수의 계약은 그 아래 `tickets/`의 에픽·스토리와 함께 제공된 계약 및 시험 사례다. 기획 저장소는 읽기만 한다. 티켓·설계와 다르게 가야 하면 BMAD 오케스트레이터를 거쳐 PO에게 알린다. 출처를 적을 때는 기획 저장소의 커밋을 쓴다. 그 이전에 Obsidian 볼트(`JongSeonKim/obsidian`)에서 받은 커밋 해시는 「볼트 이력」으로 표시한다.

| 이니셔티브 폴더 안의 문서 | 확인할 내용 |
| --- | --- |
| `initiative-qarness-web-daemon.md`, `prd-qarness-web-daemon.md` | 제품 범위, 사용자, 출시 목표 |
| `arch-spine-qarness-web-daemon.md` | 공통 설계, 모듈 소유권, AD-1·AD-2·AD-10, 에픽 간 경계 |
| `tickets/epic-new-repos-launch-and-sunset/arch-epic-new-repos-launch-and-sunset/arch-epic-new-repos-launch-and-sunset.md` | 독립 빌드·승격, 대몬 계약 배포, 처음 설치할 때의 스키마와 초기화 |
| `ux-system-qarness-web-daemon/DESIGN.md`, `ux-system-qarness-web-daemon/EXPERIENCE.md` | 새 화면의 시각 기준, 구성, 상태와 행동, 화면 문구. 새 화면의 근거로 Penpot 시안을 사용하지 않는다 |

## 기술 스택

| 구성 | 시작 기준 |
| --- | --- |
| 서버 | Python 3.14, FastAPI 0.164.0 |
| 데이터 | PostgreSQL 17, SQLAlchemy 2.1.6, Alembic 1.20.1 |
| 웹 | Node.js 24, React 19.3.1, TanStack Query 5.107.1 |
| 증거 저장과 배포 | SeaweedFS 4.53의 S3 API, Docker와 Compose |
| Python 개발 | uv와 `uv.lock`, hatchling, Ruff, basedpyright, Import Linter, prek, pytest |
| 웹 개발 | pnpm, Vite, TanStack Router, Tailwind CSS 4, Radix, Vitest, Testing Library, MSW, openapi-typescript |

계약 검증 라이브러리는 두 저장소에서 같은 버전으로 고정한다. `rfc8785==0.1.4`, `cryptography==51.0.1`, `jsonschema==4.26.0`, `rfc3339-validator==0.1.4`, `rfc3986-validator==0.1.1`을 쓴다. `jsonschema[format]` extra는 GPL 라이브러리인 `rfc3987`을 끌어오므로 쓰지 않는다.

## 프로젝트 구조

현재는 README와 이 안내 문서 및 스킬만 있다. 다음 표는 후속 PR에서 만들기로 한 구조다.

| 경로 | 책임 |
| --- | --- |
| `backend/main.py`, `backend/core/` | FastAPI 진입점, 설정, 앱 조립 |
| `backend/common/`, `backend/database/` | 공통 타입·오류·권한 평가 도구, DB 연결·세션 |
| `backend/alembic/`, `backend/scripts/` | 새 마이그레이션 이력, 빈 스택 초기화와 운영 명령 |
| `backend/app/<feature>/` | 기능별 `api/`, `schema/`, `domain/`, `service/`, `crud/`, `model/`. 책임이 생길 때 해당 계층을 만든다 |
| `frontend/` | 컨트롤러 이미지에서 같은 출처로 제공하는 React 콘솔 |
| `contracts/daemon/<version>/`, `contracts/source/`, `contracts/tooling/` | 버전별 대몬 프로토콜과 공통 시험 벡터의 배포 묶음, 기획 저장소 계약의 원본 사본·출처, 생성·검증 도구. 생성한 묶음은 직접 고치지 않는다 |
| `deploy/` | 로컬 빈 스택, 테스트·CI용 스택, 정적 웹을 포함한 컨트롤러 이미지 |
| `tools/author_mcp/` | 5.2에서 만드는 독립 설치 가능 stdio MCP wheel |
| `tests/` | 서버 단위·API·통합 시험과 계약 검증 |
| `.agents/skills/`, `.claude/skills` | 개발 스킬과 이 디렉터리를 가리키는 심볼릭 링크. 이 PR에 포함한다 |

### 모듈과 에픽

| 모듈 | 소유 범위 | 채우는 에픽·스토리 |
| --- | --- | --- |
| `system` | 설치 상태, 첫 설정 종료, 감사 기록 | E05 5.1 |
| `release` | 서명 명세, 릴리스 검사와 승인 목록 | E05 5.1에서 기반, 5.3에서 출시 검증 |
| `user` | 사람 세션·권한·프로젝트 할당, 개인 계정과 키, 기기 세대·연결·준비·역할별 설정 이력과 적용 버전 | E05 5.1 인증·권한, 5.2 작성 키, E01 대몬 연결·준비·교체 |
| `guide` | 역할 지침과 증거 기준 버전 | E05 5.1 초기 기준, 5.2 작성 Agent 조회 |
| `catalog` | TC·Tool 리비전, SUT 기본값 | E05 5.1 초기 카탈로그·SUT, 5.2 작성 Agent 조회. E02에서 스냅샷의 원본으로 사용 |
| `execution` | 회차·회차 TC·Run, 고정 컨텍스트·증거, TC 작업·시작 승인·중단·실행자별 점유 | E02 웹 회차, 배정·실행·증거, 중단·정리. E04가 대기 취소·새 시도의 실행 계약을 사용 |
| `review` | 검토 작업·열람 기록·2차 검토, 사람 판단 이력, 확인 대상과 확정 차단 계산 | E03 자동 검토·검토 재요청, E04 사람 판단 |
| `proposal` | 변경 제안과 근거, 사람 결정, 회차 확정과 첨부 고정 | E05 5.2 작성 제안, E03 검토 제안, E04 제안 결정·확정 |
| `console` | 웹 조회·쓰기 API의 서비스 조합과 SSE | E05 5.1 초기 설정, E01 대몬 화면, E02부터 공통 SSE, E03·E04 검토·판단·확정 화면 |

5.1 뒤에 E01의 1.1과 E05의 5.2를 독립적으로 진행할 수 있다. 5.3은 E01–E04가 끝난 뒤 통합 검증과 출시, 승인 후 구 서비스 종료를 맡는다.

- 주 의존 방향은 `console` → `proposal` → `review` → `execution` → `catalog` → `guide`다. `execution`은 `review`를 import하지 않는다. 기능 모듈의 모델과 CRUD는 해당 모듈만 사용한다. 다른 모듈의 데이터는 그 모듈의 서비스를 통해 읽는다.
- `system`, `release`, `user`는 다른 기능 모듈에 의존하지 않는다. `user`는 다른 모듈의 도메인을 호출하지 않는다. API 조합 계층은 인증한 행위자와 같은 요청의 DB 세션을 각 서비스에 넘긴다.
- `common`은 `app`을 import하지 않는다. 라우트는 Pydantic을 직접 import하지 않고 입력 검증을 스키마에 맡긴다. `domain`은 `schema`, `crud`, `service`, `model`과 독립적인 순수 규칙을 담는다. Import Linter는 타입 전용 import도 검사한다.

## 다른 저장소와의 경계

`qarness-web`과 `qarness-runner`는 독립적으로 빌드한다. Runner 저장소는 Linux 플랫폼별 대몬·TC·검토 OCI 이미지와 서명한 릴리스 명세를 배포한다. 웹 저장소는 프로토콜과 공통 시험 벡터를 생성해 GHCR에 ORAS 산출물로 게시한다. 빌드와 계약 검증에서 두 저장소가 공유하는 것은 불변 digest로 고정한 계약 묶음과 위의 라이브러리 버전이다. 계약을 바꾸면 양쪽 CI가 같은 후보 digest로 계약 시험을 통과해야 한다. 실행 시 연결·재접속·배정·승인은 E01/E05 계약과 `release`의 승인 목록을 따른다.

`qarness-runner`와 옛 코드 저장소 `qarness-legacy`(로컬 `~/VscodeProjects/qarness-legacy`, `main@10eed96d`)를 import하거나 상대 경로, 서브모듈, Git 소스 의존성으로 연결하지 않는다. `qarness-legacy`는 읽기 전용 참고 자료다. 이름이 같은 기획 저장소 `qarness`는 코드가 아니라 요구사항 문서를 담는다. 새 요구에 맞고 구 데이터나 설치 상태 없이 시험할 수 있는 단위만 선별 이식한다. 사람 세션, 개인 대몬 키, 개인 작성 키의 경계는 AD-2를 따른다.

## 옛 스택 보호

58010/58021 스택에 접근해 읽거나 수정하거나 중지하지 않는다. 포트 `58010–58012`, `58020–58022`, `55432`, `55000`과 Compose 프로젝트 `qarness-controller` 및 그 볼륨은 구 스택에 속한다. 구 키·쿠키·DB를 읽거나 재사용하지 않는다.

| 환경 | Compose 프로젝트 | 호스트 포트 |
| --- | --- | --- |
| 새 로컬 스택 | `qarness-web-local` | API 59010, DB 59011, S3 59012 |
| 새 테스트 스택 | `qarness-web-ci` | DB 59432, S3 59333 |

## 절차 규칙

GitHub Free 비공개 저장소이므로 브랜치 보호와 보호 환경 승인 기능 대신 소유자가 정한 절차를 따른다.

- `main`에 직접 push하지 않는다. PR의 최신 SHA에 필수 CI가 모두 성공하고 소유자가 명시적으로 승인한 뒤에만 병합한다. 에이전트는 스스로 병합하지 않는다.
- 게시할 때마다 소유자가 대상 SHA·검사 결과·산출물 digest를 확인해 승인한다. 게시 실행은 소유자가 `main`에서 수동 `workflow_dispatch`로 시작한다. 재실행에도 새 승인이 필요하다. PR, 일반 push, 태그 push는 게시를 시작하지 않는다.
- 소유자 승인 없이 태그·릴리스·패키지를 만들거나 변경하지 않는다. 저장소 설정도 승인 없이 변경하지 않는다.

## 개발 규칙과 스킬 안내

| 작업 | 읽을 스킬 |
| --- | --- |
| FastAPI의 모듈·라우트·업무 규칙·DB·마이그레이션·대몬/콘솔 API | [qarness-web-api](.agents/skills/qarness-web-api/SKILL.md) |
| pytest의 단위·API·통합·계약 시험, fixture와 DB 격리 | [qarness-web-api-test](.agents/skills/qarness-web-api-test/SKILL.md) |
| React 콘솔의 화면·부품·라우팅·API와 SSE | [qarness-web-frontend](.agents/skills/qarness-web-frontend/SKILL.md) |
| Vitest·Testing Library·MSW를 쓰는 콘솔 시험 | [qarness-web-frontend-test](.agents/skills/qarness-web-frontend-test/SKILL.md) |

- 테스트는 호출자와 사용자가 의존하는 동작을 가장 좁은 계층에서 확인한다. 선언을 되풀이하거나 구현을 그대로 옮기거나 다른 테스트와 겹치는 테스트는 쓰지 않는다.
- Python 서식과 import 순서는 Ruff를 따른다. 웹은 Prettier와 ESLint를 따른다. 훅이 파일을 고치면 다시 stage한다. 콘솔 계약이 바뀌면 OpenAPI에서 타입을 다시 생성하고 `gen:api`와 `check:api`로 생성본을 관리한다.
- 자격 증명과 구독 로그인 자료를 프로세스 인자·로그·에이전트가 읽는 출력에 남기지 않는다. `~/.claude.json` 같은 자격 증명 파일이나 토큰 파일의 내용을 출력하지 않는다. 사용자 PC의 실제 설정은 바꾸지 않고 시험에는 임시 설정과 합성 데이터를 쓴다.
- 새 저장소에서 실행할 검사 명령과 훅 구성은 후속 PR에서 정한다. E05의 필수 CI 검사 이름과 게시 소유자 계정 ID도 아직 확정되지 않았다.
