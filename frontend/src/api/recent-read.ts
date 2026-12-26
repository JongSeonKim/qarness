/** 화면을 옮길 때 이 시간 안에 읽은 세션과 프로젝트 목록은 다시 읽지 않는다. */
const reuseTime = 60_000

interface ReadState {
  status: string
  isInvalidated: boolean
  dataUpdatedAt: number
}

/** 화면을 옮길 때 다시 읽어야 하는지다. 창으로 돌아올 때와 쓰기 앞뒤의 확인은 이 시간과 상관없이 읽는다. */
export function needsReread(state: ReadState) {
  return state.status !== 'success' || state.isInvalidated || Date.now() - state.dataUpdatedAt >= reuseTime
}
