import { CircleCheck, Clock, Play, Square, TriangleAlert } from 'lucide-react'

import type { Attempt, VerdictCode } from '@/api/schema.gen'
import { Badge } from '@/ui/badge'

import { type AttemptState, attemptState, stateLabels, verdictLabels } from './attempt-state'

interface Mark {
  icon: typeof Clock
  tone: string
}

const stopping: Mark = { icon: Square, tone: 'text-link' }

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
      <Icon className="size-3.5" aria-hidden="true" />
      {stateLabels[state]}
    </span>
  )
}

export function StatusMark({ attempt }: { attempt: Attempt }) {
  return <StateMark state={attemptState(attempt)} />
}

export function ActionLine({ text, silent }: { text: string; silent?: boolean }) {
  return (
    <p className="text-warning-foreground flex items-center gap-1 text-xs leading-4 font-medium">
      <TriangleAlert className="size-3.5 shrink-0" aria-hidden="true" />
      {!silent && <span className="sr-only">조치 필요 · </span>}
      {text}
    </p>
  )
}

const verdictTones = { PASS: 'success', FAIL: 'danger', BLOCKED: 'neutral', INCONCLUSIVE: 'inconclusive' } as const

export function VerdictMark({ verdict }: { verdict: VerdictCode }) {
  return <Badge variant={verdictTones[verdict]}>{verdictLabels[verdict]}</Badge>
}
