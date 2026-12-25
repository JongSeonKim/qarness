// 시도의 상태 이름이다. 서버가 보낸 값을 그대로 옮기며 다시 판정하지 않는다.
import type { Attempt, RunAbortCause, StopView, VerdictCode } from '@/api/schema.gen'

export type AttemptState =
  | 'waiting'
  | 'starting'
  | 'running'
  | 'stop_requested'
  | 'stop_delivery_pending'
  | 'stop_terminating'
  | 'stop_evidence_pending'
  | 'recorded'
  | 'not_started'
  | 'cancelled'
  | 'aborted'

export const stateLabels: Record<AttemptState, string> = {
  waiting: '실행 대기',
  starting: '시작하는 중',
  running: '실행 중',
  stop_requested: '중단 요청됨',
  stop_delivery_pending: '중단 요청 전달 대기',
  stop_terminating: '중단하는 중',
  stop_evidence_pending: '증거 올리는 중',
  recorded: '판정 제출',
  not_started: '시작 못 함',
  cancelled: '취소',
  aborted: '중단',
}

export const verdictLabels: Record<VerdictCode, string> = {
  PASS: 'PASS',
  FAIL: 'FAIL',
  BLOCKED: 'BLOCKED',
  INCONCLUSIVE: 'UNCLEAR',
}

/** 실행이 끝났는지 확인하지 못했거나 PC와 끊겨 사람이 손대야 한다. */
export const checkPcLabel = 'PC 확인 필요'

/** TC를 시작하지 않은 것이 확실한 사유다. */
export const neverStartedCauses: ReadonlySet<RunAbortCause> = new Set([
  'start_rejected',
  'not_permitted',
  'grant_lost',
  'config_mismatch',
  'spawn_failed',
])

/** 목록처럼 상태의 일부만 받는 곳도 함께 쓴다. */
export function attemptState(
  attempt: Pick<Attempt, 'status' | 'startedAt' | 'abortCause'> & { stop?: Pick<StopView, 'phase'> },
): AttemptState {
  switch (attempt.status) {
    case 'waiting':
      return 'waiting'
    case 'running': {
      switch (attempt.stop?.phase) {
        case 'requested':
          return 'stop_requested'
        case 'delivery_pending':
          return 'stop_delivery_pending'
        case 'terminating':
          return 'stop_terminating'
        case 'evidence_pending':
          return 'stop_evidence_pending'
      }
      return attempt.startedAt ? 'running' : 'starting'
    }
    case 'recorded':
      return 'recorded'
    case 'aborted':
      if (attempt.abortCause === 'waiting_cancelled') return 'cancelled'
      return attempt.abortCause && neverStartedCauses.has(attempt.abortCause) ? 'not_started' : 'aborted'
  }
}
