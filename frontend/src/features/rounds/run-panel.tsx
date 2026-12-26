// 실행 상세(S7)다. 시도 한 건의 머리, 안내, 단계·증거·환경 탭을 보인다.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, Maximize2, Minimize2, X } from 'lucide-react'
import {
  type CSSProperties,
  type KeyboardEvent,
  type MouseEventHandler,
  type ReactNode,
  type RefObject,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'

import { tabUser } from '@/api/accounts'
import { acceptedRun, type HaltKind, roundKey, runDetail } from '@/api/rounds'
import type { Attempt, RoundViewCase, RunDetail, Step } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { StatusMark, VerdictMark } from '@/domain/attempt-marks'
import { attemptState, stateLabels, verdictLabels } from '@/domain/attempt-state'
import { effortName, helpLink, hostLabel } from '@/domain/environment'
import { useEnvironment, useServerConnection } from '@/domain/environment-context'
import { Highlight } from '@/domain/highlight'
import { useChangeHighlight } from '@/domain/live-context'
import { actualModel } from '@/domain/run-model'
import { Alert, AlertTitle } from '@/ui/alert'
import { Button } from '@/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/ui/collapsible'
import { formatDateTime, formatMonthDayTime } from '@/ui/date-time'
import { mainElementSelector } from '@/ui/main-scroll'
import { Popover, PopoverContent, PopoverTrigger } from '@/ui/popover'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/ui/tabs'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/ui/tooltip'

import { OutcomeMark } from './attempt-marks'
import {
  elapsedLabel,
  endNotice,
  exitNotice,
  neverStarted,
  shortWait,
  stepCounts,
  stepMark,
  waitNotice,
} from './attempt-rules'
import { EvidenceList } from './evidence-list'
import { findFile, hasFiles, unavailableCount } from './evidence-rules'
import { EvidenceViewer } from './evidence-viewer'
import { CleanedBox, cleanupWhyId, ExitBox, PcLastContact } from './run-exit'
import { HaltDialog } from './run-halt'
import { haltRefusal, type HaltRejection, type HaltTarget } from './run-halt-rules'
import { EndedBy, Reason } from './run-parts'
import { type RunTab, runTabs } from './run-route'
import { Refusal } from './screen'

export function RunPanel({
  user,
  project,
  roundId,
  projectSeq,
  tc,
  attemptNo,
  tab,
  full,
  hideFull,
  title,
  choose,
  changeTab,
  toggleFull,
  close,
  toInbox,
  notices,
  canWriteRounds,
  execute,
  blocked: blockReason,
}: {
  user: string
  project: string
  roundId: string
  projectSeq: number
  tc: RoundViewCase
  attemptNo: number
  tab: RunTab
  full: boolean
  /** 폭이 좁아 상세가 이미 목록을 덮을 때는 전체 화면 버튼을 숨긴다. */
  hideFull: boolean
  title: RefObject<HTMLHeadingElement | null>
  choose: (attemptNo: number) => void
  changeTab: (tab: RunTab) => void
  toggleFull: () => void
  close: () => void
  /** 받은 일에서 연 상세라 닫으면 그리로 돌아간다. */
  toInbox: boolean
  /** 목록이 덮였을 때 목록 대신 보이는 접수 안내다. */
  notices: ReactNode
  canWriteRounds: boolean
  /** 끝난 최신 시도에 두는 「이 TC 실행」과 그것이 막힌 사유다. */
  execute: ReactNode
  blocked: ReactNode
}) {
  const listed = tc.attempts.find((attempt) => attempt.attemptNo === attemptNo)!
  const client = useQueryClient()
  const { offlineButton, writeBlocked } = useServerConnection()
  const config = runDetail(user, project, roundId, listed.runId)
  const query = useQuery(config)
  const { blocked, refusal } = useAccessBlocked(config.queryKey, query)
  const data = blocked ? undefined : query.data
  const detail = data?.detail
  const accepted = useQuery(acceptedRun(user, project, roundId, listed.runId)).data
  const attempts = tc.attempts
  const attempt = data && data.projectSeq >= projectSeq ? data.detail.attempt : listed
  const mine = attempt.requesterId === user
  const multiAttempt = attempts.length > 1
  const wait = attempt.status === 'waiting' ? shortWait(attempt, mine) : null
  const ended = attempt.status === 'recorded' || attempt.status === 'aborted'
  const hideStatus = ended && (detail?.attempt.status === 'waiting' || detail?.attempt.status === 'running')
  // 접수한 요청이 읽은 내용에 아직 없다. 접수 전에 보낸 조회는 늦게 와도 옛 내용이라 시각으로 가르지 않는다.
  const unread =
    (accepted === 'cancel' && attempt.status === 'waiting') ||
    (accepted === 'stop' && !attempt.stop && !ended) ||
    (accepted === 'cleanup' && !ended)
  const latest = attempts.at(-1)?.attemptNo === attemptNo
  const summary = ended && detail ? stepCounts(detail.steps) : ''
  const [halt, setHalt] = useState<{ kind: HaltKind; target: HaltTarget } | null>(null)
  const [haltNotice, setHaltNotice] = useState<(HaltRejection & { since: number }) | null>(null)
  const focusAfter = useRef<'title' | 'notice' | 'opener' | null>(null)
  const haltNoticeRef = useRef<HTMLDivElement>(null)
  const opener = useRef<HTMLButtonElement>(null)
  const lastRunId = useRef(attempt.runId)

  useEffect(() => {
    if (lastRunId.current === attempt.runId) return
    lastRunId.current = attempt.runId
    setHaltNotice(null)
    if (focusAfter.current === 'notice') focusAfter.current = null
    if (halt) {
      focusAfter.current = 'title'
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setHalt(null)
    }
  }, [attempt.runId, halt])

  const freshNotice = haltNotice?.runId === attempt.runId && query.dataUpdatedAt > haltNotice.since ? haltNotice : null
  const refused = freshNotice
    ? haltRefusal(freshNotice.kind, freshNotice.code, {
        judged: attempt.verdict != null,
        stopRequested: attempt.stop != null,
      })
    : null
  const noticeShown = !!refused

  useEffect(() => {
    if (halt) return
    const target = focusAfter.current
    if (!target) return
    if (target === 'notice') {
      if (!haltNoticeRef.current) {
        title.current?.focus()
        return
      }
      focusAfter.current = null
      if (document.activeElement === document.body || document.activeElement === title.current) {
        haltNoticeRef.current.focus()
      }
      return
    }
    focusAfter.current = null
    if (target === 'opener') {
      const button = opener.current
      if (button?.isConnected && !button.disabled) button.focus()
      else title.current?.focus()
    } else title.current?.focus()
  }, [halt, noticeShown, title])

  const reread = async () => {
    if (tabUser() !== user) return
    await query.refetch().catch(() => null)
    if (tabUser() === user) {
      void client.invalidateQueries({ queryKey: [...roundKey(user, project), 'detail'] })
    }
  }

  const openHalt = (kind: HaltKind, button: HTMLButtonElement) => {
    if (writeBlocked) return
    opener.current = button
    setHalt({
      kind,
      target: {
        runId: attempt.runId,
        attemptNo: attempt.attemptNo,
        tcKey: tc.tcKey,
        tcName: tc.name,
        requesterId: attempt.requesterId,
        requesterName: attempt.requesterName,
        deviceName: detail?.deviceName ?? null,
      },
    })
  }
  const cleanupHeld = !!detail && (ended || unread || !detail.cleanupAllowed)
  const cleanupButton = detail && (
    <ExecuteSlot fallback={title} className="justify-self-start">
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={cleanupHeld}
        className={hideStatus ? 'transition-none' : undefined}
        aria-describedby={!detail.cleanupAllowed ? cleanupWhyId : undefined}
        onClick={(event) => openHalt('cleanup', event.currentTarget)}
        {...(!cleanupHeld ? offlineButton('outline') : undefined)}
      >
        기록만 중단으로 바꾸기
      </Button>
    </ExecuteSlot>
  )
  const noticeBox = refused && (
    <Alert ref={haltNoticeRef} id="run-halt-notice" tabIndex={-1} variant={refused.tone} className="outline-none">
      <p className="font-medium">{refused.text}</p>
    </Alert>
  )

  return (
    <>
      <header className="bg-card @container sticky top-0 z-10 flex flex-col gap-1.5 border-b px-4 py-3 [@media(height<600px)]:static">
        <div className="flex items-start justify-between gap-2">
          <h2
            ref={title}
            tabIndex={-1}
            className="min-w-0 text-sm leading-5 font-semibold [overflow-wrap:anywhere] outline-none"
          >
            <span className="font-mono">{tc.tcKey}</span> {tc.name}
          </h2>
          <div className="flex shrink-0 gap-1">
            {!hideFull && (
              <FullButtonSlot fallback={title}>
                <IconButton label={full ? '나누어 보기' : '전체 화면'} pressed={full} onClick={toggleFull}>
                  {full ? <Minimize2 aria-hidden="true" /> : <Maximize2 aria-hidden="true" />}
                </IconButton>
              </FullButtonSlot>
            )}
            <IconButton label={toInbox ? '닫기 · 받은 일로 돌아가기' : '닫기 · 회차 표로 돌아가기'} onClick={close}>
              <X aria-hidden="true" />
            </IconButton>
          </div>
        </div>
        {multiAttempt && <AttemptPicker tcId={tc.tcId} attempts={attempts} selected={attempt} choose={choose} />}
        <div className="text-muted-foreground flex min-h-7 flex-wrap items-center gap-x-3 gap-y-1 text-xs leading-4">
          {multiAttempt ? (
            <span className="sr-only">{attemptLabel(attempt)}</span>
          ) : (
            <Highlight className="inline-flex" cell={`head:${attempt.runId}`} ids={[tc.tcId, attempt.runId]}>
              {attempt.verdict ? <VerdictMark verdict={attempt.verdict} /> : <StatusMark attempt={attempt} />}
            </Highlight>
          )}
          {wait && <span>{wait.text}</span>}
          <span>실행자 {attempt.requesterName}</span>
          <Elapsed
            key={`${attempt.runId}/${attempt.attemptNo}/${attempt.startedAt ?? ''}/${detail?.endedAt ?? ''}/${ended}`}
            startedAt={attempt.startedAt}
            endedAt={detail?.endedAt}
            ended={ended}
          />
          {summary && <span>{summary}</span>}
          {!blocked && ended && latest && execute && <ExecuteSlot fallback={title}>{execute}</ExecuteSlot>}
          {!blocked && canWriteRounds && attempt.status === 'waiting' && (
            <HaltButton fallback={title} unread={unread} onClick={(event) => openHalt('cancel', event.currentTarget)}>
              실행 취소
            </HaltButton>
          )}
          {!blocked && canWriteRounds && attempt.status === 'running' && !attempt.stop && (
            <HaltButton fallback={title} unread={unread} onClick={(event) => openHalt('stop', event.currentTarget)}>
              실행 중단
            </HaltButton>
          )}
        </div>
        {!blocked && ended && latest && blockReason}
        <Announcement attempt={attempt} name={tc.tcKey} />
      </header>
      <div className="flex flex-col gap-4 px-4 py-3 text-sm [overflow-wrap:anywhere]">
        {notices}
        {blocked ? (
          <Refusal error={refusal} />
        ) : (
          <>
            {query.isError && (
              <p role="alert" className="flex flex-wrap items-center gap-2">
                불러오지 못했습니다.
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => {
                    title.current?.focus()
                    void query.refetch()
                  }}
                >
                  다시 시도
                </Button>
              </p>
            )}
            {!detail ? (
              !query.isError && <p role="status">불러오는 중</p>
            ) : (
              <Body
                key={detail.attempt.runId}
                detail={detail}
                statusStyle={hideStatus ? { visibility: 'hidden' } : undefined}
                mine={mine}
                tab={tab}
                changeTab={changeTab}
                title={title}
                reread={() => void query.refetch()}
                haltNotice={noticeBox}
                cleanupButton={cleanupButton}
              />
            )}
          </>
        )}
      </div>
      {halt && (
        <HaltDialog
          kind={halt.kind}
          target={halt.target}
          user={user}
          close={() => {
            focusAfter.current = 'opener'
            setHalt(null)
          }}
          succeeded={(runId) => {
            client.setQueryData(acceptedRun(user, project, roundId, runId).queryKey, halt.kind)
          }}
          accepted={() => {
            // 앞서 거절된 안내는 접수한 결과와 어긋난다.
            setHaltNotice(null)
            focusAfter.current = 'title'
            setHalt(null)
            void reread()
          }}
          rejected={(rejection) => {
            // 보내는 동안 다른 읽기가 끼었을 수 있어 거절을 받은 때의 마지막 읽기를 기준으로 삼는다.
            setHaltNotice({ ...rejection, since: client.getQueryState(config.queryKey)?.dataUpdatedAt ?? 0 })
            focusAfter.current = 'notice'
            setHalt(null)
            void reread()
          }}
        />
      )}
    </>
  )
}

/** 전체 화면 버튼이 숨겨질 때 초점을 둔 채 숨겨지면 상세 제목이 초점을 받는다. */
function FullButtonSlot({ fallback, children }: { fallback: RefObject<HTMLElement | null>; children: ReactNode }) {
  const slot = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const node = slot.current!
    const target = fallback.current
    return () => {
      if (node.contains(document.activeElement)) target?.focus()
    }
  }, [fallback])
  return (
    <div ref={slot} className="contents">
      {children}
    </div>
  )
}

/** 머리 상태 줄과 안내 상자의 동작 버튼이 초점을 둔 채 꺼지거나 사라지면 상세 제목이 초점을 받는다. */
function ExecuteSlot({
  fallback,
  className = 'ml-auto',
  children,
}: {
  fallback: RefObject<HTMLElement | null>
  className?: string
  children: ReactNode
}) {
  const slot = useRef<HTMLDivElement>(null)
  // Safari에서 버튼이 꺼지며 초점이 먼저 문서로 빠질 수 있어 직전에 초점을 둔 요소를 기억한다.
  const focused = useRef<Element>(null)
  useLayoutEffect(() => {
    const last = focused.current
    if (!last || (last.isConnected && !last.matches(':disabled'))) return
    focused.current = null
    if (document.activeElement === last || document.activeElement === document.body) {
      fallback.current?.focus()
    }
  })
  useLayoutEffect(() => {
    const node = slot.current!
    const target = fallback.current
    return () => {
      const last = focused.current
      if (
        node.contains(document.activeElement) ||
        (last && node.contains(last) && (document.activeElement === last || document.activeElement === document.body))
      ) {
        target?.focus()
      }
      focused.current = null
    }
  }, [fallback])
  return (
    <div
      ref={slot}
      className={className}
      onFocus={(event) => {
        focused.current = event.target
      }}
      onBlur={() => {
        focused.current = null
      }}
    >
      {children}
    </div>
  )
}

/** 머리 상태 줄의 「실행 취소」와 「실행 중단」이다. */
function HaltButton({
  fallback,
  unread,
  onClick,
  children,
}: {
  fallback: RefObject<HTMLElement | null>
  /** 접수한 요청이 읽은 내용에 아직 없다. */
  unread: boolean
  onClick: MouseEventHandler<HTMLButtonElement>
  children: ReactNode
}) {
  const { offlineButton } = useServerConnection()
  return (
    <ExecuteSlot fallback={fallback}>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={unread}
        onClick={onClick}
        {...(!unread ? offlineButton('outline') : undefined)}
      >
        {children}
      </Button>
    </ExecuteSlot>
  )
}

function IconButton({
  label,
  pressed,
  onClick,
  children,
}: {
  label: string
  pressed?: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label={label}
          aria-pressed={pressed}
          onClick={onClick}
        >
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent side="bottom">{label}</TooltipContent>
    </Tooltip>
  )
}

const attemptRow =
  'grid h-8 w-full grid-cols-[2.5rem_8rem_minmax(0,1fr)_14px] items-center gap-3 px-2.5 text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring @max-[21rem]:grid-cols-[1.75rem_minmax(0,1fr)_5rem_14px] @max-[21rem]:gap-1.5'

const attemptLabel = (attempt: Attempt) =>
  attempt.verdict ? verdictLabels[attempt.verdict] : stateLabels[attemptState(attempt)]

function AttemptColumns({ attempt, mark }: { attempt: Attempt; mark?: RefObject<HTMLSpanElement | null> }) {
  return (
    <>
      <span className="tabular-nums">#{attempt.attemptNo}</span>
      <span
        ref={mark}
        className="@max-[21rem]:truncate @max-[21rem]:[&_svg]:mr-1 @max-[21rem]:[&_svg]:inline @max-[21rem]:[&>span]:inline"
        title={attemptLabel(attempt)}
      >
        {attempt.verdict ? <VerdictMark verdict={attempt.verdict} /> : <StatusMark attempt={attempt} />}
      </span>
      <time
        className="text-muted-foreground text-xs leading-4 whitespace-nowrap tabular-nums"
        dateTime={attempt.requestedAt}
        title={formatDateTime(attempt.requestedAt)}
      >
        {formatMonthDayTime(attempt.requestedAt)}
      </time>
    </>
  )
}

function AttemptPicker({
  tcId,
  attempts,
  selected,
  choose,
}: {
  tcId: string
  attempts: Attempt[]
  selected: Attempt
  choose: (attemptNo: number) => void
}) {
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(selected.attemptNo)
  const trigger = useRef<HTMLButtonElement>(null)
  const mark = useRef<HTMLSpanElement>(null)
  useChangeHighlight(mark, `head:${selected.runId}`, [tcId, selected.runId])
  const list = useRef<HTMLDivElement>(null)
  const newest = attempts.at(-1)!.attemptNo
  const previousNewest = useRef(newest)

  useLayoutEffect(() => {
    const node = list.current
    const previousTop = node?.querySelector<HTMLElement>(`button[value="${previousNewest.current}"]`)
    // 새 시도가 위에 붙으면 맨 위를 보던 경우에만 새 행을 보여 준다.
    if (node?.scrollTop && previousTop) node.scrollTop += previousTop.offsetTop
    previousNewest.current = newest
  }, [newest])

  useLayoutEffect(() => {
    const node = list.current
    if (!open || !node) return
    // Popover가 배치된 뒤 높이가 줄면 초점 행을 새 높이에 맞춰 보인다.
    let height = node.clientHeight
    const observer = new ResizeObserver(() => {
      const active = document.activeElement
      if (node.clientHeight < height && active instanceof HTMLButtonElement && node.contains(active)) {
        revealAttemptRow(node, active)
      }
      height = node.clientHeight
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [open])

  function focusRow(attemptNo: number) {
    const node = list.current
    const row = node?.querySelector<HTMLButtonElement>(`button[value="${attemptNo}"]`)
    if (!row || !node) return
    row.focus({ preventScroll: true })
    revealAttemptRow(node, row)
  }

  function closeToTrigger() {
    setOpen(false)
    trigger.current?.focus({ preventScroll: true })
  }

  function move(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Tab') {
      // Radix의 초점 순환을 건너뛰어 다음 조작으로 이동한다.
      event.stopPropagation()
      if (event.shiftKey) {
        event.preventDefault()
        closeToTrigger()
      }
      return
    }
    const index = attempts.findIndex((attempt) => attempt.attemptNo === active)
    const destinations: Record<string, Attempt | undefined> = {
      ArrowUp: attempts[index + 1],
      ArrowDown: attempts[index - 1],
      Home: attempts.at(-1),
      End: attempts[0],
    }
    const next = destinations[event.key]
    if (next || event.key === 'ArrowUp' || event.key === 'ArrowDown') {
      event.preventDefault()
      if (next) focusRow(next.attemptNo)
    }
  }

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        if (next) setActive(selected.attemptNo)
        setOpen(next)
      }}
    >
      <PopoverTrigger
        ref={trigger}
        type="button"
        aria-haspopup={undefined}
        aria-label={`시도 #${selected.attemptNo} ${attemptLabel(selected)} · 다른 시도 고르기`}
        className={`${attemptRow} bg-card max-w-[22rem] rounded-md border`}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowDown' || open) return
          event.preventDefault()
          setActive(selected.attemptNo)
          setOpen(true)
        }}
      >
        <AttemptColumns attempt={selected} mark={mark} />
        <ChevronDown aria-hidden="true" className={`size-3.5 ${open ? 'rotate-180' : ''}`} />
      </PopoverTrigger>
      <PopoverContent
        inline
        ref={list}
        role="group"
        aria-label="시도"
        tabIndex={-1}
        align="start"
        avoidCollisions={false}
        className="relative max-h-[min(274px,var(--radix-popover-content-available-height,274px))] w-(--radix-popover-trigger-width) overflow-y-auto overscroll-contain rounded-md p-0 shadow-[0_8px_24px_rgb(0_0_0/12%)] [overflow-anchor:none]"
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          const anchor = trigger.current
          if (anchor) {
            // 낮은 창에서 세 행을 펼칠 자리가 모자라면 먼저 바깥을 넘긴다.
            const minimum = Math.min(attempts.length, 3) * anchor.offsetHeight + 2
            for (const scroller of [anchor.closest(mainElementSelector), anchor.closest('section')]) {
              const remaining = document.documentElement.clientHeight - anchor.getBoundingClientRect().bottom - 4
              if (remaining < minimum && scroller) scroller.scrollTop += minimum - remaining
            }
          }
          focusRow(selected.attemptNo)
        }}
        onCloseAutoFocus={(event) => event.preventDefault()}
        onEscapeKeyDown={(event) => {
          event.preventDefault()
          closeToTrigger()
        }}
        onKeyDownCapture={move}
      >
        {[...attempts].reverse().map((listed) => {
          const current = listed.attemptNo === selected.attemptNo
          const attempt = current ? selected : listed
          return (
            <button
              key={attempt.attemptNo}
              type="button"
              value={attempt.attemptNo}
              tabIndex={attempt.attemptNo === active ? 0 : -1}
              aria-pressed={current}
              aria-label={`#${attempt.attemptNo} ${attemptLabel(attempt)} · ${formatMonthDayTime(attempt.requestedAt)}`}
              className={`${attemptRow} aria-pressed:bg-muted hover:bg-accent aria-pressed:hover:bg-accent aria-pressed:font-semibold`}
              onFocus={() => setActive(attempt.attemptNo)}
              onClick={() => {
                closeToTrigger()
                if (!current) choose(attempt.attemptNo)
              }}
            >
              <AttemptColumns attempt={attempt} />
            </button>
          )
        })}
      </PopoverContent>
    </Popover>
  )
}

function revealAttemptRow(list: HTMLDivElement, row: HTMLButtonElement) {
  const top = row.offsetTop
  const bottom = top + row.offsetHeight
  if (top < list.scrollTop) list.scrollTop = top
  else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight
}

/** 분 단위로 갱신한다. 다시 읽은 값이 같으면 화면을 다시 그리지 않으므로 시계를 따로 둔다. */
function Elapsed({ startedAt, endedAt, ended }: { startedAt: string | null; endedAt?: string; ended: boolean }) {
  // 서버 연결이 끊긴 동안에는 마지막으로 보인 값에서 멈춘다.
  const { disconnected, lostAsOf } = useEnvironment()
  const [now, setNow] = useState(() => (disconnected && lostAsOf) || Date.now())
  const running = !!startedAt && !ended && !disconnected
  useEffect(() => {
    if (!running) return
    const tick = () => setNow(Date.now())
    const first = setTimeout(tick)
    const timer = setInterval(tick, 10_000)
    return () => {
      clearTimeout(first)
      clearInterval(timer)
    }
  }, [running])
  // 끝난 시각을 아직 읽지 않았으면 걸린 시간을 적지 않는다.
  const label = ended && !endedAt ? null : elapsedLabel(startedAt, endedAt, now)
  return label ? <span className="tabular-nums">{label}</span> : null
}

/** 연 시도의 상태가 바뀔 때만 낭독한다. */
function Announcement({ attempt, name }: { attempt: Attempt; name: string }) {
  const state = attemptState(attempt)
  const [seen, setSeen] = useState({ runId: attempt.runId, state, text: '' })
  if (seen.runId !== attempt.runId || seen.state !== state) {
    const changed = seen.runId === attempt.runId
    setSeen({ runId: attempt.runId, state, text: changed ? `${name} ${stateLabels[state]}` : '' })
  }
  return (
    <span role="status" className="sr-only">
      {seen.text}
    </span>
  )
}

function Body({
  detail,
  statusStyle,
  mine,
  tab,
  changeTab,
  title,
  reread,
  haltNotice,
  cleanupButton,
}: {
  detail: RunDetail
  statusStyle: CSSProperties | undefined
  mine: boolean
  tab: RunTab
  changeTab: (tab: RunTab) => void
  title: RefObject<HTMLHeadingElement | null>
  reread: () => void
  haltNotice: ReactNode
  cleanupButton: ReactNode
}) {
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set())
  /** 증거 창에 연 파일이다. 창의 값은 지금 상세에서 읽는다. */
  const [openedId, open] = useState<string | null>(null)
  const opened = openedId ? findFile(detail.steps, openedId) : null
  const toggle = (stepId: string, open: boolean) => {
    setExpanded((current) => {
      const next = new Set(current)
      if (open) next.add(stepId)
      else next.delete(stepId)
      return next
    })
  }
  return (
    <>
      {haltNotice}
      {/* 안내가 사라졌다 다시 생기는 동안에도 아래 탭과 단계의 자리를 지킨다. */}
      <div className="contents" style={statusStyle}>
        <Notice detail={detail} mine={mine} cleanupButton={cleanupButton} />
        <Verdict detail={detail} />
      </div>
      <Tabs value={tab} onValueChange={(next) => changeTab(next as RunTab)}>
        <TabsList aria-label="실행 상세 보기">
          {runTabs.map((item) => (
            <TabsTrigger key={item.id} value={item.id}>
              {item.label}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="steps">
          <Steps detail={detail} statusStyle={statusStyle} expanded={expanded} toggle={toggle} open={open} />
        </TabsContent>
        <TabsContent value="evidence">
          <EvidenceTab detail={detail} statusStyle={statusStyle} open={open} />
        </TabsContent>
        <TabsContent value="environment">
          <Environment detail={detail} />
        </TabsContent>
      </Tabs>
      {opened && (
        <EvidenceViewer
          key={opened.file.evidenceId}
          runId={detail.attempt.runId}
          step={opened.step}
          file={opened.file}
          fallback={title}
          close={() => open(null)}
          denied={() => {
            open(null)
            reread()
          }}
        />
      )}
    </>
  )
}

function Notice({ detail, mine, cleanupButton }: { detail: RunDetail; mine: boolean; cleanupButton: ReactNode }) {
  const { attempt } = detail
  if (attempt.status === 'waiting') {
    const notice = waitNotice(detail, mine)
    return (
      notice && (
        <p>
          <Reason text={notice.text} link={notice.link} />
        </p>
      )
    )
  }
  if (attempt.status === 'running') {
    const stop = attempt.stop
    const exit = exitNotice(detail, mine)
    if (exit) {
      const denied = detail.cleanupAllowed ? null : detail.cleanupDeniedReason
      return <ExitBox notice={exit} deniedReason={denied} action={cleanupButton} />
    }
    if (detail.daemonConnection !== 'connected' || stop?.phase === 'delivery_pending') {
      // PC에서 실행이 끝난 뒤에는 전달할 중단 요청이 없다.
      const undelivered = stop && stop.phase !== 'evidence_pending'
      const reconnect = mine ? 'PC를 켜고 연결하세요.' : '실행자에게 PC를 켜고 연결해 달라고 하세요.'
      const next = undelivered
        ? '연결되면 중단 요청을 전달합니다.'
        : '다시 연결된 뒤 실행이 끝나면 결과를 확인할 수 있습니다.'
      return (
        <Alert variant="warning">
          <AlertTitle>PC와 연결이 끊겼습니다</AlertTitle>
          <p>
            <PcLastContact since={detail.lastSeenAt} pc={detail.deviceName ?? 'PC'} />
            <Reason text={`실행은 PC에서 계속되고 있을 수 있습니다. ${reconnect} ${next}`} link={helpLink('offline')} />
          </p>
        </Alert>
      )
    }
    if (stop?.phase === 'requested') return <p>PC에 중단을 요청했습니다. PC가 받으면 실행을 멈춥니다.</p>
    if (stop?.phase === 'terminating') {
      return <p>PC가 중단 요청을 받았습니다. 실행 프로그램이 끝났는지 확인하고 있습니다.</p>
    }
    if (stop?.phase === 'evidence_pending') {
      const count = stop.pendingEvidence ?? detail.pendingEvidence ?? 0
      return (
        <p>
          PC에서 실행이 끝났습니다. 증거 파일 {count}개를 올리고 있습니다. 모두 올리면 실행 상태가 「중단」으로
          바뀝니다.
        </p>
      )
    }
    if (detail.pendingEvidence && detail.pendingEvidence > 0) {
      return <p>실행이 끝나 증거 파일 {detail.pendingEvidence}개를 올리고 있습니다.</p>
    }
    if (detail.pendingEvidence === null && detail.steps.some((step) => step.outcome)) {
      return <p>실행이 끝나 증거 파일을 올리고 있습니다.</p>
    }
    return (
      <p>
        {attempt.startedAt
          ? '단계 결과와 증거는 실행이 끝나면 확인할 수 있습니다.'
          : 'PC에서 실행을 시작하고 있습니다.'}
      </p>
    )
  }
  if (attempt.status !== 'aborted') return null
  if (detail.cleanup) return <CleanedBox detail={detail} record={detail.cleanup} />
  const notice = endNotice(detail, mine)
  return (
    <Alert variant={notice.tone}>
      {notice.title && <AlertTitle>{notice.title}</AlertTitle>}
      <EndedBy actor={notice.actor} at={notice.at} reason={notice.reason} action={notice.action} />
      {notice.what && <p>{notice.what}</p>}
      {notice.next && (
        <p>
          <Reason text={notice.next} link={notice.link} />
        </p>
      )}
    </Alert>
  )
}

function Verdict({ detail }: { detail: RunDetail }) {
  const verdict = detail.attempt.verdict
  if (!verdict) return null
  const unavailable = unavailableCount(detail.steps)
  return (
    <div className="flex flex-col gap-2">
      <section aria-label="1차 판정" className="flex min-w-0 flex-col gap-2 rounded-[10px] border px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-muted-foreground text-xs leading-4">실행 Agent · 1차 판정</span>
          <VerdictMark verdict={verdict} />
        </div>
        {detail.verdictReason && (
          <p className="min-w-0 text-sm leading-5 [overflow-wrap:anywhere] break-words whitespace-pre-wrap">
            {detail.verdictReason}
          </p>
        )}
      </section>
      {unavailable > 0 && (
        <p className="text-warning-foreground">
          증거 파일 {unavailable}개를 볼 수 없습니다. 이유는 증거 탭에서 확인할 수 있습니다.
        </p>
      )}
      <p className="text-muted-foreground text-xs leading-4">AI 검토 없음</p>
    </div>
  )
}

function Steps({
  detail,
  statusStyle,
  expanded,
  toggle,
  open,
}: {
  detail: RunDetail
  statusStyle: CSSProperties | undefined
  expanded: Set<string>
  toggle: (stepId: string, open: boolean) => void
  open: (evidenceId: string) => void
}) {
  if (neverStarted(detail.attempt)) {
    return (
      <p className="text-muted-foreground" style={statusStyle}>
        TC를 시작하지 않아 단계 기록이 없습니다.
      </p>
    )
  }
  const mark = stepMark(detail.attempt)
  const rowClass = 'flex min-h-9 w-full min-w-0 items-center gap-2 py-[7px] text-left'
  return (
    <ol className="flex flex-col">
      {detail.steps.map((step) => {
        if (!step.outcome) {
          return (
            <li key={step.stepId} className="flex items-center justify-between gap-2 border-b py-2 last:border-b-0">
              <span className="flex min-w-0 gap-2">
                <span className="text-muted-foreground font-mono">{step.position}</span>
                <span className="min-w-0">{step.title}</span>
              </span>
              {mark && (
                <span className="text-muted-foreground shrink-0 text-xs leading-4" style={statusStyle}>
                  {mark}
                </span>
              )}
            </li>
          )
        }
        const observation = step.observation?.trim() ? step.observation : null
        const reason = step.reason?.trim() ? step.reason : null
        const files = hasFiles(step)
        if (!observation && !reason && !files) {
          return (
            <li key={step.stepId} className="border-b last:border-b-0">
              <div className={`${rowClass} pr-2 pl-[30px]`}>
                <StepHead step={step} outcome={step.outcome} />
              </div>
            </li>
          )
        }
        return (
          <li key={step.stepId} className="border-b last:border-b-0">
            <Collapsible open={expanded.has(step.stepId)} onOpenChange={(open) => toggle(step.stepId, open)}>
              <CollapsibleTrigger className={`${rowClass} px-2`}>
                <ChevronRight
                  className={`text-muted-foreground size-3.5 shrink-0 transition-transform motion-reduce:transition-none ${expanded.has(step.stepId) ? 'rotate-90' : ''}`}
                  aria-hidden="true"
                />
                <StepHead step={step} outcome={step.outcome} />
              </CollapsibleTrigger>
              <CollapsibleContent>
                <div className="flex flex-col gap-2 px-3 pt-2 pb-3">
                  {observation && (
                    <p className="min-w-0 text-sm leading-5 [overflow-wrap:anywhere] break-words whitespace-pre-wrap">
                      {step.observation}
                    </p>
                  )}
                  {reason && (
                    <p className="text-muted-foreground min-w-0 text-sm leading-5 [overflow-wrap:anywhere] break-words whitespace-pre-wrap">
                      {step.reason}
                    </p>
                  )}
                  {files && <EvidenceList steps={[step]} open={open} />}
                </div>
              </CollapsibleContent>
            </Collapsible>
          </li>
        )
      })}
    </ol>
  )
}

/** 결과를 받은 단계 줄의 번호, 제목, 결과다. */
function StepHead({ step, outcome }: { step: Step; outcome: NonNullable<Step['outcome']> }) {
  return (
    <>
      <span className="text-muted-foreground shrink-0 font-mono text-xs leading-4">{step.position}</span>{' '}
      <span className="min-w-0 text-sm leading-5 font-medium">{step.title}</span>{' '}
      <span className="shrink-0">
        <OutcomeMark outcome={outcome} />
      </span>
    </>
  )
}

function EvidenceTab({
  detail,
  statusStyle,
  open,
}: {
  detail: RunDetail
  statusStyle: CSSProperties | undefined
  open: (evidenceId: string) => void
}) {
  const note = (text: string) => (
    <p className="text-muted-foreground" style={statusStyle}>
      {text}
    </p>
  )
  if (neverStarted(detail.attempt)) return note('TC를 시작하지 않아 증거가 없습니다.')
  const { status } = detail.attempt
  // 결과를 받은 뒤에는 파일을 올리는 중이어도 올라온 파일을 보인다.
  if ((status === 'waiting' || status === 'running') && !detail.steps.some((step) => step.outcome)) {
    return note('증거는 실행이 끝나면 확인할 수 있습니다.')
  }
  if (!detail.steps.some(hasFiles)) return note('저장된 증거가 없습니다.')
  return <EvidenceList steps={detail.steps} numbered open={open} />
}

/** 값이 없는 줄은 두지 않는다. */
function Environment({ detail }: { detail: RunDetail }) {
  const { assignment, profiles } = detail
  const { name, revision, requestedModel, reasoningEffort } = profiles.tc
  const rows: [string, string | false | null | undefined][] = [
    ['실행자', detail.attempt.requesterName],
    [
      '프로필',
      `${name} · rev.${revision} · 요청 모델 ${requestedModel} · 요청 추론 강도 ${effortName(reasoningEffort)}`,
    ],
    ['TC 저장 버전', `rev.${detail.tcRevision}`],
    ['담당 PC', detail.deviceName],
    ['운영체제', assignment && hostLabel(assignment.os, assignment.arch)],
    ['실행 ID', detail.launchId],
    ['실제 모델', actualModel(detail.attempt, detail.observations, requestedModel)],
  ]
  return (
    <dl className="[&_dt]:text-muted-foreground grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-3">
      {rows.map(
        ([label, value]) =>
          value && (
            <div key={label} className="contents">
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ),
      )}
    </dl>
  )
}
