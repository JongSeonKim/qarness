import { type FocusEvent, type RefObject, useLayoutEffect, useRef } from 'react'

// 권한이 바뀌어 칸이 잠기면 초점이 문서로 빠질 수 있어 직전에 초점을 둔 요소를 기억한다.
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
