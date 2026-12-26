---
name: qarness-web-frontend-test
description: Use for console tests and fixtures with Vitest, Testing Library, MSW, route rendering, or SSE.
---

# qarness-web console tests

Colocate tests in `__tests__/` beside the client, rule, component or page
they exercise. Use the app boundary for account transitions and shared route
behavior. Keep shared test setup and helpers under `frontend/src/test/`.

## Render and network boundaries

- Use jsdom for component and route tests. Check layout, scrolling and native
  event order separately in a real Chromium browser. Reproduce gaps such as
  `focusout` with a null `relatedTarget` during removal or a microtask
  between Space `keyup` and `click`.
- Use the real router with fresh memory history and a new QueryClient per
  route test. Keep the app's retry policy. Shortening `retryDelay` can hide
  extra retries unless you assert the request count after the query settles.
- Match the app's StrictMode behavior.
- Use MSW for HTTP and set `onUnhandledRequest: 'error'`. Use fixed,
  scenario-specific responses typed from generated OpenAPI.
- Control SSE event order, gaps and disconnects at the transport boundary.
  Keep the real subscription and query updates active.

## Tests worth writing

Follow the test rules in [AGENTS.md](../../../AGENTS.md#개발-규칙). Before adding
a test, name the realistic defect that only this test would catch. Add it only
if you can name one. Skip tests that check a mock's configured return value or
exercise the framework or library alone. Extend an existing test when the setup
is the same. For a bug fix, confirm the test fails without the fix.

## Behavior to prove

- Check a protected write's account and project at the request boundary.
  Respond with the route's status, stable code and declared OpenAPI error
  type. Assert the feedback and draft behavior specified by the UX.
- Hold a write or clipboard promise across an account switch, a reopened
  dialog or a newer result. Resolve or reject it last and verify the current
  screen's data and feedback still belong to the current action.
- For live data, control the order of events and in-flight reads to cover
  stale responses, scope changes and reconnect as applicable. Use E02 for
  stream behavior and `EXPERIENCE.md` for visible state and write blocking.
- When changing Agent text rendering, verify the [Markdown safety rule](../qarness-web-frontend/references/ui.md).

Write observable behavior in Korean test names.
