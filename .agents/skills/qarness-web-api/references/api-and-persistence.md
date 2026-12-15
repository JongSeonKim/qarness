# API and Persistence

## Routes and daemon bundles

Expose `router` in resource modules under `backend/app/<feature>/api/v1/<area>/`
and keep their paths relative. Each feature's `api/router.py` defines
`include_routers(app, *, responses)` and includes its resource routers directly
on the app with the full versioned prefix, tags and shared `OpenAPIResponses`.
The application router calls each feature's function. Put endpoint descriptions,
response examples and other OpenAPI-only arguments in the matching module under
the area's `openapi/` directory.

Route names must be unique because the registrar uses them as operation IDs.
Export the schema with `uv run python -m backend.core.export_openapi` using the
controller settings. Use the owning contract for public shapes.
웹 OpenAPI는 콘솔·설정·작성 경로를 다룬다. 대몬 경로는 해당 프로토콜 버전의
`protocol/contracts/daemon/<version>/` 묶음을 사용한다. 원본 계약은 스파인
「계약 색인」에서 E05·E01과 대상 버전의 E02 작업 메시지 계약을 찾는다.
릴리스 검증은 공용 패키지 `qarness_protocol`을 사용한다. 이 패키지는
`protocol/qarness_protocol/release-contract.json`에 채택된 `Release` 스키마와
`contract_sha256`을 대조한다. 계약 묶음 생성·채택·검증 명령은
[대몬 스킬의 공용 계약 절](../../qarness-web-daemon/SKILL.md#공용-계약)을 따른다.

## Validation, errors and replay

The registrar installs generic exception handlers and supplies the default
OpenAPI 422 response for feature routers. Feature routes use their owning
contract for typed error envelopes. Mark routes with `RequestBodyLimit`,
`ExternalIoRoute` or `UncappedRoute` when their contracts require different
request handling. The registrar collects these markers before building
the middleware stack.

- Reject NUL in values written to PostgreSQL TEXT or JSONB. Validate wire
  types and constraints from the owning route contract.
- Map typed failures through shared HTTP handling for routes and request
  gates. Use each route's status, stable code and declared contract or
  OpenAPI error type. E01 `Error` and E02 `ConsoleError` are distinct.
- Keep rejected input, credentials, prompts and internal exception details
  out of error responses. Use an explicit transaction for any required
  security or recovery record so a rejected write cannot roll it back.
- Follow the route's idempotency contract. Re-authorize the current actor
  and scope before returning a replayed result.

## Project scope and evidence

Include the project condition in SQL for every scoped lookup, list, lock
and reference, including IDs in request bodies. Apply scope and filters
before pagination and use stable ordering with a tie-breaker. Recheck
revocable authorization under the appropriate transaction lock before
committing. Follow the spine's AD-2 for personal key scope.

Use AD-8 and E02 AD-21 and the evidence contract for upload authorization,
registration and sealing. Preserve an object whose registration commit
result is unknown until the database outcome can be reconciled. See
[transaction ownership](architecture.md#transaction-ownership-and-locks)
for external I/O.

## Models and Alembic migrations

Keep a single owner for closed business values, typically an enum in the
owning feature. Reuse those values for schema, storage constraints and
policy. Freeze historical values inside their migration revisions.
Preserve historical revisions and recorded snapshots as catalog rows change.

Use the E05 initial schema, seed and setup contract. Inherit ORM models from
`backend.database.base.Base` and import their modules in `backend/alembic/env.py`
to register them for autogeneration.

- Until the first production deploy, keep one revision, `0001_baseline.py`.
  Use `uv run alembic check` against a disposable DB at the previous schema to
  identify model changes. Edit `upgrade()` and `downgrade()` in `0001` in place
  and [rebuild the local DB](../../../../deploy/README.md#로컬-개발). Prek and CI
  require `0001` to be the only revision and head, with no parent.
- At the first production deploy, freeze `0001` using the owner-approved
  signed deployment record and introduce CI verification against that record.
  After the freeze, preserve deployed revisions and append each new revision
  to the previous head.
- The PostgreSQL pytest setup upgrades a clean template DB to head and runs
  Alembic's drift check before tests clone it. Check CHECK constraints,
  foreign keys, partial indexes and server defaults explicitly where needed.
  Verify supported downgrades and test upgrades with representative data.
  See the [server test setup](../../qarness-web-api-test/references/infrastructure.md).
