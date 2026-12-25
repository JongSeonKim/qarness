// S6·S7·S8이 같이 쓰는 상태·판정 표시다. 진행 중인 것은 아이콘과 글자로, 끝난 결과는 배지로 보인다.
import { CircleCheck, Clock, Play, Square, TriangleAlert } from 'lucide-react'

import type { Attempt, VerdictCode } from '@/api/schema.gen'
import { Badge } from '@/ui/badge'

import { type AttemptState, attemptState, stateLabels } from './attempt-state'

interface Mark {
  icon: typeof Clock
  tone: string
  filled?: boolean
}

const stopping: Mark = { icon: Square, tone: 'text-link', filled: true }

const progress: Partial<Record<AttemptState, Mark>> = {
  waiting: { icon: Clock, tone: 'text-muted-foreground' },
  starting: { icon: Clock, tone: 'text-link' },
  running: { icon: Play, tone: 'text-link' },
  stop_requested: stopping,
  stop_delivery_pending: stopping,
  stop_terminating: stopping,
  stop_evidence_pending: stopping,
  recorded: { icon: CircleCheck, tone: 'text-muted-foreground' },
}

export function StateMark({ state }: { state: AttemptState }) {
  const mark = progress[state]
  if (!mark) return <Badge variant={state === 'cancelled' ? 'neutral' : 'danger'}>{stateLabels[state]}</Badge>
  const Icon = mark.icon
  return (
    <span className={`inline-flex items-center gap-1 text-xs leading-4 font-medium whitespace-nowrap ${mark.tone}`}>
      <Icon className="size-3.5" aria-hidden="true" fill={mark.filled ? 'currentColor' : 'none'} />
      {stateLabels[state]}
    </span>
  )
}

export function StatusMark({ attempt }: { attempt: Attempt }) {
  return <StateMark state={attemptState(attempt)} />
}

/** 종료를 확인하지 못한 실행의 문구다. */
export const exitUnconfirmedText = 'PC 확인 필요'

/** 사람이 확인해야 하는 것을 알리는 줄이다. */
export function ActionLine({ text }: { text: string }) {
  return (
    <p className="text-warning-foreground flex items-center gap-1 text-xs leading-4 font-medium">
      <TriangleAlert className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="sr-only">조치 필요 · </span>
      {text}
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
