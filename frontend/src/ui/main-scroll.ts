export const mainScrollId = 'main'
export const mainScrollSelector = `[data-scroll-restoration-id="${mainScrollId}"]`
export const mainElementSelector = `main${mainScrollSelector}`

export function revealInMain(element: HTMLElement | null) {
  if (!element) return
  const scroller = element.closest<HTMLElement>(mainScrollSelector)
  if (!scroller) {
    element.scrollIntoView({ block: 'nearest' })
    return
  }
  const bounds = scroller.getBoundingClientRect()
  const rect = element.getBoundingClientRect()
  if (rect.top < bounds.top) scroller.scrollTop -= bounds.top - rect.top
  else if (rect.bottom > bounds.bottom) scroller.scrollTop += rect.bottom - bounds.bottom
}
