---
name: qarness-web-frontend
description: Use when building or changing the qarness-web React console, including screens, routes, shared controls, styling, the console API client, and SSE updates.
---

# Scope

Use this skill for work under `frontend/`. For server-side console
work see [qarness-web-api](../qarness-web-api/SKILL.md) and its
[console reference](../qarness-web-api/references/web.md). For screen tests
use [qarness-web-frontend-test](../qarness-web-frontend-test/SKILL.md).

In the planning repository `qarness` (`~/VscodeProjects/qarness`), start at
`Project/initiative-qarness-web-daemon/ux-system-qarness-web-daemon/`.
`DESIGN.md` owns visual rules, tokens and components. `EXPERIENCE.md`
owns screen structure, state, actions and wording. Read the owning epic and
story contracts for the behavior being implemented. Use these documents as
the source of truth for new screens. Raise a missing rule or string with the owner.

The data contract comes from the backend console OpenAPI. Generate TypeScript
types with openapi-typescript before building a consumer. If the screen needs
a new field, endpoint, or state, change the owning contract and server
schema first.

## Conditional references

| Task focus | Read |
| --- | --- |
| Console client, error mapping, project selection, writes or live data | [api-boundary.md](references/api-boundary.md) |
| Styling, shared controls, dialogs, accessibility, Markdown or copy | [ui.md](references/ui.md) |

## Layers

Dependencies run from `routes/` and `app/` to `features/` to `domain/`
to `ui/`. Features do not import one another. The `api/` boundary is
available to data consumers and does not depend on screen layers.

| Folder under `frontend/src/` | Owns |
| --- | --- |
| `api/` | Console HTTP and SSE clients, generated API types, typed errors and request scoping |
| `ui/` | Domain-free shared controls, dialogs, Markdown and feedback |
| `domain/` | Shared status labels and tones, formatting, typed links and reusable domain-aware UI |
| `features/<group>/` | Feature pages, components, pure presentation rules, query options and mutations |
| `routes/` | File routes, typed search validation, loaders and page binding |
| `app/` | Router, query client, shell, session/project lifecycle and route fallbacks |
| `test/` | Test setup, fixed responses, network handlers and render helpers |

## Core rules

- Centralize a feature's query options and mutations, conventionally in
  `queries.ts`. Use the same options in the route loader and page. Keep
  scoped keys tied to the account and project or the current device scope
  as appropriate. Use typed route parameters, links and validated search.
  Put filters and tabs in search when reload or sharing should preserve them.
- A screen region draws from one coherent response. The server owns business
  decisions, filtering of server lists, counts, eligibility and state.
  Keep purely presentational rules local to the feature or share them in
  `domain/` when more than one feature needs them.
- Use SSE for changes and authenticated HTTP for writes. Keep selections
  and write requests bound to what the person is viewing. Revalidate kept
  selections against new results before sending. Honor the server's
  rejection and keep the person's draft when the current session and scope
  allow it.
- Keep reusable constants and hooks separate from component-only exports
  so fast refresh works. Use domain terms consistently. Use Korean UI copy
  and frontend comments. Briefly document an exported contract when its
  name does not explain it.

## Loading, errors, and empty states

Provide the app frame and a route-level loading state for an initial read,
and an error state with retry if it fails. Keep an already rendered page
visible when refresh fails and show the connection state and last confirmed
time where specified. Show rejected writes and field errors alongside the
affected controls, keeping the draft. Use the specified empty state and
next action. Handle unknown routes within the shell. Treat the connection
loss and write blocking rules in `EXPERIENCE.md` as part of the screen contract.

## Tooling and completion

Use pnpm, Vite, strict TypeScript, TanStack Router and TanStack Query. Use
Prettier and ESLint for formatting and imports. Regenerate the router's
route tree from file routes. Treat generated route and API files as tooling
output. Scope necessary lint exceptions and explain their reason.

Regenerate types with `pnpm gen:api` and verify with `pnpm check:api` once
those scripts are wired. Run the relevant web checks and tests, including
fixtures for rejected writes and reconnect behavior where changed. The
bootstrap will define the full check command and hooks.
