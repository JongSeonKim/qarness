// S6의 격자다. 행은 TC, 열은 시도 번호다. 칸을 누르면 그 시도의 상세를 연다.
// TC가 많아도 화살표 이동과 갱신이 가볍게, 바뀐 행만 다시 그린다.
import { useRouter } from '@tanstack/react-router'
import {
  type FocusEvent,
  type KeyboardEvent,
  memo,
  type MouseEvent,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'

import type { Attempt, RoundViewCase } from '@/api/schema.gen'
import { flashChange, useLive } from '@/domain/live-context'

import { CellIcon } from './cell-face'
import { cellSelector, cellShapes, cellState, focusCell, missingLabel } from './grid-cell'
import { RangeCheckbox } from './range-checkbox'
import { runCaseCell, RunCaseLabel, runCaseLink } from './run-case-label'
import { isRunCaseClick, roundLink } from './run-route'
import { latestAttempt } from './run-rules'
import { SelectAll } from './select-all'
import { useTip } from './use-tip'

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
  press,
  opened,
  open,
  user,
}: {
  no: number
  cases: RoundViewCase[]
  selected: string[]
  /** 확정된 회차에는 선택이 없다. */
  select?: (next: string[]) => void
  /** TC 하나를 고르거나 푸는 것이다. `range`면 범위를 고른다. */
  press: (tcId: string, range: boolean) => void
  /** 상세를 연 시도다. */
  opened: Position | null
  open: (tcKey: string, attemptNo: number) => void
  /** 내 실행과 다른 사람의 실행을 가른다. */
  user: string
}) {
  const router = useRouter()
  // 칸이 많아 주소는 한 번만 만들어 잇는다.
  const round = router.buildLocation(roundLink(no))

  const [active, setActive] = useState<Position | null>(null)
  const [cross, setCross] = useState<number | null>(null)
  // 실제로 있는 가장 큰 시도 번호까지다. 실행 전에는 「#1」 한 열이다.
  const columns = Math.max(1, ...cases.flatMap(columnsOf))
  const exists = (at: Position | null) =>
    !!at && cases.some((tc) => tc.tcId === at.tcId && columnsOf(tc).includes(at.col))
  // Tab이 들어갈 한 칸이다. 고른 적이 없으면 연 시도, 그것도 없으면 첫 칸이다.
  const stop = [active, opened].find(exists) ?? (cases[0] && { tcId: cases[0].tcId, col: columnsOf(cases[0])[0]! })

  const latest = useRef({ select, press })
  useLayoutEffect(() => {
    latest.current = { select, press }
  })
  const pressCase = useCallback((tcId: string, range: boolean) => {
    if (latest.current.select) latest.current.press(tcId, range)
  }, [])

  const tip = useTip()

  // 연 칸이 있는 격자의 폭이 달라지면, 상세를 열었거나 주소로 바로 연 것도 그 칸이 보이게 넘긴다.
  const table = useRef<HTMLTableElement>(null)
  const openedCell = opened && exists(opened) ? cellSelector(opened.tcId, opened.col) : null
  useEffect(() => {
    if (!openedCell) return
    let width = 0
    const observer = new ResizeObserver(([entry]) => {
      const next = entry!.contentRect.width
      // 높이만 달라진 것은 넘긴 자리를 그대로 둔다.
      if (next === width) return
      width = next
      table.current?.querySelector(openedCell)?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    })
    observer.observe(table.current!.parentElement!)
    return () => observer.disconnect()
  }, [openedCell])

  function keyDown(event: KeyboardEvent) {
    tip.handlers.onKeyDown(event)
    const cell = cellOf(event.target)
    if (!cell || event.altKey || event.ctrlKey || event.metaKey) return
    const at = positionOf(cell)
    if (event.key === ' ') {
      event.preventDefault()
      if (!event.repeat) pressCase(at.tcId, event.shiftKey)
      return
    }
    if (event.shiftKey || !event.key.startsWith('Arrow')) return
    event.preventDefault()
    const next = neighbor(cases, at, event.key)
    const target = next && event.currentTarget.querySelector<HTMLElement>(cellSelector(next.tcId, next.col))
    if (target) focusCell(target)
  }

  function click(event: MouseEvent) {
    const target = event.target as Element
    const cell = cellOf(target)
    const header = target.closest<HTMLElement>('[data-run-case]')
    if (!cell && !header) return
    const at = cell && positionOf(cell)
    if (at) {
      tip.hide()
      setActive(at)
    }
    // 새 탭으로 여는 누름은 브라우저에 맡긴다.
    if (event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    const tc = cases.find((item) => item.tcId === (at?.tcId ?? header?.dataset.runCase))
    if (!tc) return
    if (at) {
      // 「미실행」 칸은 열 것이 없다.
      if (!cell?.hasAttribute('href')) return
      event.preventDefault()
      open(tc.tcKey, at.col)
      return
    }
    const link = header?.querySelector('a')
    if (link?.contains(target)) event.preventDefault()
    else if (!isRunCaseClick(target)) return
    const attempt = latestAttempt(tc)
    if (!attempt) return
    tip.hide()
    open(tc.tcKey, attempt.attemptNo)
  }

  function markColumn(target: EventTarget) {
    const cell = cellOf(target)
    if (cell) setCross(positionOf(cell).col)
  }

  return (
    <>
      {/* TC 열은 남는 폭을 채운다. 좁은 목록에서는 긴 이름을 줄바꿈해 시도 열의 자리를 확보한다. */}
      <table ref={table} role="grid" aria-label="회차 격자" className="w-full border-separate border-spacing-0 text-sm">
        <thead>
          <tr>
            <th
              scope="col"
              className="bg-card sticky top-0 left-0 z-[3] h-10 w-full border-r border-b pr-3 pl-4 text-left font-medium"
            >
              <div className="flex items-center gap-2">
                {select && <SelectAll cases={cases} selected={selected} select={select} />}
                TC
              </div>
            </th>
            {Array.from({ length: columns }, (_, index) => (
              <th
                key={index}
                scope="col"
                aria-label={`시도 ${index + 1}`}
                className={`text-muted-foreground sticky top-0 z-[2] h-10 border-b text-xs font-medium whitespace-nowrap ${index ? 'min-w-7 pl-0.5' : 'min-w-9 pl-2.5'} ${index + 1 === columns ? 'pr-4' : 'pr-0.5'} ${cross === index + 1 ? 'bg-accent' : 'bg-card'}`}
              >
                #{index + 1}
              </th>
            ))}
          </tr>
        </thead>
        <tbody
          onKeyDown={keyDown}
          onClick={click}
          onFocus={(event: FocusEvent) => {
            const cell = cellOf(event.target)
            if (cell) setActive(positionOf(cell))
            markColumn(event.target)
            tip.handlers.onFocus(event)
          }}
          onBlur={() => {
            setCross(null)
            tip.handlers.onBlur()
          }}
          onPointerOver={(event) => {
            markColumn(event.target)
            tip.handlers.onPointerOver(event)
          }}
          onPointerOut={(event) => {
            // 같은 칸 안에서 아이콘으로 옮긴 것은 나간 것이 아니다.
            if (!cellOf(event.target)?.contains(event.relatedTarget as Node | null)) setCross(null)
            tip.handlers.onPointerOut(event)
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
              press={pressCase}
              openedNo={opened?.tcId === tc.tcId ? opened.col : null}
              stopNo={stop?.tcId === tc.tcId ? stop.col : null}
              user={user}
            />
          ))}
        </tbody>
      </table>
      {tip.node}
    </>
  )
}

// 칸을 붙여 두려면 칸마다 바탕이 있어야 해서 행의 바탕을 칸에 칠한다.
const rowTone =
  'bg-card group-data-[state=selected]/row:bg-muted group-has-[:is([data-cell],[data-run-case]):hover]/row:bg-accent'
const cellBox =
  'relative inline-grid size-6 align-middle place-items-center rounded border no-underline outline-none focus-visible:outline-ring focus-visible:outline-2 focus-visible:-outline-offset-3 focus-visible:outline-solid aria-[current]:after:bg-ring aria-[current]:after:absolute aria-[current]:after:inset-x-0.5 aria-[current]:after:-bottom-1 aria-[current]:after:h-0.5'

const GridRow = memo(function GridRow({
  tc,
  columns,
  path,
  search,
  selectable,
  selected,
  press,
  openedNo,
  stopNo,
  user,
}: {
  tc: RoundViewCase
  columns: number
  path: string
  search: string
  selectable: boolean
  selected: boolean
  press: (tcId: string, range: boolean) => void
  openedNo: number | null
  stopNo: number | null
  user: string
}) {
  const attempts = new Map(tc.attempts.map((item) => [item.attemptNo, item]))
  const latest = latestAttempt(tc)
  const runPath = `${path}/runs/${encodeURIComponent(tc.tcKey)}`
  const name = `${tc.tcKey} ${tc.name}`
  const label = <RunCaseLabel tcKey={tc.tcKey} name={tc.name} />
  const row = useRowHighlight(tc, columns, attempts, user)
  return (
    <tr
      ref={row}
      className="group/row h-10"
      data-state={selected || openedNo !== null ? 'selected' : undefined}
      aria-selected={selectable ? selected : undefined}
    >
      <th
        scope="row"
        data-run-case={latest ? tc.tcId : undefined}
        className={`sticky left-0 z-[1] border-r pr-3 pl-4 text-left data-run-case:cursor-pointer ${runCaseCell} ${rowTone}`}
      >
        <div className="flex min-w-53 items-start gap-2 @max-[448px]/round-grid:min-w-32 @max-[448px]/round-grid:[contain:inline-size]">
          {selectable && (
            <RangeCheckbox
              // 격자는 Tab으로 한 칸에 들어간다. 키보드는 칸에서 Space로 고른다.
              tabIndex={-1}
              className="relative mt-0.5 shrink-0 before:absolute before:-inset-1 before:content-['']"
              aria-label={name}
              checked={selected}
              press={(shift) => press(tc.tcId, shift)}
            />
          )}
          <span className="min-w-0 [overflow-wrap:anywhere]">
            {latest ? (
              <a href={`${runPath}/${latest.attemptNo}${search}`} tabIndex={-1} className={runCaseLink}>
                {label}
              </a>
            ) : (
              label
            )}
          </span>
        </div>
      </th>
      {Array.from({ length: columns }, (_, index) => {
        const col = index + 1
        const attempt = attempts.get(col)
        const state = attempt ? cellState(attempt, attempt.requesterId === user) : null
        const missing = !tc.attempts.length && col === 1
        const kind = state?.kind ?? 'missing'
        const label = state?.label ?? missingLabel
        return (
          <td
            key={col}
            role="gridcell"
            data-col={col}
            className={`border-b py-[3px] pl-0.5 text-center align-middle first-of-type:pl-2.5 ${col === columns ? 'pr-4' : 'pr-0.5'} ${rowTone}`}
          >
            {(!!attempt || missing) && (
              // 「미실행」 칸에 첫 시도가 생겨도 같은 요소로 남아 초점이 그대로다.
              <a
                key="cell"
                data-cell={`${tc.tcId}:${col}`}
                data-tip={attempt ? `${label} · 실행자 ${attempt.requesterName}` : label}
                href={attempt && `${runPath}/${col}${search}`}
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
    </tr>
  )
})

/** 다른 곳에서 상태가 바뀐 칸을 강조한다. 새로 늘어난 시도도 바뀐 칸이다. */
function useRowHighlight(tc: RoundViewCase, columns: number, attempts: Map<number, Attempt>, user: string) {
  const live = useLive()
  const row = useRef<HTMLTableRowElement>(null)
  const shown = useRef<string[]>(null)
  useLayoutEffect(() => {
    const labels = Array.from({ length: columns }, (_, index) => {
      const attempt = attempts.get(index + 1)
      return attempt ? cellState(attempt, attempt.requesterId === user).label : ''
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
