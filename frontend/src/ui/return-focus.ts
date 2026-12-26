export const openWindows =
  '[data-slot="dialog-content"][data-state="open"], [data-slot="sheet-content"][data-state="open"]'
const windowTitles = '[data-slot="dialog-title"], [data-slot="sheet-title"]'
/** 화면 제목이다. 폭이 좁아 상세가 덮으면 상세 제목이 대신한다. */
const screenTitles = 'main h1:not(.sr-only), main h2[tabindex]'

function takesFocus(node: HTMLElement) {
  node.focus({ preventScroll: true })
  return document.activeElement === node
}

/** 들어오기 전 자리로 초점을 돌린다. 그 자리가 없으면 창이나 화면의 보이는 제목에 둔다. */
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
