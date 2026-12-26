// S6의 회차 머리, 요약, 선택 도구줄, 접수 안내, 격자·표와 실행 상세(S7)를 둔다.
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
  /** 회차 머리의 상태·이름·담당자·회차 정보다. 「내 회차 프로필」이 그 아래에 온다. */
  head: ReactNode
  row: RoundDetailRow
  config: ReturnType<typeof detail>
  /** 실행 주소가 잘못됐을 때 초점을 둘 회차 제목이다. */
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
  /** 확인 창이 실행할 TC다. 창을 닫았으면 없다. */
  const [targets, setTargets] = useState<{ ids: string[]; invoker: 'toolbar' | 'panel' } | null>(null)
  // 고른 적이 없으면 진행 중은 격자, 끝난 회차는 표다. 열린 화면에서 상태가 바뀌어도 그대로 둔다.
  const [viewMode, setViewMode] = useState<RoundViewMode>(
    () => storedView(user) ?? (row.phase === 'in_progress' ? 'grid' : 'table'),
  )
  /** 격자와 표를 담은 영역이다. */
  const area = useRef<HTMLDivElement>(null)
  // WebKit은 격자를 표로 바꿀 때 목록의 세로 위치도 잃을 수 있다.
  const tableScrollTop = useRef<number | null>(null)
  useLayoutEffect(() => {
    const top = tableScrollTop.current
    tableScrollTop.current = null
    if (top !== null && area.current) area.current.scrollTop = top
  }, [viewMode])
  /** 선택 도구줄과 접수 안내가 초점을 맡기는 자리다. */
  const heading = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const panelTrigger = useRef<HTMLButtonElement>(null)
  const panelTitle = useRef<HTMLHeadingElement>(null)
  const links = useRef(new Map<string, HTMLAnchorElement>())
  /** 상세가 목록을 덮었는지다. 덮였으면 접수 안내를 상세가 보인다. */
  const [covering, setCovering] = useState(false)
  /** 폭이 좁아 상세가 목록을 덮었는지다. 이때는 전체 화면 버튼을 숨긴다. */
  const [narrowCovered, setNarrowCovered] = useState(false)
  /** 접수한 뒤 초점을 둘 TC다. 첫 시도의 이름과 새 시도의 칸은 다시 읽어야 누를 수 있다. */
  const accepted = useRef<BatchResultItem | null>(null)
  const waitingLink = useRef<BatchResultItem | null>(null)
  /** 접수해 아직 회차 목록에 반영되지 않은 새 시도로 옮기는 중이다. */
  const acceptedRun = useRef<{ tcKey: string; attempt: string } | null>(null)

  const finalized = row.phase === 'finalized'
  const lockFocus = useLockFocus(`${row.phase}/${row.canWriteRounds}`, covering ? panelTitle : heading)
  const cases = row.cases ?? []
  const selected = run.selected.filter((id) => cases.some((tc) => tc.tcId === id))
  const barShown = !finalized && (selected.length > 0 || !!run.pending)
  // 표와 격자는 순서가 같아 기준을 함께 쓴다. 실행 결과를 선택에 반영하면 기준을 지운다.
  const range = useRangeSelect(
    cases.map((tc) => tc.tcId),
    [run.settledKey],
  )
  /** 전체 선택이다. */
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
  /** 상세를 닫을 때 마지막으로 보던 시도의 칸으로 돌아간다. */
  const lastAttempt = useRef(attemptNo)
  useLayoutEffect(() => {
    if (shown) lastAttempt.current = attemptNo
  })

  /** 표에서는 TC 이름, 격자에서는 그 TC의 시도 칸이다. */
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
  // 확인 창을 닫거나 접수 결과를 받은 뒤의 처리가 그때의 화면을 보게 한다.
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

  // 상세를 열면 제목으로, 닫으면 표는 마지막으로 본 TC의 이름으로, 격자는 보던 시도의 칸으로 초점을 옮긴다.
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

  /** 새로 대기열에 들어간 TC로 초점을 옮긴다. 목록이 상세에 덮였으면 상세 제목으로 옮긴다. */
  function focusAccepted(item: BatchResultItem) {
    if (latest.current.covering) return panelTitle.current?.focus()
    const target = caseTarget(item.tcId, item.attemptNo)
    if (target) return focusCase(target)
    waitingLink.current = item
    heading.current?.focus()
  }

  /** 접수한 TC 가운데 목록에서 가장 위의 것이다. */
  const firstAccepted = (items: BatchResultItem[]) =>
    cases.flatMap((tc) => items.filter((item) => item.tcId === tc.tcId))[0]

  /** 상세를 연 TC가 대기열에 들어갔으면 새 시도를 읽은 뒤 그 시도를 보인다. */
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
  // 메뉴와 창이 먼저 Esc를 받는다. 전체 화면을 나누어 보기로 돌린 다음 상세를 닫는다.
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

  /** 선택과 상관없이 실행 버튼이 막힌 사유다. `held`는 사유 없이 잠시 막는다. 서버 연결이 끊긴 것은 둘 다 아니다. */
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
  // 다른 사유 없이 서버 연결이 끊겨 막힌 실행 버튼이다.
  const offlineOnly = writeBlocked && !run.pending

  const fieldBlock = view && !saving ? profileBlock(view, choice) : null
  // 접수 안내가 같은 사유를 말하면 도구줄에서는 적지 않고 그 안내를 가리킨다.
  const inNotice = !!reason && !!run.notice?.groups.some((group) => group.code === reason.code)
  const spoken = barShown && !!reason?.profile

  // 안내와 「결과 다시 확인」은 목록 위에 두고, 목록이 덮였으면 상세의 머리 아래에 둔다.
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
  // 「이 TC 실행」이 막힌 사유를 안내가 이미 말하면 되풀이하지 않는다.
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
        {/* 선택 도구줄은 이 줄 안에 나타나 고르고 풀 때 아래 목록이 움직이지 않는다.
            목록 제목에 초점이 오면 도구줄에 초점선을 그린다. */}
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
        // 이전 방문의 목록 위치를 라우터가 되살린다.
        data-scroll-restoration-id="round-cases"
        // 화살표로 옮긴 칸이 고정한 TC 열과 열 머리에 가리지 않는다.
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
              // 격자에서 고르면 방문 기록을 더하지 않고 주소를 바꾼다.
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

/** 접수 결과를 모르는 동안의 낭독과 「결과 다시 확인」이다. */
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
  /** 「실행」이 초점을 둔 채 꺼지거나 사라지면 초점을 받는다. */
  fallback: RefObject<HTMLElement | null>
  status: string
  recheck?: () => void
  /** 서버 연결이 끊긴 것만으로 막혔다. `reason`이 비어도 다른 곳에서 말하는 사유가 있으면 아니다. */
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
      {/* 이유와 접수 결과는 함께 나올 수 있어 한 상자에 둔다. 목록이 좁아 버튼 옆에 읽을 만한 폭이 없으면
          아래 줄에서 전체 폭을 쓴다. 낭독 영역은 비어 있어도 남기되 줄을 차지하지 않는다.
          기준 폭은 상자의 최소 폭에 더해 보이는 목록 제목까지 한 줄에 들어가는 값이다. */}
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
