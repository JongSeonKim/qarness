// 격자와 표의 도움말이다. 칸마다 두지 않고 하나를 옮겨 쓴다. Esc를 가로채지 않아 상세가 한 번에 닫힌다.
import { type FocusEvent, type KeyboardEvent, type PointerEvent, useCallback, useRef } from 'react'

import { type Layer, type Point, TipLayer } from './tip-layer'

const anchorOf = (target: EventTarget) => (target as Element).closest<HTMLElement>('[data-tip]')

/** `data-tip`을 가진 요소의 도움말이다. `data-tip-truncated`는 말줄임됐을 때만 띄운다. */
export function useTip() {
  const layer = useRef<Layer>(null)
  const hide = useCallback(() => layer.current?.hide(), [])
  const enter = (target: EventTarget, pointer?: Point) => {
    const anchor = anchorOf(target)
    if (anchor) layer.current?.show(anchor, pointer)
  }
  const handlers = {
    onFocus: (event: FocusEvent) => enter(event.target),
    onBlur: hide,
    // 눌러 상세를 열면 포인터가 그대로여서 여기서 닫는다.
    onClick: hide,
    onKeyDown: (event: KeyboardEvent) => {
      if (event.key === 'Escape') hide()
    },
    onPointerOver: (event: PointerEvent) => enter(event.target, { x: event.clientX, y: event.clientY }),
    onPointerOut: (event: PointerEvent) => {
      // 같은 요소 안에서 옮긴 것은 나간 것이 아니다.
      if (anchorOf(event.target)?.contains(event.relatedTarget as Node | null)) return
      hide()
    },
  }
  return { handlers, hide, node: <TipLayer ref={layer} /> }
}
