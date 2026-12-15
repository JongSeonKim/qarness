---
name: qarness-web-api-test
description: Use when adding or changing qarness-web server or daemon contract tests, pytest markers and fixtures, database isolation, or migration and HTTP test infrastructure.
---

# qarness-web server tests

Use this skill for work in `tests/` and its pytest infrastructure. The
scenario and assertions belong in the test body. Shared fixtures prepare
deterministic state and wire boundaries. Use
[qarness-web-api](../qarness-web-api/SKILL.md) for implementation conventions.

## Conditional references

| Task focus | Read |
| --- | --- |
| Pytest setup, async lifecycle, DB isolation, migrations and HTTP clients | [infrastructure.md](references/infrastructure.md) |

## Server test placement

Prove a rule at the narrowest layer that can demonstrate the behavior.
Organize tests by the feature or shared package they exercise.

| Layer | Location | Use |
| --- | --- | --- |
| Unit | `tests/unit/<feature>/` | Pure policies, transitions, value encoding, and error decisions |
| API | `tests/api/<feature>/` | Public HTTP behavior through FastAPI, including console request gates and failures |
| Integration | `tests/integration/<feature>/` | Services with real PostgreSQL, migration and setup lifecycle, transaction and lock races |
| Contract | `tests/contract/` | Generated daemon bundle and the common vectors for the matching protocol version |

Use the `unit`, `integration`, and `api` pytest markers for their respective
server tests and register markers centrally. The bootstrap sets the actual
collection paths and commands.

## Keep ownership visible

- Keep pytest-managed state in `tests/fixtures/` and imported helpers in
  `tests/support/`. Register fixture modules in `tests/conftest.py`.
  Prevent collection-time imports from reading configuration before test
  settings are in place.
- Use real SQLAlchemy state to prove database behavior. Use a rollback
  fixture for ordinary tests and a disposable database with independent
  committing sessions for concurrent requests, setup and recovery.
- Build distinctive data with feature factory fixtures. With savepoint-based
  tests, release the factory's setup savepoint before sending a request so
  the request's rollback keeps the setup rows intact.
- Control only the external boundary a test needs. Inject a deterministic
  clock for expiry and waiting rules and move it explicitly. Keep stubs for
  failures such as a stalled S3 response visible in the scenario.

## Behavior to prove

- **HTTP contract.** Assert the HTTP status and stable `code`, and check
  `retryable` and the allowed `target` fields when relevant. Assert 401
  for invalid authentication, 403 for missing permission, 404 for a missing
  or out-of-scope resource, and 409 for a state or replay conflict. Show that
  rejected writes preserve the relevant stored state.
- **Scope.** Use both an eligible resource and one in another project that
  otherwise matches the query. Test scoped references inside writes, rights
  revoked before commit, and checks for the current active device generation.
- **Concurrency and replay.** Use real concurrent sessions to prove
  serialization. Arrange the race with barriers or bounded lock waits.
  Exercise repeated input and conflicting input at the actual endpoint
  and inspect persisted effects. Include first setup, evidence registration
  or finalization races when changing those workflows.
- **Console.** Exercise same-origin session behavior, mismatched Origin or
  tab account on protected writes, and SSE cursor recovery when changing
  those boundaries. Use controlled event delivery and verify reauthorization,
  missed events and reconnect where relevant.
- **Daemon.** Run E01/E05 bundle vectors for both acceptance and rejection,
  including header and release compatibility, and the E02 vectors when
  working on the corresponding protocol. Use the same candidate digest in
  both contract suites. The generated bundle is an input to these tests.
- **Migrations.** Prove a clean install, required initialization and
  agreement between the migrated DB and models. For a constraint that
  encodes a business invariant, use one accepted row and one rejected row.

## What to leave out

Avoid checks for mere declarations (field definitions, router registration,
singleton existence), generic library behavior and duplicate scenarios.
Assert the stored result, wire contract or other observable behavior that
would change if the rule broke. A filter needs a row that differs only in the
condition being tested. A guard that precedes another needs input only the
first guard would reject. An accumulation rule needs multiple matches.
For an independently specified allowlist, spell out the expected values
instead of reimporting the production constant.

Before deleting an assertion as redundant, verify that a temporary change
to the behavior it catches fails another retained test. Restore the source
and check the diff. Keep different contexts only when they can fail
independently.

## Author MCP boundary

When 5.2 adds the author wheel, test the installable package independently.
Exercise representative catalog reads and proposal submission through the
MCP SDK and the controller's HTTP API. Include an out-of-scope request and
check that the stdio entry point exposes the author contract's tool list,
uses stdout for protocol messages, and sends diagnostics to stderr. Use a
fresh test controller and synthetic keys. The owning story should determine
the author suite's final location and commands.

## Execution

Run the smallest useful pytest scope first. Expand to the whole server suite
for changes to shared fixtures, schema or request composition. Use
`qarness-web-ci` (test DB 59432 and test S3 59333) for external services.
