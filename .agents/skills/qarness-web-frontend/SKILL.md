---
name: qarness-web-frontend
description: Use for React console screens, shared UI, routes, query state, OpenAPI client changes, and SSE.
---

# qarness-web frontend

Use the planning UX and owning contracts listed in [AGENTS.md](../../../AGENTS.md).
`EXPERIENCE.md` covers screen states, copy and actions, including loading,
errors, empty states and connection loss.

| Task | Read |
| --- | --- |
| Console client, scoped queries, writes or live state | [API boundary](references/api-boundary.md) |
| Styling, controls, interaction or Agent text | [UI guide](references/ui.md) |
| Console tests | [qarness-web-frontend-test](../qarness-web-frontend-test/SKILL.md) |

## Layers

Dependencies flow from `routes/` and `app/` to `features/` to `domain/` to
`ui/`. Keep features independent. The shared `api/` boundary has no screen
dependencies.

| Folder under `frontend/src/` | Owns |
| --- | --- |
| `api/` | HTTP and SSE clients, generated OpenAPI types and typed errors |
| `ui/` | Domain-free controls, dialogs, Markdown and feedback |
| `domain/` | Shared status labels, formatting and domain-aware components |
| `features/<group>/` | Feature pages, components, presentation rules and data options |
| `routes/` | File routes, typed search validation, loaders and page binding |
| `app/` | Router, query client, shell, session and route fallbacks |
| `test/` | Shared render helpers, test setup, responses and handlers |

Loaders and pages share the feature's query options. Keep filters and tabs
in validated search when reload or sharing should preserve them. Regenerate
the route tree from file routes.

Keep each screen region coherent with a server response. Use server results
for filtering, counts, eligibility and business state. Put presentation rules
in the feature and promote them to `domain/` when multiple features need them.
When you leave a frontend comment, write it in Korean.
