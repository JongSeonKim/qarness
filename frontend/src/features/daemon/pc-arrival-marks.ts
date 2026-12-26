// 이 탭에만 남긴다. 콜백이 PC를 거쳐 돌아오면 문서가 새로 열리므로 메모리에는 둘 수 없다.
const waitingKey = (userId: string) => `qarness-web:awaiting-pc:${userId}`
const signInKey = (userId: string) => `qarness-web:auto-sign-in:${userId}`

function read(key: string) {
  try {
    return sessionStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key: string, value: string | null) {
  try {
    if (value === null) sessionStorage.removeItem(key)
    else sessionStorage.setItem(key, value)
  } catch {
    // 저장이 막혀 있으면 연결을 알리지 못한다.
  }
}

export function noteAutoSignIn(userId: string, name: string | null) {
  write(signInKey(userId), name)
}

/** 이 탭이 PC의 연결을 기다리기 시작했다. 이 시각보다 앞서 읽은 상태로는 알리지 않는다. */
export function noteAwaitingPc(userId: string, since = Date.now()) {
  write(waitingKey(userId), String(since))
}

export function readPcMarks(userId: string) {
  const since = read(waitingKey(userId))
  return { since: since === null ? null : Number(since), name: read(signInKey(userId)) }
}

export function clearPcMarks(userId: string) {
  write(waitingKey(userId), null)
  write(signInKey(userId), null)
}

const requestKey = (userId: string, request: string) => `qarness-web:pairing:${userId}:${request}`

export function readRequestMark(userId: string, request: string) {
  return read(requestKey(userId, request)) as 'sent' | 'left' | null
}

export function markRequest(userId: string, request: string, mark: 'sent' | 'left') {
  write(requestKey(userId, request), mark)
}
