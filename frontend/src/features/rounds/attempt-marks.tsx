// 회차 화면에서만 쓰는 표시다. 상태·판정 표시는 `domain/attempt-marks`를 쓴다.
import type { Attempt } from '@/api/schema.gen'
import { ActionLine } from '@/domain/attempt-marks'
import { checkPcLabel } from '@/domain/attempt-state'
import { Badge } from '@/ui/badge'

import { actorName, shortWait, type StepOutcome, stepOutcomeLabels } from './attempt-rules'

/** 표의 상태 아래에 두는 대기 사유와 「PC 확인 필요」다. */
export function WaitLine({ attempt, mine }: { attempt: Attempt; mine: boolean }) {
  const item = attempt.exitUnconfirmed
    ? { text: actorName(checkPcLabel, mine), act: true }
    : attempt.status === 'waiting'
      ? shortWait(attempt, mine)
      : undefined
  if (!item) return null
  if (!item.act) return <p className="text-muted-foreground text-xs leading-4">{item.text}</p>
  // 다른 사람이 로그인하거나 PC를 확인할 일은 「조치 필요」로 읽지 않는다.
  const theirs = !mine && (!!attempt.exitUnconfirmed || attempt.waitReason === 'login')
  return <ActionLine text={item.text} silent={theirs} />
}

const outcomeTones = { passed: 'success', failed: 'danger', blocked: 'neutral' } as const

export function OutcomeMark({ outcome }: { outcome: StepOutcome }) {
  if (outcome === 'not_run') {
    return <span className="text-muted-foreground text-xs leading-4">{stepOutcomeLabels[outcome]}</span>
  }
  return <Badge variant={outcomeTones[outcome]}>{stepOutcomeLabels[outcome]}</Badge>
}
