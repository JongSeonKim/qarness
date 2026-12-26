const reuseTime = 60_000

interface ReadState {
  status: string
  isInvalidated: boolean
  dataUpdatedAt: number
}

// 이 간격은 화면 이동에만 적용한다. 창으로 돌아오거나 쓰기 전후에 권한을 확인할 때는 건너뛰지 않는다.
export function needsReread(state: ReadState) {
  return state.status !== 'success' || state.isInvalidated || Date.now() - state.dataUpdatedAt >= reuseTime
}
