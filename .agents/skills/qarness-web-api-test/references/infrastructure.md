# Server Test Infrastructure

## Pytest setup

Establish test settings in `tests/conftest.py` before importing modules that
read configuration or create an engine or app. Register fixture modules
there. Keep fixtures in `tests/fixtures/`, reusable helpers in
`tests/support/` and scenario-specific requests and assertions in tests.
Use the dedicated test stack in
[AGENTS.md](../../../../AGENTS.md#옛-스택-보호). Stop setup or teardown that
would touch resources outside the current test namespace.

## Database and object isolation

Create, use and close async engines, sessions and clients on the same event
loop. Dispose of clients and engines before dropping databases. Isolate
databases and S3 keys by run and parallel worker.

- For ordinary tests, use an outer transaction that rolls back at teardown.
  Join request sessions through savepoints so normal commits and rollbacks
  remain inside that transaction. Release the factory's setup savepoint
  before sending a request so a rejected request cannot roll back setup rows.
- For real commits, concurrent writers or separate sessions, use a disposable
  database. Commit factory rows before dispatch and use independent request
  sessions. Use a separate empty database to exercise migrations or first
  installation.
- Use real PostgreSQL and test S3 when testing their behavior. Delete only
  test-owned objects.

## HTTP and faults

Use `httpx.AsyncClient` with `ASGITransport` against the actual app. Override
the DB dependency for rollback tests and use normal request sessions for
real commits. Enter the lifespan explicitly for startup or shutdown tests.
Use a disposable server with bounded waits for real streaming or disconnects.

Inject a deterministic clock for expiry tests. Introduce faults such as a
lost S3 response at the adapter boundary and make them explicit in the test.
