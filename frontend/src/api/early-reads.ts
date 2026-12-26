/** `index.html`이 앱의 JS를 받는 동안 먼저 보낸 조회다. */
interface EarlyRead {
  /** `X-QA-User`로 보낸 계정이다. `/me`는 계정을 알아내는 조회라 null이다. */
  user: string | null
  /** 보낼 때 이 브라우저에 남아 있던 `knownSessionKey`의 계정이다. */
  known: string | null
  /** 본문까지 다 받은 답이다. */
  response: Promise<Response>
  /** 보낸 지 10초가 지나면 스스로 끊는다. */
  cancel: AbortController
}

declare global {
  interface Window {
    /** 경로마다 하나씩이며, 첫 조회가 꺼내 쓰면 없어진다. */
    earlyReads?: Record<string, EarlyRead | undefined>
  }
}

/** 이 브라우저에서 마지막으로 확인한 일반 세션의 계정이다. `index.html`도 쓴다. */
export const knownSessionKey = 'qarness-web:session-user'

/** 먼저 보낸 조회를 쓰지 않고 버린다. 세션의 답을 쓰지 못하면 같은 때 읽은 프로젝트도 쓰지 않는다. */
export function dropEarlyRead(path: string) {
  const read = window.earlyReads?.[path]
  if (read) delete window.earlyReads![path]
  read?.cancel.abort()
  if (path === '/me') dropEarlyRead('/projects')
}

/**
 * 같은 계정으로 먼저 보낸 조회의 답을 한 번만 돌려준다. 없거나 쓸 수 없으면 null이고, 부른 쪽이 새로 보낸다.
 * `/me`의 거절은 세션의 상태를 알리는 답이라 그대로 돌려준다.
 * 없으면 기다리지 않고 바로 null을 주어, 부른 쪽이 같은 순간에 요청을 보내게 한다.
 */
export function takeEarlyRead(path: string, user: string | null, signal: AbortSignal | undefined) {
  const read = window.earlyReads?.[path]
  if (!read) return null
  // 보낸 뒤 다른 탭에서 로그인하거나 로그아웃했으면 이전 계정의 답이다.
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
