// 목록 오른쪽에 상세를 여는 분할 화면이다. 목록은 화면의 스크롤을 그대로 쓰고 상세만 따로 스크롤한다.
// 폭이 좁거나 전체 화면이면 상세가 목록을 덮고, 덮인 목록에는 초점이 들어가지 않는다.
import { type ReactNode, type RefObject, useLayoutEffect, useRef, useState } from 'react'

import { mainScrollSelector } from '@/ui/main-scroll'

const coverBelow = 900
const listMinimum = 440
const detailMinimum = 420
const detailDefault = 560
const step = 16

const widthKey = (user: string) => `qarness.run-panel-width.${user}`

function storedWidth(user: string) {
  try {
    return Number(localStorage.getItem(widthKey(user))) || detailDefault
  } catch {
    return detailDefault
  }
}

export function SplitView({
  user,
  full,
  list,
  detail,
  coveringRef,
}: {
  user: string
  full: boolean
  list: ReactNode
  /** 상세를 열지 않았으면 없다. */
  detail: ReactNode
  /** 상세가 목록을 덮었는지를 접수 뒤의 초점 처리가 읽는다. */
  coveringRef: RefObject<boolean>
}) {
  const area = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState<{ width: number; height?: number }>({ width: 0 })
  const [width, setWidth] = useState(() => storedWidth(user))

  useLayoutEffect(() => {
    const node = area.current!
    const scroller = node.closest<HTMLElement>(mainScrollSelector)
    const measure = () => {
      const style = scroller && window.getComputedStyle(scroller)
      const inner = scroller && scroller.clientHeight - parseFloat(style!.paddingTop) - parseFloat(style!.paddingBottom)
      setSize({ width: node.clientWidth, height: inner && inner > 0 ? inner : undefined })
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    if (scroller) observer.observe(scroller)
    return () => observer.disconnect()
  }, [])

  const open = !!detail
  // 폭을 재기 전(0)에는 나누어 보기다.
  const covering = open && (full || (size.width > 0 && size.width < coverBelow))
  useLayoutEffect(() => {
    coveringRef.current = covering
  }, [covering, coveringRef])
  const maximum = size.width > 0 ? Math.max(detailMinimum, size.width - listMinimum) : detailDefault
  const shown = Math.min(Math.max(width, detailMinimum), maximum)

  function resize(next: number) {
    const value = Math.round(Math.min(Math.max(next, detailMinimum), maximum))
    setWidth(value)
    try {
      localStorage.setItem(widthKey(user), String(value))
    } catch {
      // 저장할 수 없으면 이번 화면에서만 쓴다.
    }
  }

  return (
    <div ref={area} className={covering ? 'grid min-w-0' : 'flex min-w-0 items-start'}>
      <div className={covering ? 'invisible min-w-0 [grid-area:1/1]' : 'min-w-0 flex-1'} inert={covering}>
        {list}
      </div>
      {open && !covering && (
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="실행 상세 폭"
          aria-valuenow={shown}
          aria-valuemin={detailMinimum}
          aria-valuemax={maximum}
          aria-valuetext={`${shown}px`}
          tabIndex={0}
          className="group focus-visible:ring-ring/50 flex w-4 shrink-0 cursor-col-resize touch-none justify-center self-stretch rounded-sm outline-none focus-visible:ring-3"
          onKeyDown={(event) => {
            const next = {
              ArrowLeft: shown + step,
              ArrowRight: shown - step,
              Home: maximum,
              End: detailMinimum,
            }[event.key]
            if (next === undefined) return
            event.preventDefault()
            resize(next)
          }}
          onPointerDown={(event) => {
            event.preventDefault()
            event.currentTarget.focus()
            event.currentTarget.setPointerCapture(event.pointerId)
          }}
          onPointerMove={(event) => {
            if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
            resize(area.current!.getBoundingClientRect().right - event.clientX - 8)
          }}
        >
          <span className="bg-border group-hover:bg-muted-foreground w-px" aria-hidden="true" />
        </div>
      )}
      {detail && (
        <section
          aria-label="실행 상세"
          className={`bg-card sticky top-0 flex min-w-0 flex-col self-start overflow-y-auto rounded-[14px] border ${covering ? 'z-10 [grid-area:1/1]' : 'shrink-0'}`}
          style={{ width: covering ? undefined : shown, maxHeight: size.height }}
        >
          {detail}
        </section>
      )}
    </div>
  )
}
