# Console API

Read this for the controller side of the web console. For React use
[qarness-web-frontend](../../qarness-web-frontend/SKILL.md).

## Structure

Mount the screen API at `/api/v1/console`. Compose the owning services in a
shared request transaction or read snapshot. Return the data a screen region
needs together, including decisions and counts computed by the owning
feature. Use `camelCase` for console JSON fields and preserve contracted
enum values. Regenerate frontend types from the console OpenAPI with
`gen:api` and verify with `check:api`.

## Request gates

Use a same-origin web session with HttpOnly cookies. Enforce the matching
`Origin` and compare `X-QA-User` with the authenticated account on protected
writes. Follow E05 for setup and authentication flows before a person has a
session. Put shared checks on route dependencies, pass the resolved actor
to the services and recheck revocable permissions at the write boundary.
The project condition belongs in SQL. Use E05's setup and readiness gates
until the first administrator is created.

## SSE

Use one same-origin connection below `/api/v1/console` for changes to the
current project and the user's own device. Events use the
`subject.change` (`대상.변경`) form, such as `round.changed`. An event carries
scope, position, kind, relevant IDs, version and time. Screen data comes from
reads. Store the event with the business change, assign per-scope positions
as the last serialized writes, and wake delivery after commit. A plain
sequence's allocation order does not guarantee commit order.

Initial reads return state and cursors from the same snapshot. Follow E02
and AD-6 for replay, stale cursors, gaps and full resynchronization. Recheck
the session and assignments before delivery. Release DB connections and
locks before waiting on the stream, and disable proxy buffering. Keep
writes on authenticated HTTP endpoints. The UI uses SSE for live updates.

## Serving the screen

Build the static React console into the controller image and serve it from
the controller origin. Route SPA navigations to the built entry point.
Return 404 for missing assets and unknown API paths. Keep setup gating in
front of SPA fallback. Serve untrusted Agent text as data for the client to
render with raw HTML disabled.
