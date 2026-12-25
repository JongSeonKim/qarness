// 격자와 표의 도움말이다. 칸마다 두지 않고 하나를 옮겨 쓴다. Esc를 가로채지 않아 상세가 한 번에 닫힌다.
import {
  type FocusEvent,
  type KeyboardEvent,
  type PointerEvent,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'
import { createPortal } from 'react-dom'

const tipDelay = 500
const edge = 8

const anchorOf = (target: EventTarget) => (target as Element).closest<HTMLElement>('[data-tip]')

/** `data-tip`을 가진 요소의 도움말이다. `data-tip-truncated`는 말줄임됐을 때만 띄운다. */
export function useTip() {
  const [tip, setTip] = useState<{ text: string; x: number; y: number } | null>(null)
  const timer = useRef<number>(undefined)
  const over = useRef<HTMLElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const hide = useCallback(() => {
    window.clearTimeout(timer.current)
    over.current = null
    setTip(null)
  }, [])
  const show = useCallback((anchor: HTMLElement) => {
    if (over.current === anchor) return
    window.clearTimeout(timer.current)
    over.current = anchor
    setTip(null)
    timer.current = window.setTimeout(() => {
      if (!anchor.isConnected) return
      if (anchor.hasAttribute('data-tip-truncated') && anchor.scrollWidth <= anchor.clientWidth) return
      const rect = anchor.getBoundingClientRect()
      setTip({ text: anchor.dataset.tip!, x: rect.left + rect.width / 2, y: rect.top - 4 })
    }, tipDelay)
  }, [])
  // 화면 끝의 칸에서도 도움말이 잘리지 않는다.
  useLayoutEffect(() => {
    const node = box.current
    if (!node || !tip) return
    const half = node.offsetWidth / 2
    node.style.left = `${Math.max(half + edge, Math.min(tip.x, window.innerWidth - half - edge))}px`
  }, [tip])
  // 넘기면 칸에서 떨어지므로 감춘다. 기다리는 도움말은 뜰 때의 자리를 잰다.
  useEffect(() => {
    const scrolled = () => setTip(null)
    window.addEventListener('scroll', scrolled, true)
    return () => {
      window.removeEventListener('scroll', scrolled, true)
      window.clearTimeout(timer.current)
    }
  }, [])

  const enter = (target: EventTarget) => {
    const anchor = anchorOf(target)
    if (anchor) show(anchor)
  }
  const handlers = {
    onFocus: (event: FocusEvent) => enter(event.target),
    onBlur: hide,
    onKeyDown: (event: KeyboardEvent) => {
      if (event.key === 'Escape') hide()
    },
    onPointerOver: (event: PointerEvent) => enter(event.target),
    onPointerOut: (event: PointerEvent) => {
      // 같은 요소 안에서 옮긴 것은 나간 것이 아니다.
      if (anchorOf(event.target)?.contains(event.relatedTarget as Node | null)) return
      hide()
    },
  }
  const node =
    tip &&
    createPortal(
      // 같은 말이 이름이나 상세에 있어 낭독하지 않는다.
      <div
        ref={box}
        aria-hidden="true"
        data-cell-tip=""
        className="bg-foreground text-background pointer-events-none fixed z-50 w-max max-w-xs -translate-x-1/2 -translate-y-full rounded-md px-3 py-1.5 text-xs [overflow-wrap:anywhere]"
        style={{ left: tip.x, top: tip.y }}
      >
        {tip.text}
      </div>,
      document.body,
    )
  return { handlers, hide, node }
}
