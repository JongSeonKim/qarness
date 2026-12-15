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
The web OpenAPI covers console, setup and author routes. For daemon routes,
use the published bundle pinned by immutable ORAS digest for the applicable
protocol version. The spine's contract index locates E01/E05 and the E02
work-message contract for its version.

For daemon changes, resolve the change in the owning contract, refresh the
tracked source copies with their planning commit, then regenerate and verify
`contracts/daemon/<version>/` with the contract tooling. Never hand-edit a
generated bundle or overwrite a published version.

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

Use the E05 initial schema, seed and setup contract for the new history in
`backend/alembic/`. Keep deployed revisions and IDs immutable. Add a new
revision for schema changes and compare a clean install and an upgrade of
representative deployed data with model metadata, including CHECKs, foreign
keys, partial indexes and server defaults. Verify supported downgrades and
reject unrepresentable data before changing it. See the
[server test setup](../../qarness-web-api-test/references/infrastructure.md)
for disposable databases.
