# Styling, Interaction and Copy

Use the planning `DESIGN.md` for tokens, components and responsive layout,
and `EXPERIENCE.md` for actions, focus and input protection, including
confirmation dialogs, and for Korean wording.

- Define shared color, type, spacing and radius tokens in Tailwind. Keep
  one-off dimensions local and reserve runtime styles for data-driven values.
- Map localized state labels and tones once in `domain/`. Show state in
  text as well as color and apply the design's reduced-motion rules.
- Use shared Radix-based controls for interactive primitives. Follow the UX
  rules for confirmation layers and disable submission as closing starts.
- Render Agent Markdown through the shared component with raw HTML
  disabled. Render other Agent text as plain text.
