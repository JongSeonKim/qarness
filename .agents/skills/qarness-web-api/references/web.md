# Console API

Compose owning services in a shared request transaction or read snapshot.
Use shared route dependencies for session and protected-write checks, and
follow the owning route contract for authentication and authorization.
See [project scope](api-and-persistence.md#project-scope-and-evidence) for SQL
and write-time checks.

## SSE

Follow spine AD-6 and E02's `x-stream` for the SSE event kinds
`change`, `heartbeat`, and `reset`, and for payload `type` values. Use E02's
stream contract for cursors, authorization, replay and resynchronization.

Commit the event with the business change. Allocate scope positions as the
last serialized writes and wake delivery after commit. A database sequence
alone cannot establish commit order. Disable proxy buffering and follow
the [transaction rules](architecture.md#transaction-ownership-and-locks).

## Serving the console

Build the static console into the controller image and serve it from the
controller origin. Keep static asset handling separate from SPA navigation.
Apply E05 `x-setup-gate` before SPA fallback and ordinary API routing.

The registrar serves only build assets under `/assets/` and the two public
favicons. Add SPA navigation at the setup-aware composition boundary.
