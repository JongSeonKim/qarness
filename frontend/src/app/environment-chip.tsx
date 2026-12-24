import { Link } from '@tanstack/react-router'
import { cn } from 'cn'
import { useState } from 'react'

import type { EnvironmentView } from '@/api/schema.gen'
import {
  chipContent,
  connectionState,
  type EnvironmentTone,
  isolationIssue,
  reviewRoleLabel,
  runState,
  runVerdict,
  tcRoleLabel,
  unknownValue,
} from '@/domain/environment'
import { useEnvironment } from '@/domain/environment-context'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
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
        <dd>{view.lastSeenAt ? formatDateTime(view.lastSeenAt) : unknownValue}</dd>
        <dt className="text-muted-foreground">실행 기본</dt>
        <dd>{tcRoleLabel(view)}</dd>
        <dt className="text-muted-foreground">검토 기본</dt>
        <dd>{reviewRoleLabel(view)}</dd>
      </dl>
      {(issue !== null || blocked) && <p className="text-sm leading-5">{issue?.message ?? runVerdict(view).text}</p>}
    </>
  )
}

/** 상단 막대의 실행 환경 칩이다. */
export function EnvironmentChip({ announce }: { announce: boolean }) {
  const { view, pending, disconnected } = useEnvironment()
  const [open, setOpen] = useState(false)
  if (pending && !disconnected) return null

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
      <span aria-live="polite" className="sr-only">
        {announce ? content.announcement : ''}
      </span>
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
