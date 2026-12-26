const paintTime = 500
const ownPaintTime = 3_000
const flashGap = 5_000

export function createHighlightGate() {
  let openUntil = 0
  const own = new Map<string, number>()
  const flashed = new Map<string, number>()

  function reading() {
    openUntil = Number.POSITIVE_INFINITY
  }

  function painting() {
    if (openUntil === Number.POSITIVE_INFINITY) openUntil = Date.now() + paintTime
  }

  function close() {
    openUntil = 0
  }

  // 쓰기 응답보다 신호가 먼저 올 수 있어 요청 전에 본인의 변경을 표시한다.
  function mute(ids: string[]) {
    ids.forEach((id) => own.set(id, Number.POSITIVE_INFINITY))
    return () => ids.forEach((id) => own.set(id, Date.now() + ownPaintTime))
  }

  function takeFlash(cell: string, ids: string[]) {
    const now = Date.now()
    if (now > openUntil) return false
    if (ids.some((id) => (own.get(id) ?? 0) >= now)) return false
    if (now - (flashed.get(cell) ?? Number.NEGATIVE_INFINITY) < flashGap) return false
    flashed.set(cell, now)
    return true
  }

  return { reading, painting, close, mute, takeFlash }
}
