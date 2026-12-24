// S6의 「내 회차 프로필」, 선택 도구줄, 접수 안내와 TC 표다.
import { useQueryClient } from '@tanstack/react-query'
import { Ban, CircleCheck, Clock, InboxIcon, Play, X } from 'lucide-react'
import { type ReactNode, type RefObject, useId, useLayoutEffect, useRef, useState } from 'react'

import type { detail } from '@/api/rounds'
import type { RoundView, RoundViewCase } from '@/api/schema.gen'
import { unknownValue } from '@/domain/environment'
import { connectionNoticeId, useEnvironment } from '@/domain/environment-context'
import { EnvironmentLinkView } from '@/domain/environment-link'
import { Alert } from '@/ui/alert'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { EmptyNotice } from '@/ui/empty-notice'
import { SectionCard } from '@/ui/section-card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'
import { toggleOnEnter } from '@/ui/toggle-on-enter'

import { MyProfileField } from './my-profile'
import { RunDialog } from './run-dialog'
import { Reason } from './run-parts'
import { sendAndPresent, useRunState } from './run-request'
import { hasOtherProfile, inFlight, latestAttempt, noChange, profileBlock, type RunBlock, runBlock } from './run-rules'
import type { Scope } from './screen'
import { toggle } from './search'
import { useLockFocus } from './use-lock-focus'
import { useProfileSave } from './use-profile-save'

type Row = RoundView & { canWriteRounds: boolean }

const statuses = {
  waiting: { label: '대기', icon: Clock },
  running: { label: '실행 중', icon: Play },
  recorded: { label: '판정 제출', icon: CircleCheck },
  aborted: { label: '중단', icon: Ban },
}

function Status({ tc }: { tc: RoundViewCase }) {
  const latest = latestAttempt(tc)
  if (!latest) return <span className="text-muted-foreground">미실행</span>
  const { label, icon: Icon } = statuses[latest.status]
  return (
    <span className="inline-flex items-center gap-1 whitespace-nowrap">
      <Icon className="size-4" aria-hidden="true" />
      {label}
    </span>
  )
}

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
  const [open, setOpen] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)

  const finalized = row.phase === 'finalized'
  const lockFocus = useLockFocus(`${row.phase}/${row.canWriteRounds}`, heading)
  const cases = row.cases ?? []
  const selected = run.selected.filter((id) => cases.some((tc) => tc.tcId === id))
  const barShown = !finalized && (selected.length > 0 || !!run.pending)

  let reason: RunBlock | { text: string; link: null; code?: string; profile: false } | null = null
  let held = false
  const note = (text: string) => ({ text, link: null, profile: false as const })
  if (!row.canWriteRounds) reason = note(noChange)
  else if (disconnected || run.pending) held = true
  else if (!cases.some((tc) => selected.includes(tc.tcId) && !inFlight(tc)))
    reason = note('선택한 TC가 모두 대기 중이거나 실행 중입니다.')
  else if (saving) reason = note('프로필을 저장하는 중입니다.')
  else if (!view) {
    if (loading) held = true
    else reason = note(unknownValue)
  } else reason = runBlock(view, choice, row.accountTargets ?? [])
  const others = !!view && hasOtherProfile(view, choice)

  const fieldBlock = view && !saving ? profileBlock(view, choice) : null
  // 접수 안내가 같은 사유를 말하면 도구줄에서는 적지 않고 그 안내를 가리킨다.
  const inNotice = !!reason && !!run.notice?.groups.some((group) => group.code === reason.code)
  const spoken = barShown && !!reason?.profile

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
            suffix={reason?.profile && others ? ' 「내 회차 프로필」에서 다른 프로필을 고르세요.' : ''}
            disabled={!!reason || held}
            describedBy={disconnected ? connectionNoticeId : inNotice ? 'run-notice' : undefined}
            trigger={trigger}
            fallback={heading}
            status={run.pending ? (run.sending ? '처리 중' : '요청 결과를 확인하는 중입니다.') : ''}
            recheck={
              run.pending && !run.sending
                ? () => {
                    heading.current?.focus()
                    void sendAndPresent(client, user, run.pending!, true)
                  }
                : undefined
            }
            offline={disconnected}
            execute={() => setOpen(true)}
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
          <Table flush aria-label="TC 목록" className="min-w-[440px] table-fixed">
            <TableHeader>
              <TableRow>
                {!finalized && <TableHead className="w-12">선택</TableHead>}
                <TableHead className="w-24">TC 키</TableHead>
                <TableHead>이름</TableHead>
                <TableHead className="w-20">시도 수</TableHead>
                <TableHead className="w-28">실행 상태</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {cases.map((tc) => (
                <TableRow key={tc.tcId} data-state={!finalized && selected.includes(tc.tcId) ? 'selected' : undefined}>
                  {!finalized && (
                    <TableCell>
                      <Checkbox
                        className="relative block before:absolute before:-inset-1 before:content-['']"
                        onKeyDown={toggleOnEnter}
                        aria-label={`${tc.tcKey} ${tc.name}`}
                        checked={selected.includes(tc.tcId)}
                        onCheckedChange={() => run.update({ selected: toggle(selected, tc.tcId) })}
                      />
                    </TableCell>
                  )}
                  <TableCell className="whitespace-normal">{tc.tcKey}</TableCell>
                  <TableCell className="whitespace-normal">{tc.name}</TableCell>
                  <TableCell>{tc.attempts.length}</TableCell>
                  <TableCell>
                    <Status tc={tc} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <EmptyNotice
            icon={InboxIcon}
            title="회차에 추가된 TC가 없습니다."
            description="테스트할 TC를 추가하세요."
            bordered={false}
          />
        )}
      </SectionCard>
      {open && (
        <RunDialog
          row={row}
          user={user}
          project={project}
          selected={selected}
          refresh={refresh}
          close={() => setOpen(false)}
          restore={() => {
            const button = trigger.current
            ;(button && !button.disabled ? button : heading.current)?.focus()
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
