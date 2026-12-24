// 표와 상세가 같이 쓰는 상태·판정 표시다. 진행 중인 것은 아이콘과 글자로, 끝난 결과는 배지로 보인다.
import { CircleCheck, Clock, Play, Square, TriangleAlert } from 'lucide-react'

import type { Attempt, VerdictCode } from '@/api/schema.gen'
import { Badge } from '@/ui/badge'

import {
  type AttemptState,
  attemptState,
  shortWait,
  stateLabels,
  type StepOutcome,
  stepOutcomeLabels,
} from './attempt-rules'

const progress: Partial<Record<AttemptState, { icon: typeof Clock; tone: string; filled?: boolean }>> = {
  waiting: { icon: Clock, tone: 'text-muted-foreground' },
  starting: { icon: Clock, tone: 'text-link' },
  running: { icon: Play, tone: 'text-link' },
  stop_requested: { icon: Square, tone: 'text-link', filled: true },
  stop_delivery_pending: { icon: Square, tone: 'text-link', filled: true },
  stop_terminating: { icon: Square, tone: 'text-link', filled: true },
  stop_evidence_pending: { icon: Square, tone: 'text-link', filled: true },
  recorded: { icon: CircleCheck, tone: 'text-muted-foreground' },
}

const badgeVariants: Partial<Record<AttemptState, 'danger' | 'neutral'>> = {
  not_started: 'danger',
  aborted: 'danger',
  cancelled: 'neutral',
}

export function StatusMark({ attempt }: { attempt: Attempt }) {
  const state = attemptState(attempt)
  const mark = progress[state]
  if (!mark) return <Badge variant={badgeVariants[state] ?? 'danger'}>{stateLabels[state]}</Badge>
  const Icon = mark.icon
  return (
    <span className={`inline-flex items-center gap-1 text-xs leading-4 font-medium whitespace-nowrap ${mark.tone}`}>
      <Icon className="size-3.5" aria-hidden="true" fill={mark.filled ? 'currentColor' : 'none'} />
      {stateLabels[state]}
    </span>
  )
}

/** 표의 상태 아래에 두는 대기 사유와 「PC 확인 필요」다. */
export function WaitLine({ attempt }: { attempt: Attempt }) {
  const item = attempt.exitUnconfirmed
    ? { text: 'PC 확인 필요', act: true }
    : attempt.status === 'waiting'
      ? shortWait(attempt)
      : undefined
  if (!item) return null
  if (!item.act) return <p className="text-muted-foreground text-xs leading-4">{item.text}</p>
  return (
    <p className="text-warning-foreground flex items-center gap-1 text-xs leading-4 font-medium">
      <TriangleAlert className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="sr-only">조치 필요 · </span>
      {item.text}
    </p>
  )
}

const verdicts = {
  PASS: { label: 'PASS', variant: 'success' },
  FAIL: { label: 'FAIL', variant: 'danger' },
  BLOCKED: { label: 'BLOCKED', variant: 'neutral' },
  INCONCLUSIVE: { label: 'UNCLEAR', variant: 'inconclusive' },
} as const

export function VerdictMark({ verdict }: { verdict: VerdictCode }) {
  const { label, variant } = verdicts[verdict]
  return <Badge variant={variant}>{label}</Badge>
}

const outcomeTones = { passed: 'success', failed: 'danger', blocked: 'neutral' } as const

export function OutcomeMark({ outcome }: { outcome: StepOutcome }) {
  if (outcome === 'not_run') {
    return <span className="text-muted-foreground text-xs leading-4">{stepOutcomeLabels[outcome]}</span>
  }
  return <Badge variant={outcomeTones[outcome]}>{stepOutcomeLabels[outcome]}</Badge>
}
