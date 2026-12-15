# The Console API Boundary

Read this when changing the console client, queries or live screen state.

## Shape of a call

Use a shared client for HTTP under `/api/v1/console`. Put response parsing,
typed errors and shared session handling at this boundary. Use same-origin
requests with the HttpOnly web session cookie. Protected writes send the tab's
authenticated account as `X-QA-User`, and the server validates that header
and the browser's `Origin`. Keep credentials and one-time key material out
of URLs, persistent storage and shared caches.

Use the server's generated OpenAPI types. Console JSON fields are
`camelCase`. Read timestamp and enum values from the contract and map
them to display units and labels at the screen boundary. Update the backend
schema first, then regenerate types and adjust callers and fixed test
responses. Never widen generated types by hand.

## Errors

Return an API error that preserves HTTP status and the safe structured fields
`code`, `reason`, `retryable`, and optional `target`. Keep client transport
failures distinguishable from server rejections. Match stable codes and use
the UX copy for the state. Leave the draft in place for recoverable write
rejections and show any safe field detail by the relevant control.

Handle authentication failures through shared session handling. Treat 403 as
missing operation permission, 404 as missing or out of scope, and 409 as a
state or idempotency conflict. On scope changes reconcile against the
server's accessible projects before loading or mutating. Drop inaccessible
scope data and drafts.

## Project selection and writes

Keep the displayed account and project in the query scope and use the same
project for the loader, page reads, and writes. Project navigation loads the
new scope under its own keys. An authentication retry must keep the write's
original scope and may proceed only for the same authorized account. Drop
the previous account's subscriptions and caches on account change.

Use the server as the authority for committed writes. Refresh affected
queries with reads started after success, and recheck current state when a
conflict requires it. A response's arrival time cannot prove its request
started after the change. Keep an action that still shows stale state
disabled until a qualifying read confirms the new state. Treat follow-up
read failure as a refresh error so it cannot turn a committed write into an
apparent write failure. Clear sensitive mutation data as soon as it is
consumed.

## Live updates and resynchronization

Use one same-origin SSE connection for changes to the current project and
the signed-in person's device. Follow AD-6 and E02 for the cursors. Events
such as `run.changed` trigger fresh queries. Keep rendered state in query
results and preserve edits. Start affected reads after the event, and prevent
older responses from overwriting a newer version. Continue tracking changes
until the displayed version catches up. While an input or select has focus
or a confirmation is open, update values in place and defer row reordering.
Retain selected TCs when a live change makes them ineligible and explain
the block in the selection bar.

On reconnect buffer events, reread the open screen, and apply only events
after the new snapshot's cursor. Ignore duplicates and resync on a gap, an
expired replay cursor or a project change. On connection error, missing
signal or tab return, follow the UX's last-confirmed state and block writes
until resynchronization. Distinguish an offline daemon from a lost browser
stream. If just the daemon is offline and the web session and stream are
healthy, the server can still accept a pending stop according to E02. Do
not add periodic browser polling for live updates.
