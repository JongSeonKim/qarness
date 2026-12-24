import { type FocusEvent, type RefObject, useLayoutEffect, useRef } from 'react'

/**
 * 확정이나 권한 회수로 초점을 둔 칸이 사라지거나 잠기면 `fallback`으로 옮긴다.
 * 돌려주는 처리기는 그 칸들을 감싼 요소에 단다.
 */
export function useLockFocus(lock: string, fallback: RefObject<HTMLElement | null>) {
  const focused = useRef<Element>(null)
  useLayoutEffect(() => {
    const last = focused.current
    if (!last || (last.isConnected && !last.matches(':disabled'))) return
    if (document.activeElement === last || document.activeElement === document.body) fallback.current?.focus()
  }, [lock, fallback])
  return {
    onFocus: (event: FocusEvent) => {
      focused.current = event.target
    },
    onBlur: () => {
      focused.current = null
    },
  }
}
