---
name: qarness-web-api-test
description: Use for qarness-web pytest suites, including HTTP, PostgreSQL, and migrations.
---

# qarness-web server tests

Use the [server test infrastructure](references/infrastructure.md) for pytest
setup, fixtures, clients and database isolation.

| Location | Coverage |
| --- | --- |
| `tests/unit/<feature>/` | Pure policies, transitions and value encoding |
| `tests/api/<feature>/` | Public HTTP behavior through FastAPI |
| `tests/integration/<feature>/` | Services with PostgreSQL, migrations, setup and transaction races |

Register and apply the `unit`, `api`, and `integration` markers for their
respective suites.

## Behavior to prove

- For HTTP failures, assert the route contract's status and stable code,
  validate the declared error type, and check persisted effects when a
  request is rejected. Include gate behavior for the affected route.
- For scoped queries and writes, include an otherwise matching row in a
  different project. Use inputs that isolate the condition being tested.
- For concurrency, use independent committing sessions and arrange the race
  with barriers or bounded lock waits. For replay, send repeated and
  conflicting input through the actual endpoint and inspect persisted effects.
- For a new database constraint, exercise both an accepted row and a rejected
  row. Use the [Alembic rules](../qarness-web-api/references/api-and-persistence.md#models-and-alembic-migrations)
  for schema verification.
- For the standalone author MCP wheel, test an independent installation and
  exercise the controller boundary defined by E05 story 5.2.

Run the affected pytest scope and expand to the server suite for changes to
shared fixtures, schemas or request composition.
