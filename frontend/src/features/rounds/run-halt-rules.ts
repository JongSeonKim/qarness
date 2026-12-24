/** 실행 취소·중단 확인 창의 대상과 거절 문장이다. */
export type HaltKind = 'cancel' | 'stop'

export interface HaltTarget {
  runId: string
  attemptNo: number
  tcKey: string
  tcName: string
  requesterId: string
  requesterName: string
  deviceName: string | null
}

export interface HaltRejection {
  runId: string
  kind: HaltKind
  code: string
}

export const haltRefusalCodes: Record<HaltKind, Set<string>> = {
  cancel: new Set(['ATTEMPT_CHANGED', 'ALREADY_ENDED', 'USE_STOP']),
  stop: new Set(['ATTEMPT_CHANGED', 'ALREADY_ENDED', 'STOP_REQUESTED']),
}

/** 거절 종류와 그릴 때의 판정 유무로 문장과 색을 고른다. */
export function haltRefusal(
  kind: HaltKind,
  code: string,
  judged: boolean,
): { tone: 'warning' | 'neutral'; text: string } | null {
  if (code === 'ATTEMPT_CHANGED') {
    return { tone: 'warning', text: '그사이 이 TC의 새 시도가 생겼습니다. 확인한 뒤 다시 요청하세요.' }
  }
  if (kind === 'cancel') {
    if (code === 'USE_STOP') {
      return { tone: 'warning', text: '이미 시작되어 취소하지 않았습니다. 멈추려면 「실행 중단」을 누르세요.' }
    }
    if (code === 'ALREADY_ENDED') {
      return { tone: 'warning', text: '이미 끝난 실행이라 취소하지 않았습니다.' }
    }
    return null
  }
  if (code === 'STOP_REQUESTED') {
    return { tone: 'warning', text: '이미 중단을 요청한 실행입니다.' }
  }
  if (code === 'ALREADY_ENDED') {
    return judged
      ? { tone: 'neutral', text: '이미 판정이 기록되어 중단하지 않았습니다.' }
      : { tone: 'warning', text: '이미 끝난 실행이라 중단하지 않았습니다.' }
  }
  return null
}
