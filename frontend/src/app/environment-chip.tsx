import { Link } from '@tanstack/react-router'
import { cn } from 'cn'
import { useState } from 'react'

import type { EnvironmentView } from '@/api/schema.gen'
import {
  chipContent,
  connectionState,
  type EnvironmentTone,
  isolationIssue,
  lastSeenLabel,
  reviewRoleLabel,
  runState,
  runVerdict,
  tcRoleLabel,
  unknownValue,
} from '@/domain/environment'
import { useEnvironment } from '@/domain/environment-context'
import { Button } from '@/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/ui/popover'

const dotClass: Record<EnvironmentTone, string> = {
  success: 'bg-[var(--success-dot)]',
  warning: 'bg-[var(--warning-dot)]',
  danger: 'bg-[var(--danger-dot)]',
  neutral: 'bg-[var(--neutral-dot)]',
}

const noDevice = '연결된 실행 환경이 없습니다.'

function Details({ view }: { view: EnvironmentView }) {
  const issue = isolationIssue(view)
  const blocked = view.connection === 'connected' && view.tcExecution.state === 'blocked'
  return (
    <>
      <p className="text-sm leading-5 font-semibold [overflow-wrap:anywhere]">{view.deviceName ?? unknownValue}</p>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm leading-5">
        <dt className="text-muted-foreground">상태</dt>
        <dd>{runState(view).label}</dd>
        <dt className="text-muted-foreground">PC 연결</dt>
        <dd>{connectionState(view).label}</dd>
        <dt className="text-muted-foreground">마지막 확인</dt>
        <dd>{lastSeenLabel(view)}</dd>
        <dt className="text-muted-foreground">실행 기본</dt>
        <dd>{tcRoleLabel(view)}</dd>
        <dt className="text-muted-foreground">검토 기본</dt>
        <dd>{reviewRoleLabel(view)}</dd>
      </dl>
      {(issue !== null || blocked) && <p className="text-sm leading-5">{issue?.message ?? runVerdict(view).text}</p>}
    </>
  )
}

/**
 * 상태 이름이 바뀔 때만 읽는다. 처음 읽어 온 상태는 읽지 않고, 끊김은 띠가 알리므로 돌아왔을 때의 상태만 읽는다.
 * `name`은 아직 읽는 중이면 undefined, 서버에 닿지 않으면 null이다.
 */
function useStateAnnouncement(name: string | null | undefined) {
  const [heard, setHeard] = useState<{ name: string | null | undefined; spoken: string }>({
    name: undefined,
    spoken: '',
  })
  if (name !== undefined && name !== heard.name) {
    setHeard({ name, spoken: heard.name === undefined ? '' : (name ?? '') })
  }
  return heard.spoken
}

/** 상단 막대의 실행 환경 칩이다. */
export function EnvironmentChip() {
  const { view, pending, disconnected } = useEnvironment()
  const loading = pending && !disconnected
  const spoken = useStateAnnouncement(
    disconnected ? null : loading ? undefined : view ? runState(view).label : unknownValue,
  )
  return (
    <>
      {/* 읽는 영역은 내용이 바뀌기 전부터 있어야 하므로 칩이 없을 때도 둔다. */}
      <span aria-live="polite" className="sr-only">
        {spoken}
      </span>
      {!loading && <Chip />}
    </>
  )
}

function Chip() {
  const { view, disconnected } = useEnvironment()
  const [open, setOpen] = useState(false)
  const content = chipContent(view, disconnected)
  const inside = (
    <>
      <span aria-hidden="true" className={cn('size-2 shrink-0 rounded-full', dotClass[content.tone])} />
      {/* 640px 이하에서는 짧게 보이고 전체 문구는 낭독 이름에 둔다. */}
      <span aria-hidden="true" className="max-[641px]:hidden">
        {content.long}
      </span>
      <span aria-hidden="true" className="hidden max-[641px]:inline">
        {content.short}
      </span>
    </>
  )
  const name = `실행 환경 · ${content.long}`
  // 연결한 PC가 없으면 펼쳐 보일 것이 없으므로 칩이 실행 환경 화면을 연다.
  const none = !disconnected && view?.connection === 'none'

  return (
    <>
      {none ? (
        <Button asChild variant="outline" size="sm" className="text-foreground no-underline hover:no-underline">
          <Link to="/environment" aria-label={name} title={noDevice}>
            {inside}
          </Link>
        </Button>
      ) : (
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>
            <Button variant="outline" size="sm" aria-label={name}>
              {inside}
            </Button>
          </PopoverTrigger>
          <PopoverContent
            align="end"
            sideOffset={8}
            aria-label="실행 환경"
            className="flex max-w-[340px] flex-col gap-3"
          >
            {view && !disconnected ? <Details view={view} /> : <p className="text-sm leading-5">{content.long}</p>}
            <Button asChild variant="outline" className="text-foreground no-underline hover:no-underline">
              <Link to="/environment" onClick={() => setOpen(false)}>
                실행 환경 열기
              </Link>
            </Button>
          </PopoverContent>
        </Popover>
      )}
    </>
  )
}
