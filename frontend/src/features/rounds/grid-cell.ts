// 격자 칸과 범례가 같이 쓰는 모양과 이름이다. 상태 이름과 대기 사유는 표가 쓰는 것을 그대로 쓴다.
import { Ban, Check, Clock, Diamond, Minus, Play, QuestionMark, Slash, Square, TriangleAlert, X } from 'lucide-react'

import type { Attempt, VerdictCode } from '@/api/schema.gen'
import { attemptState, checkPcLabel, stateLabels, verdictLabels } from '@/domain/attempt-state'

import { actorName, shortWait } from './attempt-rules'

export type CellKind =
  | 'waiting'
  | 'held'
  | 'running'
  | 'stopping'
  | 'unconfirmed'
  | VerdictCode
  | 'aborted'
  | 'not_started'
  | 'cancelled'
  | 'missing'

interface Shape {
  icon?: typeof Clock
  filled?: boolean
  tone: string
}

const danger = 'bg-danger border-danger-border text-danger-foreground'
const neutral = 'bg-neutral border-neutral-border text-neutral-foreground'

export const cellShapes: Record<CellKind, Shape> = {
  waiting: { icon: Clock, tone: 'bg-card border-border text-muted-foreground' },
  held: { icon: TriangleAlert, tone: 'bg-card border-warning-border text-warning-foreground' },
  running: { icon: Play, tone: 'bg-card border-info-border text-info-foreground' },
  stopping: { icon: Square, tone: 'bg-card border-info-border text-info-foreground' },
  unconfirmed: { icon: QuestionMark, tone: 'bg-card border-warning-border text-warning-foreground' },
  PASS: { icon: Check, tone: 'bg-success border-success-border text-success-foreground' },
  FAIL: { icon: X, tone: danger },
  BLOCKED: { icon: Ban, tone: neutral },
  INCONCLUSIVE: { icon: Diamond, tone: 'bg-inconclusive border-inconclusive-border text-inconclusive-foreground' },
  aborted: { icon: Square, filled: true, tone: danger },
  not_started: { icon: Slash, tone: danger },
  cancelled: { icon: Minus, tone: neutral },
  missing: { tone: 'bg-card border-border border-dashed' },
}

export const cellSelector = (tcId: string, col: number) => `[data-cell="${tcId}:${col}"]`

/** 고정한 TC 열과 열 머리에 가리지 않게 보인 뒤 초점을 둔다. */
export function focusCell(cell: HTMLElement) {
  cell.focus({ preventScroll: true })
  cell.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}

export const missingLabel = '미실행'

export const legend: [CellKind, string][] = [
  ['waiting', stateLabels.waiting],
  ['held', '조치가 필요한 대기'],
  ['running', stateLabels.running],
  ['stopping', stateLabels.stop_terminating],
  ['unconfirmed', checkPcLabel],
  ['PASS', verdictLabels.PASS],
  ['FAIL', verdictLabels.FAIL],
  ['BLOCKED', verdictLabels.BLOCKED],
  ['INCONCLUSIVE', `${verdictLabels.INCONCLUSIVE}(증거로 판정할 수 없음)`],
  ['aborted', stateLabels.aborted],
  ['not_started', stateLabels.not_started],
  ['cancelled', stateLabels.cancelled],
  ['missing', missingLabel],
]

/** 시도 한 건의 칸 모양과 이름의 상태 부분이다. */
export function cellState(attempt: Attempt, mine: boolean): { kind: CellKind; label: string } {
  if (attempt.exitUnconfirmed) return { kind: 'unconfirmed', label: actorName(checkPcLabel, mine) }
  const state = attemptState(attempt)
  const label = stateLabels[state]
  switch (state) {
    case 'waiting': {
      const wait = shortWait(attempt, mine)
      return wait?.act ? { kind: 'held', label: `${label} · ${wait.text}` } : { kind: 'waiting', label }
    }
    case 'starting':
    case 'running':
      return { kind: 'running', label }
    case 'recorded':
      // 판정을 낸 시도에는 판정이 있다.
      return { kind: attempt.verdict!, label: verdictLabels[attempt.verdict!] }
    case 'aborted':
    case 'not_started':
    case 'cancelled':
      return { kind: state, label }
    default:
      return { kind: 'stopping', label }
  }
}
