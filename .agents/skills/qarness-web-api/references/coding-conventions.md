# Coding Conventions

Use these conventions for Python in `backend/` and `tools/author_mcp/`.
Keep one term per domain object across files, models, schemas, and routes.
Name files after the responsibility they own.

## Boundaries and public APIs

- Keep each service module focused on one use case or related group. Use
  one service class and a module-level `<name>_service` instance for
  callers. Public operations are methods. Keep private helpers local and
  pure policies in `domain/`.
- Keep model-specific CRUD together and expose it through a `<name>_dao`
  instance. A query belongs to the DAO of the model or projection it
  returns. A coordinated read within one feature may have its own DAO when
  it has no primary model. Use clear operation names such as `get`,
  `get_by_*`, `create`, `update`, and `delete`.
- Treat routes, request and response types, error codes and author tool
  names as public contracts. Update the affected callers, contract,
  generated artifacts and tests together.

## Types and async work

- Annotate public functions and meaningful internal boundaries, using
  concrete types, `X | None`, and `Annotated` for FastAPI metadata.
  Keep annotations that FastAPI introspects available at runtime.
  Type-only imports follow the same architecture rules as runtime imports.
- Await asynchronous database and network I/O. Run blocking adapters outside
  the event loop. Preserve transaction ownership at the boundary that
  opens the session.
- Supply the clock to pure policy via the caller. Use timezone-aware UTC for
  stored timestamps and monotonic time for elapsed durations.

## Comments and formatting

Use English comments and docstrings for Python. Explain the reason,
invariant, side effect or failure behavior where it would be unclear from
the code. Let Ruff own formatting and import order, and basedpyright check
types. Follow the project configuration once it lands.
