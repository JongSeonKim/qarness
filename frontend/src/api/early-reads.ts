interface EarlyRead {
  /** `X-QA-User`로 보낸 계정이다. `/me`는 계정을 알아내는 조회라 null이다. */
  user: string | null
  known: string | null
  response: Promise<Response>
  cancel: AbortController
}

declare global {
  interface Window {
    earlyReads?: Record<string, EarlyRead | undefined>
  }
}

// `index.html`이 앱을 불러오기 전에 같은 키로 계정을 읽는다.
export const knownSessionKey = 'qarness-web:session-user'

export function dropEarlyRead(path: string) {
  const read = window.earlyReads?.[path]
  if (read) delete window.earlyReads![path]
  read?.cancel.abort()
  if (path === '/me') dropEarlyRead('/projects')
}

// `/me`의 거절도 세션 상태를 알려 준다. 미리 보낸 요청이 없으면 호출자가 즉시 요청하도록 동기적으로 null을 준다.
export function takeEarlyRead(path: string, user: string | null, signal: AbortSignal | undefined) {
  const read = window.earlyReads?.[path]
  if (!read) return null
  // 응답을 기다리는 동안에도 다른 탭이 계정을 바꿀 수 있다.
  const usable = () =>
    !read.cancel.signal.aborted && read.user === user && read.known === localStorage.getItem(knownSessionKey)
  if (signal?.aborted || !usable()) {
    dropEarlyRead(path)
    return null
  }
  delete window.earlyReads![path]
  signal?.addEventListener('abort', () => read.cancel.abort(), { once: true })
  return read.response
    .catch(() => null)
    .then((response) => {
      if (response && usable() && (response.ok || user === null)) return response
      dropEarlyRead(path)
      return null
    })
}
