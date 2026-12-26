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
