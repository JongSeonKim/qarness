// 서버의 건수는 겹쳐 있어(running ⊇ stopping ⊇ unconfirmed) 화면에서 나눈다. 목록과 상세가 같이 쓴다.
import type { RoundSummary } from '@/api/schema.gen'
import { checkPcLabel, verdictLabels } from '@/domain/attempt-state'

type Item = [label: string, count: number]

/** 최신 시도의 진행 건수다. `ended`는 「끝남」을 따로 세는 상세의 요약 줄에서만 넣는다. */
export function progressItems(summary: RoundSummary, { ended = false } = {}): Item[] {
  return [
    ['대기', summary.waiting],
    ['실행 중', summary.running - summary.stopping],
    ['중단하는 중', summary.stopping - summary.unconfirmed],
    [checkPcLabel, summary.unconfirmed],
    ...(ended ? [['끝남', summary.ended] satisfies Item] : []),
    ['미실행', summary.unexecuted],
  ]
}

/** 최신 시도의 판정 건수다. 판정 없이 끝난 것은 취소·시작 못 함·중단이다. */
export function verdictItems({ ended, verdictCounts }: RoundSummary): Item[] {
  const verdicts = Object.entries(verdictLabels).map(([code, label]): Item => {
    return [label, verdictCounts[code as keyof typeof verdictCounts]]
  })
  const judged = verdicts.reduce((total, [, count]) => total + count, 0)
  return [...verdicts, ['판정 없이 끝남', ended - judged]]
}

/** 0건인 항목은 적지 않는다. */
export function countLine(items: Item[]) {
  return items
    .filter(([, count]) => count)
    .map(([label, count]) => `${label} ${count}`)
    .join(' · ')
}
