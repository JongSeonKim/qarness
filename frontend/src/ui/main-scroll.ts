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

export function revealErrorInMain(field: HTMLElement | null, error: HTMLElement | null) {
  const anchor = error ?? field
  if (!anchor) return
  const scroller = anchor.closest<HTMLElement>(mainScrollSelector)
  if (!scroller) {
    field?.scrollIntoView({ block: 'nearest' })
    return
  }
  const bounds = scroller.getBoundingClientRect()
  const rects = [field, error]
    .filter((element): element is HTMLElement => Boolean(element))
    .map((element) => element.getBoundingClientRect())
  const rangeTop = Math.min(...rects.map((rect) => rect.top))
  const rangeBottom = Math.max(...rects.map((rect) => rect.bottom))
  const top = bounds.top + scrollPaddingTopOf(scroller)
  const bottom = bounds.bottom - 8
  // 입력 칸과 오류가 함께 들어가면 둘 다 온전히 보이게 하고, 너무 길어 함께 들어갈 수 없을 때만 아래쪽을 우선한다.
  if (rangeBottom - rangeTop > bottom - top) {
    const errorRect = error?.getBoundingClientRect()
    const errorVisible = errorRect
      ? errorRect.top >= top && errorRect.bottom <= bottom
      : rangeBottom >= top && rangeBottom <= bottom
    if (!errorVisible) scroller.scrollTop += rangeBottom - bottom
    return
  }
  if (rangeTop < top) scroller.scrollTop -= top - rangeTop
  else if (rangeBottom > bottom) scroller.scrollTop += rangeBottom - bottom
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
