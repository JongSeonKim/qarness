# API and Persistence Guide

Read this for routes, schemas, storage, pagination, SQL and migrations. See
[transaction ownership and locks](architecture.md#transaction-ownership-and-locks)
for session boundaries.

## Routes and versions

Declare version and resource prefixes at router composition boundaries.
Include each router once and keep resource paths relative in route modules.
Use the domain's names for path parameters. Public identifiers and response
shapes come from the owning contract. Python files and internal API names
use `snake_case`. Use UTC and ISO 8601 with an explicit offset for timestamps
and a monotonic clock for elapsed time.

Daemon JSON requests go under `/api/v1/daemon` and send
`X-Qarness-Protocol` and `X-Qarness-Release` on every call. E01 defines device
authentication and request validation. E05 defines the protocol and release
headers, bundle and approved combinations. Apply the exact contract for the
protocol version, including E02 for work messages. Verify release
compatibility at the contract's decision points. The daemon opens its
HTTPS connection and waits for work by long polling.

Use the planning repository's E01 and E05 `contract.yaml` and `contract-tests.yaml` for
wire details. Generate and verify `contracts/daemon/<version>/` from the
tracked contract source copies and tooling. Never hand-edit a generated
bundle or overwrite a published version. The Web OpenAPI covers console,
setup and author interfaces. Daemon compatibility uses the separate published
bundle pinned by immutable ORAS digest.

## Schemas and responses

Share schema defaults where contracts agree. Validate input before it can
fail in the database. Use UUIDs for E05 identifiers, constrain bounded
integers where present, and reject NUL where a value goes into PostgreSQL
TEXT or JSONB. Use strict JSON types where coercion would turn an invalid
input into a different valid action. Generate OpenAPI from the declared
contracts. Keep validation, descriptions and enum constraints visible in
the schema.

Use the response contract for the endpoint and the shared
[error body](errors.md). For idempotent writes, bind replay to the authenticated
actor, scope, and operation as the owning contract specifies. Authorize
before reading a cached result. An allowed replay returns the recorded
result without repeating the effects. Reusing the key with conflicting
input returns 409.

## Project access

Pass the authenticated actor explicitly to services that use scoped data.
Include the project condition in SQL for every project-scoped lookup, list,
lock and reference, including IDs inside a request body. Apply scope and
filters before pagination and use stable ordering with a tie-breaker.
Treat a resource outside the actor's scope like a missing resource.
Authenticate, check operation permission, then check scope and current
business state. Recheck revocable authorization under the appropriate
transaction lock before committing the write. Personal keys cannot exceed
their active owner's scope or their role's allowed operations.

## Evidence and external I/O

Check evidence authorization before reading the upload body and return the
connection before S3 I/O. In a fresh registration transaction, recheck
authorization, project and work ownership, active device and generation
where applicable, and the current state before registering the evidence.
An unregistered object needs cleanup after a definite rejection. Preserve it
when the commit result is unknown until the database outcome can be
reconciled. For downloads, return the connection before opening or streaming
the S3 object. Keep DB connections and locks out of daemon long-poll and SSE
waits as well.

## Models and CRUD

Follow E05's UUID and `timestamptz` schema and keep foreign references within
the same project. Use database constraints for uniqueness, scope and other
persistence invariants the database can enforce. Use the service and locks
for invariants across concurrent writes. Historical revisions and recorded
snapshots stay stable as current catalog rows change. Keep reusable
statements in the owning CRUD and pass its session in from the caller.

## Alembic migrations

Start a new Alembic history in `backend/alembic/`. Use the E05 initial
schema and initialization order. Seed only the specified roles, permissions,
guides and evidence rules idempotently. The first admin is created by setup,
which closes setup and writes audit in the same commit. Users, projects,
SUTs, TCs, old credentials and release approvals are absent from the initial
data.

Generate and review revisions against disposable databases in the test
stack. Review foreign keys, CHECK constraints, indexes, partial predicates
and server defaults explicitly. Keep deployed revisions and identifiers
stable. For deployed schema changes, add an incremental revision and test it
on both a clean install and representative rows a previous version could
store. Where downgrade is supported, verify the reverse mapping and reject
unrepresentable data before changing it. Compare migrated schema with model
metadata. Exact commands and revision filenames belong to the bootstrap
implementation.
