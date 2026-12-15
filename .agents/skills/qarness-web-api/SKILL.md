---
name: qarness-web-api
description: Use when building or changing the qarness-web FastAPI backend, including feature ownership, console and daemon routes, services, persistence, migrations, and typed errors.
---

# Scope

Use this skill for work under `backend/`. The [repository guide](../../../AGENTS.md)
locates the planning repository's spine and the owning epic and story contracts. Trace
callers and tests as they become available. Resolve contract questions against
the owning ticket before changing a public interface.

## Conditional references

| Task focus | Read |
| --- | --- |
| Feature ownership, pure domain rules, request composition, and lock order | [architecture.md](references/architecture.md) |
| Routes, schemas, daemon protocol, SQL access, and migrations | [api-and-persistence.md](references/api-and-persistence.md) |
| Typed errors and the HTTP failure body | [errors.md](references/errors.md) |
| Console session, static web serving, and SSE | [web.md](references/web.md) |
| Python names, typing, async I/O, and formatting | [coding-conventions.md](references/coding-conventions.md) |

## Server conventions

Keep transport, business policy, persistence, and infrastructure at their
owning boundaries. Keep feature packages under `backend/app/<feature>/` and
add layers as their responsibilities arise. Place pure rules in `domain/`.
Services load the current state, apply those rules, and call their owning CRUD
or another feature's public service.

Give each closed business value set one owner, normally a `StrEnum` in the
owning feature. Use its values in storage constraints, schemas, and policy.
Keep historical migration values local to each revision so an enum edit
cannot change old DDL. Published wire values follow their contracts.

Declare settings centrally in `backend/core/`. Inject configuration at
assembly and pass the pieces a feature needs to it. Keep credentials and
deployment-specific values out of feature code and diagnostic output.

For backend tests use [qarness-web-api-test](../qarness-web-api-test/SKILL.md).
For React use [qarness-web-frontend](../qarness-web-frontend/SKILL.md). The
5.2 `author` MCP wheel is independently installable and uses the controller
over HTTP.

## Completion requirements

- Verify changed behavior and the affected static checks once the project
  tooling is available. Check feature boundaries with Import Linter,
  including type-only imports.
- Follow the [Alembic rules](references/api-and-persistence.md#alembic-migrations)
  for schema changes. Regenerate console OpenAPI types when the console
  contract changes.
- For daemon contract changes, update the owning contract, refresh the source
  copies with provenance, regenerate the bundle, and verify the same
  candidate digest in both repositories' contract suites.
