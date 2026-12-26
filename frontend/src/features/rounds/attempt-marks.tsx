import type { Attempt } from '@/api/schema.gen'
import { ActionLine } from '@/domain/attempt-marks'
import { checkPcLabel } from '@/domain/attempt-state'
import { Badge } from '@/ui/badge'

import { actorName, shortWait, type StepOutcome, stepOutcomeLabels } from './attempt-rules'

export function WaitLine({ attempt, mine }: { attempt: Attempt; mine: boolean }) {
  const item = attempt.exitUnconfirmed
    ? { text: actorName(checkPcLabel, mine), act: true }
    : attempt.status === 'waiting'
      ? shortWait(attempt, mine)
      : undefined
  if (!item) return null
  if (!item.act) return <p className="text-muted-foreground text-xs leading-4">{item.text}</p>
  return <ActionLine text={item.text} silent={!mine} />
}

const outcomeTones = { passed: 'success', failed: 'danger', blocked: 'neutral' } as const

export function OutcomeMark({ outcome }: { outcome: StepOutcome }) {
  if (outcome === 'not_run') {
    return <span className="text-muted-foreground text-xs leading-4">{stepOutcomeLabels[outcome]}</span>
  }
  return <Badge variant={outcomeTones[outcome]}>{stepOutcomeLabels[outcome]}</Badge>
}
