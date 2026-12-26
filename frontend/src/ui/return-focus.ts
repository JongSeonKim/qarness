export const openWindows =
  '[data-slot="dialog-content"][data-state="open"], [data-slot="sheet-content"][data-state="open"]'
const windowTitles = '[data-slot="dialog-title"], [data-slot="sheet-title"]'
const screenTitles = 'main h1:not(.sr-only), main h2[tabindex]'

function takesFocus(node: HTMLElement) {
  node.focus({ preventScroll: true })
  return document.activeElement === node
}

export function returnFocus(before: HTMLElement | null) {
  if (before?.isConnected && takesFocus(before)) return
  const opened = Array.from(document.querySelectorAll(openWindows)).at(-1)
  const titles = opened
    ? opened.querySelectorAll<HTMLElement>(windowTitles)
    : document.querySelectorAll<HTMLElement>(screenTitles)
  for (const title of titles) {
    if (!title.hasAttribute('tabindex')) title.tabIndex = -1
    if (takesFocus(title)) return
  }
}
