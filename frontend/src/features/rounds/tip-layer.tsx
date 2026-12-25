// 격자와 표의 도움말 하나를 그린다. 뜨고 닫힐 때 격자와 표를 다시 그리지 않게 상태를 여기에 둔다.
import { type Ref, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

const tipDelay = 500
const edge = 8

export interface Point {
  x: number
  y: number
}

export interface Layer {
  /** `pointer`는 마우스를 올린 자리다. 초점으로 띄울 때는 없다. */
  show: (anchor: HTMLElement, pointer?: Point) => void
  hide: () => void
}

/** 요소의 가운데 위에 두되 화면 끝에서도 잘리지 않게 한다. */
function place(node: HTMLElement, anchor: HTMLElement) {
  const rect = anchor.getBoundingClientRect()
  const half = node.offsetWidth / 2
  const center = rect.left + rect.width / 2
  node.style.left = `${Math.max(half + edge, Math.min(center, window.innerWidth - half - edge))}px`
  node.style.top = `${rect.top - 4}px`
}

/** 기다린 사이 넘겨졌으면 마우스 아래에 없거나 고정한 열·머리에 가렸다. */
function reachable(anchor: HTMLElement, pointer?: Point) {
  if (!anchor.isConnected) return false
  if (anchor.hasAttribute('data-tip-truncated') && anchor.scrollWidth <= anchor.clientWidth) return false
  const rect = anchor.getBoundingClientRect()
  const { x, y } = pointer ?? { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 }
  // jsdom에는 화면 배치가 없어 `elementFromPoint`도 없다.
  const hit = document.elementFromPoint?.(x, y)
  return hit === undefined || anchor.contains(hit)
}

export function TipLayer({ ref }: { ref: Ref<Layer> }) {
  const [tip, setTip] = useState<HTMLElement | null>(null)
  const timer = useRef<number>(undefined)
  const over = useRef<HTMLElement>(null)
  const box = useRef<HTMLDivElement>(null)

  useImperativeHandle(ref, () => ({
    show(anchor, pointer) {
      if (over.current === anchor) return
      window.clearTimeout(timer.current)
      over.current = anchor
      setTip(null)
      timer.current = window.setTimeout(() => {
        if (reachable(anchor, pointer)) setTip(anchor)
      }, tipDelay)
    },
    hide() {
      window.clearTimeout(timer.current)
      over.current = null
      setTip(null)
    },
  }))

  // 격자와 표를 다시 그릴 때마다 함께 그려져, 사라지거나 바뀐 기준 요소를 따라간다.
  useLayoutEffect(() => {
    const node = box.current
    if (!node || !tip) return
    const text = tip.isConnected ? tip.dataset.tip : undefined
    node.hidden = text === undefined
    if (text === undefined) return
    node.textContent = text
    place(node, tip)
  })
  // 넘기면 칸에서 떨어지므로 감춘다. 기다리는 도움말은 뜰 때의 자리를 잰다.
  useEffect(() => {
    const scrolled = () => setTip(null)
    window.addEventListener('scroll', scrolled, true)
    return () => {
      window.removeEventListener('scroll', scrolled, true)
      window.clearTimeout(timer.current)
    }
  }, [])

  return (
    tip &&
    createPortal(
      // 같은 말이 이름이나 상세에 있어 낭독하지 않는다.
      <div
        ref={box}
        aria-hidden="true"
        data-cell-tip=""
        className="bg-foreground text-background pointer-events-none fixed z-50 w-max max-w-xs -translate-x-1/2 -translate-y-full rounded-md px-3 py-1.5 text-xs [overflow-wrap:anywhere]"
      />,
      document.body,
    )
  )
}
