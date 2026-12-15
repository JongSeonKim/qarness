---
name: qarness-web-frontend-test
description: Use when adding or changing qarness-web console tests with Vitest, Testing Library, and MSW, including fixtures, route flows, writes, and SSE recovery.
---

# qarness-web console tests

Use this skill for tests under `frontend/src/`, the web test configuration,
and shared responses. For implementation see
[qarness-web-frontend](../qarness-web-frontend/SKILL.md). For backend
behavior use [qarness-web-api-test](../qarness-web-api-test/SKILL.md).

## Conditional references

| Task focus | Read |
| --- | --- |
| Vitest setup, network lifecycle, fixed responses and route rendering | [infrastructure.md](references/infrastructure.md) |

## Choose the layer and placement

Put tests in `__tests__/` next to what they cover. Choose the narrowest layer
that proves the behavior.

| Layer | Location | Use |
| --- | --- | --- |
| Rule | `features/<group>/__tests__/` or `domain/__tests__/` | Presentation rules, status mapping and formatting |
| Client | `api/__tests__/` | Wire requests, scoped errors and stream parsing |
| Component | `features/<group>/__tests__/` or `ui/__tests__/` | Interaction or accessibility behavior a component owns |
| Page or route | `features/<group>/__tests__/` | Behavior over a realistic response, writes, and draft handling |
| App | `app/__tests__/` | Shared route fallbacks, project/account switching and live resync |

## Keep the boundary real

Use MSW for network behavior in page and component tests. Keep fixed responses
typed from generated OpenAPI. Clone the scenario data and define writes,
rejections or later reads in the scenario that needs them. Keep calculations
for counts, filtering, eligibility and state out of the handlers. Test
request-dependent server behavior at the backend API.

Exercise the real router and query client. Use a fresh cache and history for
each route test. Keep hooks, feature query options and application wiring
active. Use a controllable stream or replace only the stream transport in
a test that needs precise event order. Hold responses explicitly to prove
the UI handles old in-flight reads, and release them at the point the
scenario specifies.

## Query the screen as a person does

- Find controls by role and accessible name, then use labels or visible text.
  Use `within` for a panel, dialog or row.
- Drive controls with `userEvent`. Wait for changes with `findBy…` or
  `waitFor`. Fake only the timers the scenario needs and restore them.
- Assert observable behavior, including request bodies where relevant.
  Avoid snapshots of markup and assertions on internal wiring or class
  names unless the style itself is the user-visible rule being tested.

## Behavior to prove

- For a state requiring action, show the right state and enable or withhold
  the relevant action. Test an important local guard by proving that the
  request is never sent for its invalid input.
- For a protected write, assert the intended account and project through the
  request boundary. Answer a rejected write with the real HTTP status and
  `{code, reason, retryable, target?}` shape. Check the specified feedback
  and preserved input.
- For live data, exercise an event invalidating the right scope, an older
  response arriving late, or a disconnect and resync. Check duplicate or
  gap recovery when that rule changes. Assert the visible last-confirmed
  state, write blocking until resynchronized, and kept drafts in relevant
  scenarios.
- Render Agent-written Markdown without raw HTML. Instruction text shown to
  a person carries safe identifiers and no credentials.

Avoid tests for generated declarations, fixture variants, React Query,
Radix, or MSW internals. Cover each presentation rule once and let the page
test check the behavior it adds. For an assertion suspected to be
redundant, change the behavior temporarily and check that another retained
test fails. Restore the source and verify its diff.

## Naming and execution

Use `describe` for the screen area or rule, and `it` for observable
behavior in Korean. Import test APIs from `vitest` explicitly. Apply the app's
type and lint checks to tests. Run the smallest useful Vitest scope from
`frontend/` first, then the full web checks for shared behavior or test
infrastructure changes.
