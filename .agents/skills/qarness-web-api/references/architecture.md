# Architecture

See [AGENTS.md](../../../../AGENTS.md#프로젝트-구조) and the spine's
「설계 원칙과 경계」 for feature ownership.

## Package boundaries

컨트롤러와 대몬 사이의 import 경계는 [대몬 스킬](../../qarness-web-daemon/SKILL.md#패키지-경계)을 따른다.

Feature dependencies run from `console` through `proposal`, `review`,
`execution`, and `catalog` to `guide`. `execution` never imports `review`.
`system`, `release`, and `user` are independent of other features. `user`
calls no other feature's domain. Cross-feature access goes through the
owner's public service. Keep model and CRUD imports inside their feature
and register model metadata for Alembic at the infrastructure boundary.

Declare settings in `backend/core/` and inject them at assembly.
`backend/common/` cannot import `backend.app`. Enforce these boundaries
with Import Linter, including imports under `TYPE_CHECKING`. The application
router at `backend/app/router.py` may import each feature's `api/router.py`
for assembly. The registrar owns app-wide lifespans in
`backend/common/lifespan.py` and installs middleware from `backend/middleware/`.
Shared middleware can read route markers and cannot import feature modules.
Keep CORS and body draining outside the concurrency and body limit gates.
Set up request context before access logging and route handlers.

## Layers

Add each feature layer when it has a responsibility.

| Layer | Owns |
| --- | --- |
| API | Routes, authentication dependencies, service calls and response contracts |
| Schema | Request validation and response serialization |
| Domain | Pure transitions, predicates and calculations with explicit inputs, including time |
| Service | Use-case orchestration, applying domain policy, typed failures and adapter calls |
| CRUD | Model-specific queries and locks using the supplied session |
| Model | ORM mappings and persistence constraints |

Route modules use schemas for body, path and query validation and never import
`pydantic` or `pydantic_core` directly. Lower layers cannot import routes.
Domain rules are independent of HTTP, database sessions, ORM, I/O and other
feature layers. Test that a SQL filter agrees with its domain predicate when
both express the same rule. Console, daemon and author requests share the
owning service where their contracts share a rule.

## Transaction ownership and locks

The request or work handler owns the transaction. API composition passes
the authenticated actor and the same request session to the relevant
services. Services may flush. The handler commits before reporting success
and owns rollback and session cleanup.

Follow the spine's 「공통 규칙」 for lock order and modes, and the owning
contract for workflow-specific locks and recovery. Re-read any previously
loaded state after taking the lock and before making decisions.

Release DB connections and locks before S3 operations, long-poll or SSE
waits, and model calls. When work resumes, use a short transaction to recheck
conditions and commit the result.
