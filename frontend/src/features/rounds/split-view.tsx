// 머리 아래 남은 높이를 채우는 분할 화면이다. 목록과 상세는 분리선을 사이에 두고 따로 스크롤한다.
// 폭이 좁거나 전체 화면이면 상세가 목록을 덮고, 덮인 목록에는 초점이 들어가지 않는다.
// 높이가 모자라면 작업 영역이 최소 높이를 지키고 본문이 함께 스크롤된다.
import { type ReactNode, useLayoutEffect, useRef, useState } from 'react'

const coverBelow = 900
const listMinimum = 440
const detailMinimum = 420
const detailDefault = 560
const handleWidth = 8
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
  onCovering,
  onNarrow,
}: {
  user: string
  full: boolean
  /** 분리선과 같은 렌더에서 목록의 분할 배치를 정한다. */
  list: (split: boolean) => ReactNode
  /** 상세를 열지 않았으면 없다. */
  detail: ReactNode
  /** 상세가 목록을 덮는지가 바뀔 때 알린다. 덮인 목록의 안내는 상세가 보인다. */
  onCovering: (covering: boolean) => void
  /** 폭이 좁아 상세가 목록을 덮는지가 바뀔 때 알린다. */
  onNarrow: (narrow: boolean) => void
}) {
  const area = useRef<HTMLDivElement>(null)
  const [areaWidth, setAreaWidth] = useState(0)
  const [width, setWidth] = useState(() => storedWidth(user))

  useLayoutEffect(() => {
    const node = area.current!
    const measure = () => setAreaWidth(node.clientWidth)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    return () => observer.disconnect()
  }, [])

  const open = !!detail
  // 폭을 재기 전(0)에는 나누어 보기다.
  const narrow = open && areaWidth > 0 && areaWidth < coverBelow
  const covering = open && (full || narrow)
  const split = open && !covering
  useLayoutEffect(() => {
    onCovering(covering)
    onNarrow(narrow)
  }, [covering, narrow, onCovering, onNarrow])
  const maximum = areaWidth > 0 ? Math.max(detailMinimum, areaWidth - listMinimum - handleWidth) : detailDefault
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
    // 안쪽을 겹쳐 놓아 긴 목록이 작업 영역의 높이를 늘리지 않는다.
    <div ref={area} className="relative min-h-90 min-w-0 flex-1">
      <div className="absolute inset-0 flex">
        <div className={`flex min-w-0 flex-1 flex-col ${covering ? 'invisible' : ''}`} inert={covering}>
          {list(split)}
        </div>
        {split && (
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="실행 상세 폭"
            aria-valuenow={shown}
            aria-valuemin={detailMinimum}
            aria-valuemax={maximum}
            aria-valuetext={`${shown}px`}
            tabIndex={0}
            className="bg-muted focus-visible:ring-ring/50 flex w-2 shrink-0 cursor-col-resize touch-none items-center justify-center border-x outline-none focus-visible:z-20 focus-visible:ring-3"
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
              if (event.button !== 0) return
              event.preventDefault()
              event.currentTarget.focus()
              event.currentTarget.setPointerCapture(event.pointerId)
            }}
            onPointerMove={(event) => {
              if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
              resize(area.current!.getBoundingClientRect().right - event.clientX - handleWidth / 2)
            }}
          >
            <span className="bg-card ring-border z-10 h-5 w-[11px] shrink-0 rounded-[3px] ring-1" aria-hidden="true" />
          </div>
        )}
        {detail && (
          <section
            aria-label="실행 상세"
            className={`bg-card flex min-w-0 flex-col overflow-y-auto ${covering ? 'absolute inset-0 z-10' : 'shrink-0'}`}
            style={{ width: covering ? undefined : shown }}
          >
            {detail}
          </section>
        )}
      </div>
    </div>
  )
}
