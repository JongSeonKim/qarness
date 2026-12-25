// 회차 상세의 격자·표 선택을 계정별로 남긴다. 저장소가 인스턴스마다 나뉜다.
export type RoundViewMode = 'grid' | 'table'

const viewKey = (user: string) => `qarness.round-view.${user}`

export function storedView(user: string): RoundViewMode | null {
  try {
    const value = localStorage.getItem(viewKey(user))
    return value === 'grid' || value === 'table' ? value : null
  } catch {
    return null
  }
}

export function storeView(user: string, view: RoundViewMode) {
  try {
    localStorage.setItem(viewKey(user), view)
  } catch {
    // 저장할 수 없으면 이번 화면에서만 쓴다.
  }
}
