import { type RefObject, useLayoutEffect } from 'react'

export const mainScrollId = 'main'
export const mainScrollSelector = `[data-scroll-restoration-id="${mainScrollId}"]`
export const mainElementSelector = `main${mainScrollSelector}`

export function scrollPaddingTopOf(element: Element | null) {
  const scroller = element?.closest<HTMLElement>(mainScrollSelector)
  if (!scroller) return 0
  const value = Number.parseFloat(window.getComputedStyle(scroller).scrollPaddingTop)
  return Number.isFinite(value) ? value : 0
}

export function revealInMain(element: HTMLElement | null) {
  if (!element) return
  const scroller = element.closest<HTMLElement>(mainScrollSelector)
  if (!scroller) {
    element.scrollIntoView({ block: 'nearest' })
    return
  }
  const bounds = scroller.getBoundingClientRect()
  const rect = element.getBoundingClientRect()
  const top = bounds.top + scrollPaddingTopOf(scroller)
  if (rect.top < top) scroller.scrollTop -= top - rect.top
  else if (rect.bottom > bounds.bottom) scroller.scrollTop += rect.bottom - bounds.bottom
}

export function revealErrorInMain(element: HTMLElement | null) {
  if (!element) return
  const scroller = element.closest<HTMLElement>(mainScrollSelector)
  if (!scroller) {
    element.scrollIntoView({ block: 'nearest' })
    return
  }
  const bounds = scroller.getBoundingClientRect()
  const rect = element.getBoundingClientRect()
  const top = bounds.top + scrollPaddingTopOf(scroller)
  const bottom = bounds.bottom - 8
  if (rect.bottom > bottom) scroller.scrollTop += rect.bottom - bottom
  else if (rect.top < top) scroller.scrollTop -= top - rect.top
}

/**
 * `main` 안에 고정 줄을 두면 그 높이만큼 스크롤 여유를 둔다. 고정 줄이 사라지면 원래 값을 되돌린다.
 */
export function useMainStickyHeading(ref: RefObject<HTMLElement | null>) {
  useLayoutEffect(() => {
    const heading = ref.current
    const scroller = heading?.closest<HTMLElement>(mainScrollSelector)
    if (!heading || !scroller) return
    const previous = scroller.style.scrollPaddingTop
    const update = () => {
      const height = heading.getBoundingClientRect().height
      scroller.style.scrollPaddingTop = height > 0 ? `${Math.ceil(height + 8)}px` : previous
    }
    update()
    const observer = new ResizeObserver(update)
    observer.observe(heading)
    window.addEventListener('resize', update)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', update)
      scroller.style.scrollPaddingTop = previous
    }
  }, [ref])
}
