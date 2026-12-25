# Architecture

See [AGENTS.md](../../../../AGENTS.md#프로젝트-구조) and the spine's
「설계 원칙과 경계」 for feature ownership.

## Package boundaries

Feature dependencies run from `daemon` through `author`, `console`,
`proposal`, `review`, `execution`, and `catalog` to `guide`. `execution`
never imports `review`.
`system` and `user` are independent of other features. `user`
calls no other feature's domain. Cross-feature access goes through the
owner's public service. Keep model and CRUD imports inside their feature
and register model metadata for Alembic at the infrastructure boundary.

`catalog.schema.definitions` is the public boundary for TC and Tool input types and pure validation rules. Only `console.schema.catalog` may import these definitions directly and re-export them under their original names. Proposal validation goes through the public catalog service. Keep this Import Linter exception limited to that exact module pair. CRUD, ORM models and other internal layers remain private.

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

Create `api/`, `schema/`, `domain/`, `service/`, `crud/` and `model/` as
packages within the owning feature when the layer has a responsibility.
Keep console routes in `console/api/` and call other features through their
public services. Routes import console schemas, use cases, HTTP response
helpers and FastAPI dependency types. The `user/security/session.py` dependencies
interpret the cookie and tab header, enforce Origin and perform the first
session and permission checks. They use the framework-independent session
and permission functions in `user/service/sessions.py`. The
`user/security/author.py` dependency authenticates author bearer credentials.
Each route invokes one console use case and sends its response. Keep FastAPI
and `user/security/` out of console services.
The registrar installs shared exception handlers and cache-control middleware
for the console and author HTTP contracts.

A console route checks the request origin (writes only), session, tab account,
permission, input format and target, in that order. The order comes from E05
`x-accounts.request_checks`.

- Declare the caller as the first parameter,
  `actor: Annotated[Principal, Depends(requires('console.qa.write'))]`. List every
  permission the route needs, add `admin=True` for administrator routes, and
  leave the list empty when any full session may call it.
- Use `requires` for writes and for reads that wait on external I/O. It closes
  its own DB session before the route starts. Use `requires_read` for other reads.
  It shares the route's `CurrentReadSession` snapshot.
- Put `RequireOrigin` in `dependencies=[...]` of every write, and
  `Depends(require_human_credential)` or `Depends(require_account_owner)` where
  the contract limits the credential. These run before the parameters.
- Take `IdempotencyKey` for writes with a replay contract, and keep it and any
  other dependency that can raise after `actor`.
- A dependency that authorizes takes no path, query, header or body parameters.
  FastAPI skips a dependency whose parameters are invalid and answers 422.
- Leave the project scope to the service, which answers 404. A write service
  rechecks the declared permissions in its transaction. A `requires_read` use case
  reads the permissions again only to report what the person may change.

Sign-in, sign-out and the change stream authorize in their own way. When the
permission depends on the target, declare only the session and follow the
owning contract.

Keep product operator commands in `backend/cli/` and development and infrastructure
scripts, including local migration and baseline checks, in `backend/scripts/`.
The CLI is an entry layer alongside the API. CLI handlers parse arguments, call
public feature services, and map typed failures to exit codes and terminal output.
They use shared transaction helpers and follow the same restrictions on SQLAlchemy,
CRUD and model imports as API handlers, including under `TYPE_CHECKING`.

| Layer | Owns |
| --- | --- |
| API | Routes, authentication dependencies, service calls and response contracts |
| Schema | Request validation and response serialization |
| Domain | Pure transitions, predicates and calculations with explicit inputs, including time |
| Service | Use-case orchestration, applying domain policy, typed failures and adapter calls |
| CRUD | All feature queries, locks and database writes using the supplied session |
| Model | ORM mappings and persistence constraints |

Write services as module-level functions. Callers pass sessions, timestamps and other dependencies as arguments.
Import another feature's public service module and call through it, for example
`from backend.app.user.service import sessions` and `sessions.issue_session(...)`.
Keep stateless service classes and module-global service instances out of the service layer.
Create stateful external clients, such as S3 or model API clients, once per application at assembly
and inject them so tests can substitute them.

Route modules use schemas for body, path and query validation and never import
`pydantic` or `pydantic_core` directly. Lower layers cannot import routes.
Services import CRUD as modules. A service does not re-export CRUD functions or ORM types or return ORM objects to other features.

Services, API and domain packages do not import SQLAlchemy, including under
`TYPE_CHECKING`. Use the `AsyncSession` type exposed by `backend.database`
when annotating a supplied session. CRUD translates database errors into
typed failures before services or API code handles them.
Domain rules are independent of HTTP, database sessions, ORM, I/O and other
feature layers. Test that a SQL filter agrees with its domain predicate when
both express the same rule. Console, daemon and author requests share the
owning service where their contracts share a rule.

## Transaction ownership and locks

Console use cases own transaction lifetimes for writes, including locking,
permission rechecks, last-administrator protection and audit writes. Pass
the verified account and session IDs into writes. After acquiring account
locks, reload that same session and recheck permissions through user services.
Read dependencies and the use case share a request snapshot. CRUD may
flush when a service needs a database result. A write use case commits before
returning success and owns rollback and session cleanup. Route handlers
cannot call transaction helpers, CRUD, or audit functions directly.

Follow the spine's 「공통 규칙」 for lock order and modes, and the owning
contract for workflow-specific locks and recovery. Re-read any previously
loaded state after taking the lock and before making decisions.

Release DB connections and locks before S3 operations, long-poll or SSE
waits, and model calls. When work resumes, use a short transaction to recheck
conditions and commit the result.
