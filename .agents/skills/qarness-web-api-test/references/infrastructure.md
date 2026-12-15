# Server Test Infrastructure

Read this when wiring pytest, fixture modules, parallel workers, database
clients or HTTP tests. These are conventions for the future test suite.

## Owners and test environment

- The root Python project owns pytest marker registration, collection and
  async options. Use pytest-asyncio for async tests. If using xdist, give
  workers independent databases.
- Establish test settings in `tests/conftest.py` before importing any module
  that reads configuration or creates an engine or app. Bind everything to
  synthetic credentials and the dedicated `qarness-web-ci` stack. Fail
  closed if setup or teardown points outside the current test namespace.
- Register fixture modules from `tests/conftest.py`. Keep fixture lifecycle
  under `tests/fixtures/` and reusable database, clock and HTTP helpers
  under `tests/support/`. A fixture creates state and releases resources.
  Requests and scenario-specific assertions belong in tests.

## Async lifecycle

Use consistent session-scoped loops for session-scoped async fixtures and
their tests. An async engine, session or client is created, used and closed
on the same event loop. Keep pools small across parallel workers. Dispose of
clients and engines before dropping their databases.

## Database and object isolation

- Give each run a unique database namespace. Prepare a disposable,
  Alembic-migrated template for the run and clone it for each worker when
  sharing a PostgreSQL instance. Reject database creation or teardown
  requests outside the run's namespace.
- For ordinary tests, open an outer transaction that the test always rolls
  back. Bind request sessions using savepoints, so a service workflow can
  use the normal commit and rollback path without affecting the rest of the
  suite. Ensure setup data is visible to the sessions that exercise it.
- For real commits, concurrent writers or code that opens a separate
  session, clone a disposable database for the test. Each request gets a
  distinct real session. Commit the setup rows before dispatching. Clean up
  the database at teardown.
- Use a separate empty database for migrations and first installation.
  Run the intended migration path on PostgreSQL. Compare constraints and
  indexes with the models, checking predicates and CHECK definitions that
  autogeneration may miss. Exercise upgrades of representative deployed
  data and downgrades where supported. Unknown stamps should fail without
  altering existing data.
- Isolate S3 keys by test run and worker and delete only test-owned objects.
  Use temporary settings and synthetic credentials. Never print values
  inherited from the user's environment or read local provider credentials.

## HTTP and external boundaries

Use `httpx.AsyncClient` with `ASGITransport` against the actual app. An
ordinary client may override the database dependency to use the rollback
fixture. A concurrent client uses normal per-request sessions against the
test's committed database. Enter the app lifespan explicitly when startup
or shutdown is part of the behavior under test. For behavior that depends
on real streaming or disconnects, use a disposable server and bounded
waits against the test stack.

Use real PostgreSQL and test S3 for integration behavior. Replace the
external adapter for specific faults such as a lost S3 response. Control time
with a fixture that advances or moves explicitly. A fake records only the
safe inputs it needs to prove behavior.
