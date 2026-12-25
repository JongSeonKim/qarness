// S6의 격자다. 행은 TC, 열은 시도 번호다. 칸을 누르면 그 시도의 상세를 연다.
// TC가 많아도 화살표 이동과 갱신이 가볍게, 바뀐 행만 다시 그린다.
import { useRouter } from '@tanstack/react-router'
import {
  type FocusEvent,
  type KeyboardEvent,
  memo,
  type MouseEvent,
  type RefObject,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'
import { createPortal } from 'react-dom'

import type { Attempt, RoundViewCase } from '@/api/schema.gen'
import { flashChange, useLive } from '@/domain/live-context'
import { Checkbox } from '@/ui/checkbox'
import { EmptyValue } from '@/ui/empty-value'
import { toggleOnEnter } from '@/ui/toggle-on-enter'

import { CellIcon } from './cell-face'
import { cellSelector, cellShapes, cellState, focusCell, missingLabel } from './grid-cell'
import { roundLink } from './run-route'
import { latestAttempt } from './run-rules'
import { toggle } from './search'
import { SelectAll } from './select-all'

/** 칸 한 곳이다. `col`은 시도 번호이며 시도가 없는 TC의 「미실행」 칸은 1이다. */
interface Position {
  tcId: string
  col: number
}

const columnsOf = (tc: RoundViewCase) => (tc.attempts.length ? tc.attempts.map((item) => item.attemptNo) : [1])

/** 화살표가 옮길 칸이다. 위·아래 TC에 같은 번호의 시도가 없으면 가장 가까운 시도다. */
function neighbor(cases: RoundViewCase[], { tcId, col }: Position, key: string): Position | null {
  const row = cases.findIndex((tc) => tc.tcId === tcId)
  if (row < 0) return null
  if (key === 'ArrowLeft' || key === 'ArrowRight') {
    const columns = columnsOf(cases[row]!)
    const next = columns[columns.indexOf(col) + (key === 'ArrowLeft' ? -1 : 1)]
    return next === undefined ? null : { tcId, col: next }
  }
  const tc = cases[row + (key === 'ArrowUp' ? -1 : 1)]
  if (!tc) return null
  const [first = 1, ...rest] = columnsOf(tc)
  const nearest = rest.reduce((best, item) => (Math.abs(item - col) < Math.abs(best - col) ? item : best), first)
  return { tcId: tc.tcId, col: nearest }
}

const cellOf = (target: EventTarget) => (target as Element).closest<HTMLElement>('[data-cell]')

function positionOf(cell: HTMLElement): Position {
  const [tcId, col] = cell.dataset.cell!.split(':')
  return { tcId: tcId!, col: Number(col) }
}

export function RunGrid({
  no,
  cases,
  selected,
  select,
  opened,
  open,
  heading,
}: {
  no: number
  cases: RoundViewCase[]
  selected: string[]
  /** 확정된 회차에는 선택이 없다. */
  select?: (next: string[]) => void
  /** 상세를 연 시도다. */
  opened: Position | null
  open: (tcKey: string, attemptNo: number) => void
  /** 전체 선택이 꺼지며 초점을 맡기는 목록 제목이다. */
  heading: RefObject<HTMLElement | null>
}) {
  const router = useRouter()
  // 칸이 많아 주소는 한 번만 만들어 잇는다.
  const round = router.buildLocation(roundLink(no))

  const [active, setActive] = useState<Position | null>(null)
  const [cross, setCross] = useState<number | null>(null)
  const columns = Math.max(3, ...cases.flatMap(columnsOf))
  const exists = (at: Position | null) =>
    !!at && cases.some((tc) => tc.tcId === at.tcId && columnsOf(tc).includes(at.col))
  // Tab이 들어갈 한 칸이다. 고른 적이 없으면 연 시도, 그것도 없으면 첫 칸이다.
  const stop = [active, opened].find(exists) ?? (cases[0] && { tcId: cases[0].tcId, col: columnsOf(cases[0])[0]! })

  const latest = useRef({ selected, select })
  useLayoutEffect(() => {
    latest.current = { selected, select }
  })
  const toggleCase = useCallback((tcId: string) => {
    latest.current.select?.(toggle(latest.current.selected, tcId))
  }, [])

  const tip = useCellTip()

  function keyDown(event: KeyboardEvent) {
    if (event.key === 'Escape') tip.hide()
    const cell = cellOf(event.target)
    if (!cell || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    const at = positionOf(cell)
    if (event.key === ' ') {
      event.preventDefault()
      if (!event.repeat) toggleCase(at.tcId)
      return
    }
    if (!event.key.startsWith('Arrow')) return
    event.preventDefault()
    const next = neighbor(cases, at, event.key)
    const target = next && event.currentTarget.querySelector<HTMLElement>(cellSelector(next.tcId, next.col))
    if (target) focusCell(target)
  }

  function click(event: MouseEvent) {
    const cell = cellOf(event.target)
    if (!cell) return
    tip.hide()
    const at = positionOf(cell)
    setActive(at)
    // 새 탭으로 여는 누름은 브라우저에 맡긴다. 「미실행」 칸은 열 것이 없다.
    if (!cell.hasAttribute('href') || event.button !== 0) return
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    event.preventDefault()
    const tc = cases.find((item) => item.tcId === at.tcId)
    if (tc) open(tc.tcKey, at.col)
  }

  function enter(target: EventTarget) {
    const cell = cellOf(target)
    if (!cell) return
    setCross(positionOf(cell).col)
    tip.show(cell)
  }

  function leave() {
    setCross(null)
    tip.hide()
  }

  return (
    <>
      <table role="grid" aria-label="회차 격자" className="w-max min-w-full border-separate border-spacing-0 text-sm">
        <thead>
          <tr>
            <th scope="col" className="bg-card sticky top-0 left-0 z-[3] h-10 border-r border-b pr-3 pl-4 text-left">
              <div className="flex items-center gap-2">
                {select && <SelectAll cases={cases} selected={selected} select={select} fallback={heading} />}
                TC
              </div>
            </th>
            {Array.from({ length: columns }, (_, index) => (
              <th
                key={index}
                scope="col"
                aria-label={`시도 ${index + 1}`}
                className={`text-muted-foreground sticky top-0 z-[2] h-10 border-b pr-0.5 text-xs font-medium whitespace-nowrap ${index ? 'min-w-7 pl-0.5' : 'min-w-9 pl-2.5'} ${cross === index + 1 ? 'bg-accent' : 'bg-card'}`}
              >
                #{index + 1}
              </th>
            ))}
            <th
              scope="col"
              className="bg-card sticky top-0 z-[2] h-10 w-full min-w-50 border-b pr-4 pl-3 text-left font-medium"
            >
              실행자
            </th>
          </tr>
        </thead>
        <tbody
          onKeyDown={keyDown}
          onClick={click}
          onFocus={(event: FocusEvent) => {
            const cell = cellOf(event.target)
            if (cell) setActive(positionOf(cell))
            enter(event.target)
          }}
          onBlur={leave}
          onPointerOver={(event) => enter(event.target)}
          onPointerOut={(event) => {
            // 같은 칸 안에서 아이콘으로 옮긴 것은 나간 것이 아니다.
            if (cellOf(event.target)?.contains(event.relatedTarget as Node | null)) return
            leave()
          }}
        >
          {cases.map((tc) => (
            <GridRow
              key={tc.tcId}
              tc={tc}
              columns={columns}
              path={round.pathname}
              search={round.searchStr}
              selectable={!!select}
              selected={!!select && selected.includes(tc.tcId)}
              toggle={toggleCase}
              openedNo={opened?.tcId === tc.tcId ? opened.col : null}
              stopNo={stop?.tcId === tc.tcId ? stop.col : null}
            />
          ))}
        </tbody>
      </table>
      {tip.node}
    </>
  )
}

// 칸을 붙여 두려면 칸마다 바탕이 있어야 해서 행의 바탕을 칸에 칠한다.
const rowTone = 'bg-card group-data-[state=selected]/row:bg-muted group-has-[[data-cell]:hover]/row:bg-accent'
const cellBox =
  'relative inline-grid size-6 place-items-center rounded border no-underline outline-none focus-visible:outline-ring focus-visible:outline-2 focus-visible:-outline-offset-3 focus-visible:outline-solid aria-[current]:after:bg-ring aria-[current]:after:absolute aria-[current]:after:inset-x-0.5 aria-[current]:after:-bottom-1 aria-[current]:after:h-0.5'

const GridRow = memo(function GridRow({
  tc,
  columns,
  path,
  search,
  selectable,
  selected,
  toggle,
  openedNo,
  stopNo,
}: {
  tc: RoundViewCase
  columns: number
  path: string
  search: string
  selectable: boolean
  selected: boolean
  toggle: (tcId: string) => void
  openedNo: number | null
  stopNo: number | null
}) {
  const attempts = new Map(tc.attempts.map((item) => [item.attemptNo, item]))
  const name = `${tc.tcKey} ${tc.name}`
  const row = useRowHighlight(tc, columns, attempts)
  const latest = latestAttempt(tc)
  return (
    <tr
      ref={row}
      className="group/row"
      data-state={selected || openedNo !== null ? 'selected' : undefined}
      aria-selected={selectable ? selected : undefined}
    >
      <th scope="row" className={`sticky left-0 z-[1] border-r border-b py-1 pr-3 pl-4 text-left ${rowTone}`}>
        <div className="flex w-53 items-start gap-2 font-medium">
          {selectable && (
            <Checkbox
              // 격자는 Tab으로 한 칸에 들어간다. 키보드는 칸에서 Space로 고른다.
              tabIndex={-1}
              className="relative mt-0.5 shrink-0 before:absolute before:-inset-1 before:content-['']"
              onKeyDown={toggleOnEnter}
              aria-label={name}
              checked={selected}
              onCheckedChange={() => toggle(tc.tcId)}
            />
          )}
          <span className="min-w-0 [overflow-wrap:anywhere]">
            <span className="text-muted-foreground font-mono">{tc.tcKey}</span> {tc.name}
          </span>
        </div>
      </th>
      {Array.from({ length: columns }, (_, index) => {
        const col = index + 1
        const attempt = attempts.get(col)
        const state = attempt ? cellState(attempt) : null
        const missing = !tc.attempts.length && col === 1
        const kind = state?.kind ?? 'missing'
        const label = state?.label ?? missingLabel
        return (
          <td
            key={col}
            role="gridcell"
            data-col={col}
            className={`border-b px-0.5 py-1 text-center first-of-type:pl-2.5 ${rowTone}`}
          >
            {(!!attempt || missing) && (
              // 「미실행」 칸에 첫 시도가 생겨도 같은 요소로 남아 초점이 그대로다.
              <a
                key="cell"
                data-cell={`${tc.tcId}:${col}`}
                data-tip={label}
                href={attempt && `${path}/runs/${encodeURIComponent(tc.tcKey)}/${col}${search}`}
                role={attempt ? undefined : 'button'}
                tabIndex={stopNo === col ? 0 : -1}
                aria-label={attempt ? `${name} · 시도 ${col} · ${label}` : `${name} · ${label}`}
                aria-current={openedNo === col ? 'true' : undefined}
                className={`${cellBox} ${cellShapes[kind].tone}`}
              >
                <CellIcon kind={kind} />
              </a>
            )}
          </td>
        )
      })}
      <td role="gridcell" className={`border-b py-1 pr-4 pl-3 whitespace-nowrap ${rowTone}`}>
        {latest?.requesterName ?? <EmptyValue />}
      </td>
    </tr>
  )
})

/** 다른 곳에서 상태가 바뀐 칸을 강조한다. 새로 늘어난 시도도 바뀐 칸이다. */
function useRowHighlight(tc: RoundViewCase, columns: number, attempts: Map<number, Attempt>) {
  const live = useLive()
  const row = useRef<HTMLTableRowElement>(null)
  const shown = useRef<string[]>(null)
  useLayoutEffect(() => {
    const labels = Array.from({ length: columns }, (_, index) => {
      const attempt = attempts.get(index + 1)
      return attempt ? cellState(attempt).label : ''
    })
    const before = shown.current
    shown.current = labels
    if (!before) return
    labels.forEach((label, index) => {
      if (!label || label === before[index]) return
      const col = index + 1
      const cell = row.current?.querySelector(cellSelector(tc.tcId, col))
      // 끝 모습을 두지 않아 칸의 제 바탕색으로 돌아간다.
      if (cell) {
        const ids = [tc.tcId, attempts.get(col)!.runId]
        flashChange(live, cell, `grid:${tc.tcId}:${col}`, ids, [{ backgroundColor: 'var(--info)', offset: 0 }])
      }
    })
  })
  return row
}

const tipDelay = 500

/** 칸마다 두지 않고 하나를 옮겨 쓰는 도움말이다. Esc를 가로채지 않아 상세가 한 번에 닫힌다. */
function useCellTip() {
  const [tip, setTip] = useState<{ text: string; x: number; y: number } | null>(null)
  const timer = useRef<number>(undefined)
  const over = useRef<HTMLElement>(null)
  const hide = useCallback(() => {
    window.clearTimeout(timer.current)
    over.current = null
    setTip(null)
  }, [])
  const show = useCallback((cell: HTMLElement) => {
    if (over.current === cell) return
    window.clearTimeout(timer.current)
    over.current = cell
    setTip(null)
    timer.current = window.setTimeout(() => {
      if (!cell.isConnected) return
      const box = cell.getBoundingClientRect()
      setTip({ text: cell.dataset.tip!, x: box.left + box.width / 2, y: box.top - 4 })
    }, tipDelay)
  }, [])
  // 넘기면 칸에서 떨어지므로 감춘다. 기다리는 도움말은 뜰 때의 자리를 잰다.
  useEffect(() => {
    const scrolled = () => setTip(null)
    window.addEventListener('scroll', scrolled, true)
    return () => {
      window.removeEventListener('scroll', scrolled, true)
      window.clearTimeout(timer.current)
    }
  }, [])
  const node =
    tip &&
    createPortal(
      // 같은 말이 칸의 이름에 있어 낭독하지 않는다.
      <div
        aria-hidden="true"
        data-cell-tip=""
        className="bg-foreground text-background pointer-events-none fixed z-50 -translate-x-1/2 -translate-y-full rounded-md px-3 py-1.5 text-xs whitespace-nowrap"
        style={{ left: tip.x, top: tip.y }}
      >
        {tip.text}
      </div>,
      document.body,
    )
  return { show, hide, node }
}
