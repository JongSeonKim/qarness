# Styling, Interaction and Copy

Use the planning `DESIGN.md` for tokens, components and responsive layout,
and `EXPERIENCE.md` for actions, focus and input protection, including
confirmation dialogs, and for Korean wording.

- Define shared color, type, spacing and radius tokens in Tailwind. Keep
  one-off dimensions local and reserve runtime styles for data-driven values.
- At 320px and on both sides of each changed breakpoint, try long unbroken
  names and URLs. Check for clipping and compare `scrollWidth` with
  `clientWidth` on the card, main region and page. Keep horizontal scrolling
  inside designated areas such as table wrappers.
- Map localized state labels and tones once in `domain/`. Show state in
  text as well as color and apply the design's reduced-motion rules.
- Use shared Radix-based controls for interactive primitives. Follow the UX
  rules for confirmation layers and disable submission as closing starts.
- Preserve focus during temporary locks with `aria-disabled` on buttons and
  `readOnly` on text inputs. Use a ref to block a second click before React
  renders the locked state. Restore focus only if the removed region held it.
  Delay the response and check the exact target with and without tabbing away.
- Render Agent Markdown through the shared component with raw HTML
  disabled. Render other Agent text as plain text.
