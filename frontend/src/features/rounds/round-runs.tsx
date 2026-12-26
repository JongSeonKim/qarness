import { useQueryClient } from '@tanstack/react-query'
import { useLocation, useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { cn } from 'cn'
import { InboxIcon, X } from 'lucide-react'
import {
  type ReactNode,
  type RefObject,
  useEffect,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'

import type { detail, RoundDetailRow } from '@/api/rounds'
import type { BatchResultItem } from '@/api/schema.gen'
import { unknownValue } from '@/domain/environment'
import { connectionNoticeId, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { inboxLink } from '@/domain/inbox-return'
import { useLive } from '@/domain/live-context'
import { noChange } from '@/domain/round-messages'
import { Alert } from '@/ui/alert'
import { Button } from '@/ui/button'
import { EmptyNotice } from '@/ui/empty-notice'
import { IconButton } from '@/ui/icon-button'

import { cellSelector, focusCell } from './grid-cell'
import { MyProfileField } from './my-profile'
import { useRangeSelect } from './range-select'
import { RoundSummaryLines } from './round-summary'
import { type RoundViewMode, storedView, storeView } from './round-view'
import { RunDialog } from './run-dialog'
import { RunGrid } from './run-grid'
import { RunPanel } from './run-panel'
import { Reason } from './run-parts'
import { sendAndPresent, useRunState } from './run-request'
import { roundLink, runLink, type RunTab } from './run-route'
import {
  hasOtherProfile,
  inFlight,
  latestAttempt,
  otherProfileHint,
  profileBlock,
  type RunBlock,
  runBlock,
} from './run-rules'
import { RunTable } from './run-table'
import type { Scope } from './screen'
import { SplitView } from './split-view'
import { useLockFocus } from './use-lock-focus'
import { useProfileSave } from './use-profile-save'
import { ViewToggle } from './view-toggle'

export function RoundRuns({
  head,
  row,
  user,
  project,
  config,
  roundHeading,
  refresh,
  add,
}: Scope & {
  head: ReactNode
  row: RoundDetailRow
  config: ReturnType<typeof detail>
  roundHeading: RefObject<HTMLHeadingElement | null>
  refresh: () => Promise<{ data?: RoundDetailRow; isError: boolean }>
  add: ReactNode
}) {
  const client = useQueryClient()
  const live = useLive()
  const { view, pending: loading, disconnected, reloadSession, blockWrite } = useEnvironment()
  const { offlineButton, writeBlocked } = useServerConnection()
  const run = useRunState(user, row.roundId)
  const profile = useProfileSave(user, row.roundId, config)
  const saving = profile.state.status === 'saving'
  const choice = profile.state.status === 'saving' ? profile.state.value : (row.myProfiles?.tc ?? null)
  const [targets, setTargets] = useState<{ ids: string[]; invoker: 'toolbar' | 'panel' } | null>(null)
  const [viewMode, setViewMode] = useState<RoundViewMode>(
    () => storedView(user) ?? (row.phase === 'in_progress' ? 'grid' : 'table'),
  )
  const area = useRef<HTMLDivElement>(null)
  // WebKit은 격자를 표로 바꿀 때 목록의 세로 위치도 잃을 수 있다.
  const tableScrollTop = useRef<number | null>(null)
  useLayoutEffect(() => {
    const top = tableScrollTop.current
    tableScrollTop.current = null
    if (top !== null && area.current) area.current.scrollTop = top
  }, [viewMode])
  const heading = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const panelTrigger = useRef<HTMLButtonElement>(null)
  const panelTitle = useRef<HTMLHeadingElement>(null)
  const links = useRef(new Map<string, HTMLAnchorElement>())
  const [covering, setCovering] = useState(false)
  const [narrowCovered, setNarrowCovered] = useState(false)
  // 첫 시도의 이름이나 새 시도의 칸은 접수 직후 목록에 아직 없을 수 있다.
  const accepted = useRef<BatchResultItem | null>(null)
  const waitingLink = useRef<BatchResultItem | null>(null)
  // 방금 접수한 시도가 목록에 없다고 잘못된 주소로 처리하면 상세로 이동할 수 없다.
  const acceptedRun = useRef<{ tcKey: string; attempt: string } | null>(null)

  const finalized = row.phase === 'finalized'
  const lockFocus = useLockFocus(`${row.phase}/${row.canWriteRounds}`, covering ? panelTitle : heading)
  const cases = row.cases ?? []
  const selected = run.selected.filter((id) => cases.some((tc) => tc.tcId === id))
  const barShown = !finalized && (selected.length > 0 || !!run.pending)
  // 표와 격자의 순서가 같아 보기를 바꿔도 범위 선택의 기준은 유효하다.
  const range = useRangeSelect(
    cases.map((tc) => tc.tcId),
    [run.settledKey],
  )
  const selectAll = finalized
    ? undefined
    : (next: string[]) => {
        range.reset()
        run.update({ selected: next })
      }
  const press = (tcId: string, shift: boolean) => run.update({ selected: range.press(tcId, selected, shift) })

  const navigate = useNavigate()
  const params = useParams({ strict: false })
  const tab = useSearch({ strict: false, select: (search) => (search as { tab?: RunTab }).tab }) ?? 'steps'
  const [full, setFull] = useState(false)
  const attemptParam = typeof params.attempt === 'string' ? params.attempt : null
  const attemptNo = attemptParam && /^[1-9]\d*$/.test(attemptParam) ? Number(attemptParam) : Number.NaN
  const shown = cases.find((tc) => tc.tcKey === params.tc && tc.attempts.some((item) => item.attemptNo === attemptNo))
  const shownId = shown?.tcId ?? null
  const lastAttempt = useRef(attemptNo)
  useLayoutEffect(() => {
    if (shown) lastAttempt.current = attemptNo
  })

  function caseTarget(tcId: string, no?: number | null) {
    if (viewMode === 'table') return links.current.get(tcId)
    const tc = cases.find((item) => item.tcId === tcId)
    const col = no ?? (tc && latestAttempt(tc)?.attemptNo) ?? 1
    return area.current?.querySelector<HTMLElement>(cellSelector(tcId, col))
  }
  function focusCase(target: HTMLElement) {
    if (viewMode === 'table') target.focus()
    else focusCell(target)
  }
  // 접수 결과가 오기 전에 열린 상세나 목록을 덮는 상태가 바뀔 수 있다.
  const latest = useRef({ covering, shown })
  useLayoutEffect(() => {
    latest.current = { covering, shown }
  })
  const invalidRun = typeof params.tc === 'string' && attemptParam !== null && !shown
  const invalidKey = `${params.tc}/${attemptParam}`
  const redirected = useRef<string | null>(null)
  useEffect(() => {
    if (!invalidRun) {
      redirected.current = null
      return
    }
    const accepted = acceptedRun.current
    if (accepted && accepted.tcKey === params.tc && accepted.attempt === attemptParam) return
    if (redirected.current === invalidKey) return
    redirected.current = invalidKey
    void navigate({ ...roundLink(row.roundNo), replace: true }).then(() => roundHeading.current?.focus())
  }, [attemptParam, invalidKey, invalidRun, navigate, params.tc, roundHeading, row.roundNo])
  useEffect(() => {
    const accepted = acceptedRun.current
    if (shown && accepted && accepted.tcKey === params.tc && accepted.attempt === attemptParam) {
      acceptedRun.current = null
    }
  }, [attemptParam, params.tc, shown])

  const previousShown = useRef<string | null>(null)
  const closed = useEffectEvent((previous: string) => {
    setFull(false)
    const active = document.activeElement
    // 격자의 다른 칸에 초점을 둔 채 Esc로 닫아도 열었던 칸으로 돌아간다.
    const inGrid = viewMode === 'grid' && !!area.current?.contains(active)
    if (!active?.contains(area.current) && !inGrid) return
    const target = caseTarget(previous, lastAttempt.current)
    if (target) focusCase(target)
  })
  useEffect(() => {
    const previous = previousShown.current
    previousShown.current = shownId
    if (shownId) panelTitle.current?.focus()
    else if (previous) closed(previous)
  }, [shownId])

  useLayoutEffect(() => {
    const item = waitingLink.current
    if (!item) return
    const active = document.activeElement
    if (active !== heading.current && active !== document.body) {
      waitingLink.current = null
      return
    }
    const target = caseTarget(item.tcId, item.attemptNo)
    if (target) {
      waitingLink.current = null
      focusCase(target)
    }
  })

  function focusAccepted(item: BatchResultItem) {
    if (latest.current.covering) return panelTitle.current?.focus()
    const target = caseTarget(item.tcId, item.attemptNo)
    if (target) return focusCase(target)
    waitingLink.current = item
    heading.current?.focus()
  }

  const firstAccepted = (items: BatchResultItem[]) =>
    cases.flatMap((tc) => items.filter((item) => item.tcId === tc.tcId))[0]

  // 새 시도가 목록에 반영되기 전에 이동하면 잘못된 주소로 처리될 수 있다.
  function showAccepted(items: BatchResultItem[]) {
    const opened = latest.current.shown
    const item = items.find((entry) => entry.tcId === opened?.tcId)
    const attempt = item?.attemptNo
    if (!opened || !item || !attempt) return
    const target = { tcKey: opened.tcKey, attempt: String(attempt) }
    acceptedRun.current = target
    void refresh().then((result) => {
      const tc = latest.current.shown
      const read = result.data?.cases?.find((entry) => entry.tcId === item.tcId)
      if (tc?.tcId !== item.tcId || !read?.attempts.some((entry) => entry.attemptNo === attempt)) {
        if (acceptedRun.current === target) acceptedRun.current = null
        return
      }
      void navigate({ ...runLink(row.roundNo, tc.tcKey, attempt, tab), replace: true })
    })
  }

  const fromInbox = useLocation({ select: (location) => location.state.fromInbox })
  const closePanel = () => void navigate(fromInbox ? inboxLink(fromInbox) : roundLink(row.roundNo))
  const panelOpen = !!shown
  // 메뉴나 창에서 처리한 Esc가 상세까지 닫지 않도록 먼저 처리할 기회를 준다.
  const escape = useEffectEvent((event: KeyboardEvent) => {
    if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return
    event.preventDefault()
    if (full && !narrowCovered) setFull(false)
    else closePanel()
  })
  useEffect(() => {
    if (!panelOpen) return
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [panelOpen])

  type Gate = RunBlock | { text: string; link: null; code?: string; profile: false }
  const note = (text: string): Gate => ({ text, link: null, profile: false })
  let gate: Gate | null = null
  let held = false
  if (!row.canWriteRounds) gate = note(noChange)
  else if (run.pending) held = true
  else if (saving) gate = note('프로필을 저장하는 중입니다.')
  else if (view) gate = runBlock(view, choice, row.accountTargets ?? [])
  // 끊긴 동안 읽지 못한 값은 알 수 없는 것이지 사유가 아니다.
  else if (!disconnected) {
    if (loading) held = true
    else gate = note(unknownValue)
  }
  const noneReady = !cases.some((tc) => selected.includes(tc.tcId) && !inFlight(tc))
  const reason =
    row.canWriteRounds && !run.pending && noneReady ? note('선택한 TC가 모두 대기 중이거나 실행 중입니다.') : gate
  const others = !!view && hasOtherProfile(view, choice)
  const offlineOnly = writeBlocked && !run.pending

  const fieldBlock = view && !saving ? profileBlock(view, choice) : null
  const inNotice = !!reason && !!run.notice?.groups.some((group) => group.code === reason.code)
  const spoken = barShown && !!reason?.profile

  const focusNoticeFallback = () => (covering ? panelTitle : heading).current?.focus()
  const status = run.pending ? (run.sending ? '처리 중' : '요청 결과를 확인하는 중입니다.') : ''
  const recheck =
    run.pending && !run.sending
      ? () => {
          focusNoticeFallback()
          const sent = live.mute(run.pending!.body.items.map((item) => item.tcId))
          void sendAndPresent(client, user, run.pending!, reloadSession, true).then((items) => {
            sent()
            if (!items?.length) return
            const first = firstAccepted(items)
            if (first) focusAccepted(first)
            showAccepted(items)
          })
        }
      : undefined
  const notice = run.notice && (
    <Alert id="run-notice" variant="warning">
      <div className="flex items-start justify-between gap-2">
        <p className="font-medium">{run.notice.title}</p>
        <Button
          type="button"
          variant="ghost"
          size="icon-xs"
          aria-label="추가하지 못한 TC 안내 닫기"
          onClick={() => {
            focusNoticeFallback()
            run.update({ notice: null })
          }}
        >
          <X aria-hidden="true" />
        </Button>
      </div>
      {run.notice.groups.length > 0 && (
        <ul className="flex max-h-[30dvh] flex-col gap-1.5 overflow-auto">
          {run.notice.groups.map((group) => (
            <li key={group.text} className="flex flex-col gap-0.5">
              <span className="font-mono">{group.keys.join(', ')}</span>
              <span>
                <Reason text={group.text} link={group.link} />
              </span>
            </li>
          ))}
        </ul>
      )}
    </Alert>
  )
  const gateNoticed = !!gate && !!run.notice?.groups.some((group) => group.code === gate.code)

  const list = (split: boolean) => (
    <section
      aria-label="회차 TC"
      className={cn(
        'bg-card flex min-h-0 min-w-0 flex-1 flex-col [@media(height<600px)]:overflow-auto',
        viewMode === 'grid' && !split && '@container/round-grid',
      )}
    >
      <header className="@container flex flex-col gap-2 border-b px-4 py-2">
        {/* 선택이 바뀔 때 아래 목록이 밀리지 않도록 도구줄과 제목이 한 줄을 공유한다. */}
        <div className="has-[>h2:focus]:outline-ring grid min-h-9 grid-cols-[auto_auto_auto_1fr_auto] items-center gap-y-1 has-[>h2:focus]:outline-2 has-[>h2:focus]:outline-offset-2">
          <div className="col-[1] row-[1] mr-2">
            <ViewToggle
              view={viewMode}
              change={(next) => {
                if (next === 'table' && viewMode !== next && area.current) {
                  tableScrollTop.current = area.current.scrollTop
                  area.current.scrollLeft = 0
                }
                setViewMode(next)
                storeView(user, next)
              }}
            />
          </div>
          <h2 ref={heading} tabIndex={-1} className="sr-only col-[2] row-[1]">
            TC 목록
          </h2>
          {barShown && (
            <Toolbar
              count={selected.length}
              reason={inNotice ? null : reason}
              suffix={reason?.profile && others ? otherProfileHint : ''}
              disabled={!!reason || held}
              describedBy={inNotice ? 'run-notice' : disconnected ? connectionNoticeId : undefined}
              trigger={trigger}
              fallback={heading}
              status={covering ? '' : status}
              recheck={covering ? undefined : recheck}
              offlineBlocked={offlineOnly && !reason}
              execute={() => setTargets({ ids: selected, invoker: 'toolbar' })}
              clear={() => {
                roundHeading.current?.focus()
                range.reset()
                run.update({ selected: [] })
              }}
            />
          )}
          <div className="col-[5] row-[1] flex min-w-0 justify-end">{add}</div>
        </div>
        <RoundSummaryLines row={row} grid={viewMode === 'grid'} />
      </header>
      {!covering && notice && <div className="px-4 py-2">{notice}</div>}
      <div
        ref={area}
        data-scroll-restoration-id="round-cases"
        className={cn(
          'min-h-0 flex-1 scroll-pt-10 overflow-y-auto [&_[data-slot=table-container]]:overflow-visible [@media(height<600px)]:flex-none [@media(height<600px)]:overflow-y-visible',
          viewMode === 'grid'
            ? 'scroll-pr-4 scroll-pl-63 overflow-x-auto @max-[448px]/round-grid:scroll-pl-42 [@media(height<600px)]:overflow-x-visible'
            : 'overflow-x-hidden [@media(height<600px)]:overflow-x-clip',
        )}
      >
        {cases.length && viewMode === 'grid' ? (
          <RunGrid
            user={user}
            no={row.roundNo}
            cases={cases}
            selected={selected}
            select={selectAll}
            press={press}
            opened={shown ? { tcId: shown.tcId, col: attemptNo } : null}
            open={(tcKey, no) =>
              void navigate({ ...runLink(row.roundNo, tcKey, no), replace: true }).then(() =>
                panelTitle.current?.focus(),
              )
            }
          />
        ) : cases.length ? (
          <RunTable
            user={user}
            no={row.roundNo}
            cases={cases}
            selected={selected}
            select={selectAll}
            press={press}
            opened={shownId}
            covering={covering}
            links={links}
          />
        ) : (
          <EmptyNotice
            icon={InboxIcon}
            title="회차에 추가된 TC가 없습니다."
            description="테스트할 TC를 추가하세요."
            bordered={false}
          />
        )}
      </div>
    </section>
  )

  return (
    <div className="contents" {...lockFocus}>
      <header className="bg-card flex min-w-0 flex-col gap-1.5 border-b px-6 py-4">
        {head}
        {!finalized && row.canWriteRounds && (
          <MyProfileField
            view={view}
            choice={choice}
            disconnected={disconnected}
            saving={saving}
            status={profile.state.status}
            block={fieldBlock?.profile ? fieldBlock : null}
            spoken={spoken}
            others={others}
            change={(value) => {
              if (!blockWrite()) void profile.save(value)
            }}
          />
        )}
      </header>
      <SplitView
        user={user}
        full={full}
        list={list}
        onCovering={setCovering}
        onNarrow={setNarrowCovered}
        detail={
          shown && (
            <RunPanel
              key={shown.tcId}
              user={user}
              project={project.id}
              roundId={row.roundId}
              projectSeq={row.projectSeq}
              tc={shown}
              attemptNo={attemptNo}
              tab={tab}
              full={full}
              hideFull={narrowCovered}
              title={panelTitle}
              canWriteRounds={row.canWriteRounds}
              choose={(next) => void navigate({ ...runLink(row.roundNo, shown.tcKey, next, tab), replace: true })}
              changeTab={(next) =>
                void navigate({
                  ...runLink(row.roundNo, shown.tcKey, attemptNo, next),
                  replace: true,
                  ignoreBlocker: true,
                })
              }
              toggleFull={() => setFull(!full)}
              close={closePanel}
              toInbox={!!fromInbox}
              notices={
                covering && (status || notice) ? (
                  <>
                    {status && (
                      <div className="flex flex-wrap items-center gap-2">
                        <PendingResult status={status} recheck={recheck} />
                      </div>
                    )}
                    {notice}
                  </>
                ) : null
              }
              execute={
                finalized ? null : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    ref={panelTrigger}
                    disabled={!!gate || held}
                    aria-describedby={gateNoticed ? 'run-notice' : gate ? 'run-panel-block' : undefined}
                    onClick={() => setTargets({ ids: [shown.tcId], invoker: 'panel' })}
                    {...(offlineOnly && !gate ? offlineButton('outline') : undefined)}
                  >
                    이 TC 실행
                  </Button>
                )
              }
              blocked={
                finalized || !gate || gateNoticed ? null : (
                  <p id="run-panel-block" className="text-muted-foreground text-xs leading-4">
                    <Reason text={gate.text + (gate.profile && others ? otherProfileHint : '')} link={gate.link} />
                  </p>
                )
              }
            />
          )
        }
      />
      {targets && (
        <RunDialog
          row={row}
          user={user}
          project={project}
          selected={targets.ids}
          fromSelection={targets.invoker === 'toolbar'}
          refresh={refresh}
          close={() => setTargets(null)}
          accept={(items) => {
            accepted.current = firstAccepted(items) ?? null
            showAccepted(items)
          }}
          restore={() => {
            const item = accepted.current
            accepted.current = null
            if (item) return focusAccepted(item)
            const button = targets.invoker === 'panel' ? panelTrigger.current : trigger.current
            const next = targets.invoker === 'panel' ? panelTitle.current : heading.current
            ;(button && !button.disabled ? button : next)?.focus()
          }}
        />
      )}
    </div>
  )
}

function PendingResult({ status, recheck }: { status: string; recheck?: () => void }) {
  const { offlineButton } = useServerConnection()
  return (
    <>
      <span role="status" className="text-muted-foreground text-xs">
        {status}
      </span>
      {recheck && (
        <Button type="button" variant="ghost" onClick={recheck} {...offlineButton('ghost')}>
          결과 다시 확인
        </Button>
      )}
    </>
  )
}

function Toolbar({
  count,
  reason,
  suffix,
  disabled,
  describedBy,
  trigger,
  fallback,
  status,
  recheck,
  offlineBlocked,
  execute,
  clear,
}: {
  count: number
  reason: { text: string; link: RunBlock['link'] } | null
  suffix: string
  disabled: boolean
  describedBy?: string
  trigger: RefObject<HTMLButtonElement | null>
  fallback: RefObject<HTMLElement | null>
  status: string
  recheck?: () => void
  offlineBlocked: boolean
  execute: () => void
  clear: () => void
}) {
  const id = useId()
  const { offlineButton } = useServerConnection()
  // 연결만 끊긴 버튼은 누를 수 없어도 초점은 받는다.
  const off = disabled && !offlineBlocked
  const pending = !!status || !!recheck
  // 확인 창은 닫히며 「실행」에 초점을 돌려주는데, 접수 결과는 그 뒤에 도착할 수 있다.
  useLayoutEffect(() => {
    if (off && document.activeElement === trigger.current) fallback.current?.focus()
  }, [off, trigger, fallback])
  useLayoutEffect(() => {
    const button = trigger.current
    const target = fallback.current
    return () => {
      if (document.activeElement === button) target?.focus()
    }
  }, [trigger, fallback])
  return (
    <>
      <div className="col-[3] row-[1] mr-2 flex items-center gap-2 text-sm">
        <strong className="whitespace-nowrap">{count}개 선택</strong>
        <IconButton label="선택 해제" size="icon" onClick={clear}>
          <X aria-hidden="true" />
        </IconButton>
        <Button
          type="button"
          variant="outline"
          ref={trigger}
          disabled={off}
          aria-describedby={reason ? id : describedBy}
          onClick={execute}
          {...(offlineBlocked ? offlineButton('outline') : undefined)}
        >
          실행
        </Button>
      </div>
      {/* 낭독 영역은 비어 있어도 남겨 둔다. 줄을 나누는 기준은 목록 제목과 안내 상자의 최소 폭이 함께 들어가는 너비다. */}
      <div
        className={
          pending || reason
            ? cn(
                'col-[1/-1] row-[2] flex min-w-0 flex-wrap items-center gap-2',
                pending
                  ? '@min-[45rem]:col-[4] @min-[45rem]:row-[1] @min-[45rem]:mr-2 @min-[45rem]:min-w-72'
                  : '@min-[38rem]:col-[4] @min-[38rem]:row-[1] @min-[38rem]:mr-2 @min-[38rem]:min-w-44',
              )
            : 'sr-only'
        }
      >
        {reason && (
          <p
            id={id}
            role="status"
            className="text-muted-foreground min-w-0 flex-[1_1_11rem] text-xs leading-4 [&_a]:text-xs [&_a]:leading-4"
          >
            <Reason text={reason.text + suffix} link={reason.link} />
          </p>
        )}
        <div className={pending ? 'flex min-w-0 flex-wrap items-center gap-2' : 'sr-only'}>
          <PendingResult status={status} recheck={recheck} />
        </div>
      </div>
    </>
  )
}
