# Styling, Primitives, and Copy

Read this when building or restyling a screen. Use `DESIGN.md`
and `EXPERIENCE.md` in the planning repository's initiative UX folder for visual and behavior rules.

## Tailwind

- Use Tailwind CSS v4 with shared tokens for color, type, spacing, radius,
  and status tones. Add a token only where the design calls for one. Keep
  one-off layout dimensions local, and use runtime styles only for values
  computed from data.
- Design at 1280px and keep the specified layout usable down to 640px.
  Allow horizontal scrolling inside the table or grid wrapper. Keep
  controls reachable and use the documented narrow layout for each panel.
- Use shared labels and status styles in `domain/`. Convey state in text as
  well as color. Honor reduced motion for change highlights, and show
  stopped live data with the last-confirmed time.

## Primitives

- Reuse `ui/` controls for buttons, badges, forms, dialogs, tables, Markdown,
  and feedback. Keep a screen-specific component in its feature. Move a
  shared component to `domain/` when it carries domain meaning and to
  `ui/` when it is generic.
- Use Radix for keyboard and focus behavior of interactive primitives such
  as dialogs, tabs and radio groups. Keep dialogs within the viewport
  with internal scrolling. Use the single confirmation layer specified for
  the action, return focus to the opening control and disable submission as
  soon as closing starts. Keep focus in the active dialog.
- Give icon-only controls accessible names and repeated row actions names
  that identify their targets. Use a real link for navigation. Expose the
  reason for a disabled action next to it and associate it with
  `aria-describedby` where specified.
- Guard unsaved input when navigation would lose it. Keep unrelated
  refreshes from clearing drafts or remounting a scrollable list. Scroll
  a changed selection only as far as necessary.

## Untrusted text

Render Agent Markdown through the shared Markdown component with raw HTML
disabled. Render other Agent text as text. Keep credential material out
of instruction text, rendered output and evidence or proposal submissions.

## Copy

Use the specified Korean wording. Keep sentences in the `-습니다` style
where the UX calls for it, and use short labels for controls and badges.
Use 실행 Agent, 검토 Agent, and 작성 Agent for the three roles. Use 워커 only
for daemon settings and slots. Map stored states to localized labels in
one place. Keep visible guidance focused on what a person can do next.
