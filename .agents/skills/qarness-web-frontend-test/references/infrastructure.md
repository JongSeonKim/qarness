# Web Test Infrastructure

Read this for Vitest configuration, shared setup, MSW or render helpers.
These conventions apply once the web test project is wired.

## Configuration and render lifecycle

- Use Vitest with jsdom for browser-like component and route tests. Share
  the app's import aliases and type-check the tests. Register jest-dom
  matchers and stub only browser APIs that the test environment lacks.
- Render the app using its actual router over memory history and a new
  QueryClient per test, with retries disabled for deterministic failures.
  For a test that depends on browser-history behavior, use browser history
  and dispose of it afterward. Exercise the same StrictMode behavior as
  the app so effect cleanup and repeated mount are tested.
- Wrap an isolated component in the provider it actually needs. Wait for
  the specific user-visible result or for a controlled request to complete
  before checking that an action or message is absent.

## Mock server lifecycle

Use MSW's Node test server for HTTP. Start it before the suite with
`onUnhandledRequest: 'error'`, register scenario handlers with
`server.use(...)`, reset handlers after every test and close the server
after the suite. Clear captured requests with other per-test state. Answer
with fixed typed payloads, realistic HTTP statuses and the contracted error
body. Keep test-only responses and helpers outside the app bundle.

For SSE use a test stream whose events, gaps and disconnection the
scenario controls. Dispose of listeners and streams between tests. When
using a transport stub, keep it at the network edge so the same client
subscription logic, cursor handling and query updates still execute.

## Targeted stubs

A client-only unit test can stub `fetch` with a typed Vitest mock. Restore
stubbed globals, real timers and local storage after the test. For a delayed
response use a deferred promise controlled by the test. Use Testing Library's
async helpers to observe the result and avoid elapsed-time sleeps.
