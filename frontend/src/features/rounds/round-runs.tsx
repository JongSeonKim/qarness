// S6의 「내 회차 프로필」, 선택 도구줄, 접수 안내, TC 표와 실행 상세(S7)를 둔다.
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams, useSearch } from '@tanstack/react-router'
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

import type { detail } from '@/api/rounds'
import type { RoundView } from '@/api/schema.gen'
import { unknownValue } from '@/domain/environment'
import { connectionNoticeId, useEnvironment } from '@/domain/environment-context'
import { EnvironmentLinkView } from '@/domain/environment-link'
import { Alert } from '@/ui/alert'
import { Button } from '@/ui/button'
import { EmptyNotice } from '@/ui/empty-notice'
import { SectionCard } from '@/ui/section-card'

import { MyProfileField } from './my-profile'
import { RunDialog } from './run-dialog'
import { RunPanel } from './run-panel'
import { Reason } from './run-parts'
import { sendAndPresent, useRunState } from './run-request'
import { roundLink, runLink, type RunTab } from './run-route'
import { hasOtherProfile, inFlight, noChange, profileBlock, type RunBlock, runBlock } from './run-rules'
import { RunTable } from './run-table'
import type { Scope } from './screen'
import { SplitView } from './split-view'
import { useLockFocus } from './use-lock-focus'
import { useProfileSave } from './use-profile-save'

type Row = RoundView & { canWriteRounds: boolean }

export function RoundRuns({
  row,
  user,
  project,
  config,
  refresh,
  add,
}: Scope & {
  row: Row
  config: ReturnType<typeof detail>
  refresh: () => Promise<{ data?: Row; isError: boolean }>
  add: ReactNode
}) {
  const client = useQueryClient()
  const { view, pending: loading, disconnected } = useEnvironment()
  const run = useRunState(user, row.roundId)
  const profile = useProfileSave(user, row.roundId, config)
  const saving = profile.state.status === 'saving'
  const choice = profile.state.status === 'saving' ? profile.state.value : (row.myProfiles?.tc ?? null)
  /** 확인 창이 실행할 TC다. 창을 닫았으면 없다. */
  const [targets, setTargets] = useState<{ ids: string[]; invoker: 'toolbar' | 'panel' } | null>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const panelTrigger = useRef<HTMLButtonElement>(null)
  const panelTitle = useRef<HTMLHeadingElement>(null)
  const links = useRef(new Map<string, HTMLAnchorElement>())
  const covering = useRef(false)
  /** 접수한 뒤 초점을 둘 TC다. 첫 시도의 이름은 다시 읽어야 누를 수 있다. */
  const accepted = useRef<string | null>(null)
  const waitingLink = useRef<string | null>(null)

  const finalized = row.phase === 'finalized'
  const lockFocus = useLockFocus(`${row.phase}/${row.canWriteRounds}`, heading)
  const cases = row.cases ?? []
  const selected = run.selected.filter((id) => cases.some((tc) => tc.tcId === id))
  const barShown = !finalized && (selected.length > 0 || !!run.pending)

  const navigate = useNavigate()
  const params = useParams({ strict: false })
  const tab = useSearch({ strict: false, select: (search) => (search as { tab?: RunTab }).tab }) ?? 'steps'
  const [full, setFull] = useState(false)
  const attemptNo = Number(params.attempt)
  const shown = cases.find((tc) => tc.tcKey === params.tc && tc.attempts.some((item) => item.attemptNo === attemptNo))
  const shownId = shown?.tcId ?? null
  // 확인 창을 닫은 뒤의 처리가 그때의 화면을 보게 한다.
  const latestShown = useRef(shown)
  useLayoutEffect(() => {
    latestShown.current = shown
  })

  // 상세를 열면 제목으로, 닫으면 마지막으로 본 TC의 이름으로 초점을 옮긴다.
  const previousShown = useRef<string | null>(null)
  useEffect(() => {
    const previous = previousShown.current
    previousShown.current = shownId
    if (shownId) panelTitle.current?.focus()
    else if (previous) {
      setFull(false)
      if (document.activeElement === document.body) links.current.get(previous)?.focus()
    }
  }, [shownId])

  useLayoutEffect(() => {
    const id = waitingLink.current
    if (!id) return
    const active = document.activeElement
    if (active !== heading.current && active !== document.body) waitingLink.current = null
    else if (links.current.has(id)) {
      waitingLink.current = null
      links.current.get(id)!.focus()
    }
  })

  /** 새로 대기열에 들어간 TC 이름으로 초점을 옮긴다. 목록이 상세에 덮였으면 상세 제목으로 옮긴다. */
  function focusAccepted(id: string) {
    if (covering.current) return panelTitle.current?.focus()
    const link = links.current.get(id)
    if (link) return link.focus()
    waitingLink.current = id
    heading.current?.focus()
  }

  const closePanel = () => void navigate(roundLink(row.roundNo))
  const panelOpen = !!shown
  // 메뉴와 창이 먼저 Esc를 받는다. 전체 화면을 나누어 보기로 돌린 다음 상세를 닫는다.
  const escape = useEffectEvent((event: KeyboardEvent) => {
    if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return
    event.preventDefault()
    if (full) setFull(false)
    else closePanel()
  })
  useEffect(() => {
    if (!panelOpen) return
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [panelOpen])

  /** 선택과 상관없이 실행 버튼이 막힌 사유다. `held`는 사유 없이 잠시 막는다. */
  type Gate = RunBlock | { text: string; link: null; code?: string; profile: false }
  const note = (text: string): Gate => ({ text, link: null, profile: false })
  let gate: Gate | null = null
  let held = false
  if (!row.canWriteRounds) gate = note(noChange)
  else if (disconnected || run.pending) held = true
  else if (saving) gate = note('프로필을 저장하는 중입니다.')
  else if (!view) {
    if (loading) held = true
    else gate = note(unknownValue)
  } else gate = runBlock(view, choice, row.accountTargets ?? [])
  const noneReady = !cases.some((tc) => selected.includes(tc.tcId) && !inFlight(tc))
  const reason =
    row.canWriteRounds && !disconnected && !run.pending && noneReady
      ? note('선택한 TC가 모두 대기 중이거나 실행 중입니다.')
      : gate
  const others = !!view && hasOtherProfile(view, choice)
  const otherHint = ' 「내 회차 프로필」에서 다른 프로필을 고르세요.'

  const fieldBlock = view && !saving ? profileBlock(view, choice) : null
  // 접수 안내가 같은 사유를 말하면 도구줄에서는 적지 않고 그 안내를 가리킨다.
  const inNotice = !!reason && !!run.notice?.groups.some((group) => group.code === reason.code)
  const spoken = barShown && !!reason?.profile

  const list = (
    <SectionCard>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 ref={heading} tabIndex={-1} className="text-sm leading-5 font-semibold">
          TC 목록
        </h2>
        {add}
      </div>
      {barShown && (
        <Toolbar
          count={selected.length}
          reason={inNotice ? null : reason}
          suffix={reason?.profile && others ? otherHint : ''}
          disabled={!!reason || held}
          describedBy={disconnected ? connectionNoticeId : inNotice ? 'run-notice' : undefined}
          trigger={trigger}
          fallback={heading}
          status={run.pending ? (run.sending ? '처리 중' : '요청 결과를 확인하는 중입니다.') : ''}
          recheck={
            run.pending && !run.sending
              ? () => {
                  heading.current?.focus()
                  void sendAndPresent(client, user, run.pending!, true).then((ids) => {
                    if (ids?.length) focusAccepted(ids[0]!)
                  })
                }
              : undefined
          }
          offline={disconnected}
          execute={() => setTargets({ ids: selected, invoker: 'toolbar' })}
          clear={() => {
            heading.current?.focus()
            run.update({ selected: [] })
          }}
        />
      )}
      {run.notice && (
        <Alert id="run-notice" variant="warning">
          <div className="flex items-start justify-between gap-2">
            <p className="font-medium">{run.notice.title}</p>
            <Button
              type="button"
              variant="ghost"
              size="icon-xs"
              aria-label="추가하지 못한 TC 안내 닫기"
              onClick={() => {
                heading.current?.focus()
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
      )}
      {cases.length ? (
        <RunTable
          no={row.roundNo}
          cases={cases}
          selected={selected}
          select={finalized ? undefined : (next) => run.update({ selected: next })}
          opened={shownId}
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
    </SectionCard>
  )

  return (
    <div className="contents" {...lockFocus}>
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
          change={(value) => void profile.save(value)}
        />
      )}
      <SplitView
        user={user}
        full={full}
        list={list}
        coveringRef={covering}
        detail={
          shown && (
            <RunPanel
              key={shown.tcId}
              user={user}
              project={project.id}
              roundId={row.roundId}
              tc={shown}
              attemptNo={attemptNo}
              tab={tab}
              full={full}
              title={panelTitle}
              choose={(next) => void navigate({ ...runLink(row.roundNo, shown.tcKey, next), replace: true })}
              changeTab={(next) =>
                void navigate({
                  ...runLink(row.roundNo, shown.tcKey, attemptNo, next),
                  replace: true,
                  ignoreBlocker: true,
                })
              }
              toggleFull={() => setFull(!full)}
              close={closePanel}
              execute={
                finalized ? null : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    ref={panelTrigger}
                    disabled={!!gate || held}
                    aria-describedby={gate ? 'run-panel-block' : disconnected ? connectionNoticeId : undefined}
                    onClick={() => setTargets({ ids: [shown.tcId], invoker: 'panel' })}
                  >
                    이 TC 실행
                  </Button>
                )
              }
              blocked={
                finalized || !gate ? null : (
                  <p id="run-panel-block" className="text-muted-foreground text-xs leading-4">
                    <Reason text={gate.text + (gate.profile && others ? otherHint : '')} link={gate.link} />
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
          refresh={refresh}
          close={() => setTargets(null)}
          accept={(items) => {
            const order = cases.map((tc) => tc.tcId).filter((id) => items.some((item) => item.tcId === id))
            accepted.current = order[0] ?? null
            // 상세를 연 TC를 실행했으면 새 시도를 읽은 뒤 그 시도를 보인다.
            const item = items.find((entry) => entry.tcId === latestShown.current?.tcId)
            const attempt = item?.attemptNo
            if (!attempt) return
            void refresh().then((result) => {
              const tc = latestShown.current
              const read = result.data?.cases?.find((entry) => entry.tcId === item.tcId)
              if (tc?.tcId !== item.tcId || !read?.attempts.some((entry) => entry.attemptNo === attempt)) return
              void navigate({ ...runLink(row.roundNo, tc.tcKey, attempt), replace: true })
            })
          }}
          restore={() => {
            const id = accepted.current
            accepted.current = null
            if (id) return focusAccepted(id)
            const button = targets.invoker === 'panel' ? panelTrigger.current : trigger.current
            const fallback = targets.invoker === 'panel' ? panelTitle.current : heading.current
            ;(button && !button.disabled ? button : fallback)?.focus()
          }}
        />
      )}
    </div>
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
  offline,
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
  offline: boolean
  execute: () => void
  clear: () => void
}) {
  const id = useId()
  // 확인 창은 닫히며 「실행」에 초점을 돌려주는데, 접수 결과는 그 뒤에 도착할 수 있다.
  useLayoutEffect(() => {
    if (disabled && document.activeElement === trigger.current) fallback.current?.focus()
  }, [disabled, trigger, fallback])
  useLayoutEffect(() => {
    const button = trigger.current
    const target = fallback.current
    return () => {
      if (document.activeElement === button) target?.focus()
    }
  }, [trigger, fallback])
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <strong>{count}개 선택</strong>
        <Button
          type="button"
          variant="outline"
          ref={trigger}
          disabled={disabled}
          aria-describedby={reason ? id : describedBy}
          onClick={execute}
        >
          실행
        </Button>
        <Button type="button" variant="ghost" onClick={clear}>
          선택 해제
        </Button>
        <span role="status" className="text-muted-foreground text-xs">
          {status}
        </span>
        {recheck && (
          <Button type="button" variant="ghost" disabled={offline} onClick={recheck}>
            결과 다시 확인
          </Button>
        )}
      </div>
      {reason && (
        <p id={id} role="status" className="text-muted-foreground text-xs leading-4">
          {reason.text}
          {suffix}
          {reason.link && (
            <>
              {' '}
              <EnvironmentLinkView link={reason.link} />
            </>
          )}
        </p>
      )}
    </div>
  )
}
