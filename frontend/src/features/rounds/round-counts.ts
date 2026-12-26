// 서버의 진행 건수는 중단 중을, 중단 중은 종료 미확인을 포함하므로 그대로 더하면 중복된다.
import type { RoundSummary } from '@/api/schema.gen'
import { checkPcLabel, stateLabels, verdictLabels } from '@/domain/attempt-state'

import { missingLabel } from './grid-cell'

type Item = [label: string, count: number]

export const noVerdictLabel = '판정 없이 끝남'

export function progressItems(summary: RoundSummary, { ended = false } = {}): Item[] {
  return [
    ['대기', summary.waiting],
    [stateLabels.running, summary.running - summary.stopping],
    [stateLabels.stop_terminating, summary.stopping - summary.unconfirmed],
    [checkPcLabel, summary.unconfirmed],
    ...(ended ? [['끝남', summary.ended] satisfies Item] : []),
    [missingLabel, summary.unexecuted],
  ]
}

export function verdictItems({ ended, verdictCounts }: RoundSummary): Item[] {
  const verdicts = Object.entries(verdictLabels).map(([code, label]): Item => {
    return [label, verdictCounts[code as keyof typeof verdictCounts]]
  })
  const judged = verdicts.reduce((total, [, count]) => total + count, 0)
  return [...verdicts, [noVerdictLabel, ended - judged]]
}

export function nonZero(items: Item[]) {
  return items.filter(([, count]) => count)
}

export function countLine(items: Item[]) {
  return nonZero(items)
    .map(([label, count]) => `${label} ${count}`)
    .join(' · ')
}
