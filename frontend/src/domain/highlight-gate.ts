// 바뀐 칸을 강조할지의 판단이다. 다른 곳에서 바뀌어 신호로 읽은 값만 강조한다.

/** 신호로 읽은 값이 화면에 그려지기까지 강조를 허용하는 시간이다. */
const paintTime = 500
/** 본인 요청에 답을 받은 뒤, 그 결과를 읽어 그리기까지 강조를 막는 시간이다. */
const ownPaintTime = 3_000
const flashGap = 5_000

export function createHighlightGate() {
  /** 이때까지 바뀐 값을 강조한다. 신호로 읽는 동안에는 끝이 없다. */
  let openUntil = 0
  const own = new Map<string, number>()
  const flashed = new Map<string, number>()

  /** 신호가 가리키는 값을 읽기 시작했다. */
  function reading() {
    openUntil = Number.POSITIVE_INFINITY
  }

  /** 읽기를 마쳤다. 읽은 것이 없었으면 앞의 허용 시간을 그대로 둔다. */
  function painting() {
    if (openUntil === Number.POSITIVE_INFINITY) openUntil = Date.now() + paintTime
  }

  /** 연결을 버렸다. 앞 연결의 읽기가 가져온 값은 강조하지 않는다. */
  function close() {
    openUntil = 0
  }

  /** 본인이 바꾸는 대상이다. 돌려받은 함수는 그 결과를 읽은 뒤에 부른다. */
  function mute(ids: string[]) {
    ids.forEach((id) => own.set(id, Number.POSITIVE_INFINITY))
    return () => ids.forEach((id) => own.set(id, Date.now() + ownPaintTime))
  }

  /** 값이 바뀐 칸을 강조할지 정한다. 같은 칸은 5초 안에 다시 하지 않는다. */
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
