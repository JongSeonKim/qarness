---
name: qarness-web-api
description: FastAPI 경로, 서버 기능 계층, DB, 마이그레이션, 작성 MCP를 다룰 때 사용한다.
---

# qarness-web API

[AGENTS.md](../../../AGENTS.md)에서 스파인과 담당 에픽·스토리 계약을 찾는다.
독립 작성 MCP 패키지는 E05 스토리 5.2와 해당 계약을 따른다.
공용 프로토콜과 대몬 작업은 [대몬 스킬](../qarness-web-daemon/SKILL.md)을 따른다.

| 작업 | 참고 |
| --- | --- |
| 기능 간 import, 도메인, 요청 세션, 잠금 | [API 아키텍처](references/architecture.md) |
| 스키마, 오류, 대몬 API, 프로젝트 범위 SQL, 마이그레이션 | [API와 영속성](references/api-and-persistence.md) |
| 콘솔 조합, 설정 게이트, SPA, SSE | [콘솔 API](references/web.md) |
| TypeScript에 영향을 주는 콘솔 OpenAPI 변경 | [프런트엔드 API 경계](../qarness-web-frontend/references/api-boundary.md) |

Python 주석과 docstring은 영어로 쓴다. FastAPI가 검사하는 타입은 런타임에서 참조할 수 있게 둔다.
pytest는 [API 테스트 스킬](../qarness-web-api-test/SKILL.md)을 따른다.
