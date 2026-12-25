# Console API Boundary

## Client and generated types

Use one shared console HTTP client for session handling, parsing and typed
errors. Read the route contract and OpenAPI for credentials, headers and
payloads. Keep credentials and one-time keys out of URLs, persistent storage
and shared caches.

Owning contracts live in the read-only planning repository. When one needs to
change, report it as [AGENTS.md](../../../../AGENTS.md#요구사항) describes.
Once the contract is settled, change the backend schema first, regenerate
`frontend/src/api/schema.gen.ts` with `pnpm --dir frontend gen:api`, and update
callers and fixed test responses. Check in CI that the generated types match
server OpenAPI. Never edit or widen generated types by hand.

Preserve the route's HTTP status and declared OpenAPI error type. Use stable
codes to select the UX state and distinguish transport failures from server
rejections. Use `EXPERIENCE.md` for feedback and draft handling.

## Scope and writes

Key queries by account and project or the applicable device scope. Use the
displayed scope for loaders, reads and writes. Retry a write only for the
same authorized account and original scope. On account change drop the old
subscriptions and cache. Reconcile project access and discard inaccessible
data and drafts. Verify that a 503 after access denial or a missing item
cannot restore cached details or the edit form.

Preserve drafts through transient refetch failures. Even if a newer revision
arrives, verify that saving sends the draft's original revision and handles
the server's conflict response. Send the latest revision only after the user
reviews it and explicitly chooses to overwrite.

Revalidate retained selections against current results before a protected
write. After a successful write, refresh using reads started after success.
A late response may predate the write. Keep actions that depend on stale
state disabled until a qualifying read confirms it. Report follow-up read
failure as a refresh error and preserve the successful write outcome. Clear
sensitive mutation data once consumed.

## Live state

Follow spine AD-6 and E02 `x-stream` for SSE, cursors and resynchronization.
Refresh affected data using reads started after the event. Prevent older
responses from overwriting newer state and track pending changes until the
displayed version catches up. Apply `EXPERIENCE.md` for focus, row ordering,
selections, drafts and disconnect behavior.
