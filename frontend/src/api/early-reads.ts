/** `index.html`이 앱의 JS를 받는 동안 먼저 보낸 조회다. */
interface EarlyRead {
  /** `X-QA-User`로 보낸 계정이다. `/me`는 계정을 알아내는 조회라 null이다. */
  user: string | null
  sentAt: number
  response: Promise<Response>
  cancel: AbortController
}

declare global {
  interface Window {
    /** 경로마다 하나씩이며, 첫 조회가 꺼내 쓰면 없어진다. */
    earlyReads?: Record<string, EarlyRead | undefined>
  }
}

/** 이보다 오래전에 보낸 조회의 답은 쓰지 않는다. */
const freshFor = 10_000

function remove(path: string) {
  const read = window.earlyReads?.[path]
  if (read) delete window.earlyReads![path]
  return read
}

/** 먼저 보낸 조회를 쓰지 않고 버린다. */
export function dropEarlyRead(path: string) {
  remove(path)?.cancel.abort()
}

/**
 * 같은 계정으로 먼저 보낸 조회의 답을 한 번만 돌려준다. 없거나 쓸 수 없으면 null이고, 부른 쪽이 새로 보낸다.
 * `/me`의 거절은 세션의 상태를 알리는 답이라 그대로 돌려준다.
 * 없으면 기다리지 않고 바로 null을 주어, 부른 쪽이 같은 순간에 요청을 보내게 한다.
 */
export function takeEarlyRead(path: string, user: string | null, signal: AbortSignal | undefined) {
  const read = remove(path)
  if (!read) return null
  if (read.user !== user || performance.now() - read.sentAt > freshFor) {
    read.cancel.abort()
    return null
  }
  // 새로 보낸 조회처럼, 본문을 다 읽을 때까지 `signal`로 끊을 수 있다.
  const stop = () => read.cancel.abort(signal?.reason)
  if (signal?.aborted) stop()
  signal?.addEventListener('abort', stop, { once: true })
  return read.response.then(
    (response) => (response.ok || user === null ? response : null),
    () => null,
  )
}
