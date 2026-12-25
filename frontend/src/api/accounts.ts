import type {
  ChangeOwnPassword,
  ChangeTemporaryPassword,
  ContractError,
  CreateUser,
  CurrentUser,
  Issued,
  KeyStatus,
  Login,
  LoginResult,
  ReissuePassword,
  TemporaryPassword,
  User,
} from './schema.gen'

const tabUserKey = 'qarness-web:tab-user'
const knownSessionKey = 'qarness-web:session-reviewed'
/**
 * 이 페이지에서 저장한 ID를 지웠는지다.
 * `unannounced`는 쓰기가 만료로 거절돼 지웠고 세션을 다시 읽으라고 아직 알리지 않은 것이다.
 */
let cleared: false | 'announced' | 'unannounced' = false
/** 이 탭의 계정을 새로 정한 횟수다. 그 전에 보낸 요청의 만료 응답은 지금 계정에 적용하지 않는다. */
let generation = 0

export function mayRestoreSession() {
  return !!tabUser() || localStorage.getItem(knownSessionKey) === 'true'
}

function noteSession(full: boolean) {
  if (full) localStorage.setItem(knownSessionKey, 'true')
  else localStorage.removeItem(knownSessionKey)
}

export function tabUser() {
  return sessionStorage.getItem(tabUserKey)
}

export function resetTabUserPage() {
  cleared = false
  generation += 1
}

function setTabUser(userId: string) {
  sessionStorage.setItem(tabUserKey, userId)
  cleared = false
  generation += 1
}

function forgetTabUser(mark: typeof cleared) {
  sessionStorage.removeItem(tabUserKey)
  if (mark) cleared = mark
  noteSession(false)
}

function adoptTabUser(userId: string) {
  if (tabUser() !== null || cleared) return
  setTabUser(userId)
}

let readRefused: (() => void) | null = null

/** 이 탭의 계정으로 조회할 수 없음을 알린다. 받은 쪽이 개인 데이터를 지우고 세션을 다시 읽는다. */
export function onReadRefused(listener: () => void) {
  readRefused = listener
  return () => {
    if (readRefused === listener) readRefused = null
  }
}

export class AccountError extends Error {
  readonly code: string
  readonly retryAfter: number
  readonly status: number
  /** 서버가 계약의 오류 코드로 답했는지다. 코드 없는 응답은 서버 앞의 중계기가 만든 것일 수 있다. */
  readonly answered: boolean

  constructor(code: string, retryAfter: number, status = 0, answered = true) {
    super(code)
    this.code = code
    this.retryAfter = retryAfter
    this.status = status
    this.answered = answered
  }
}

/** 서버에 닿지 못한 실패다. 권한 거절처럼 서버가 답한 오류는 아니다. */
export function isUnreachable(error: unknown) {
  if (!error) return false
  return !(error instanceof AccountError) || (!error.answered && error.status >= 500)
}

/** 서버가 상태를 알 수 없다고 답했다. */
export function isServerUnavailable(error: unknown) {
  return error instanceof AccountError && error.answered && error.code === 'UNAVAILABLE'
}

const accessDeniedCodes = new Set([
  'SCOPE_DENIED',
  'FORBIDDEN',
  'NOT_FOUND',
  'SESSION_EXPIRED',
  'PASSWORD_CHANGE_REQUIRED',
])

export function isAccessDenied(error: unknown) {
  return error instanceof AccountError && accessDeniedCodes.has(error.code)
}

export function isSessionFailure(error: unknown) {
  return (
    error instanceof AccountError && (error.code === 'SESSION_EXPIRED' || error.code === 'PASSWORD_CHANGE_REQUIRED')
  )
}

async function send(
  path: string,
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  body?: object,
  signal?: AbortSignal,
  idempotencyKey?: string,
): Promise<Response> {
  const headers = new Headers()
  if (body) headers.set('Content-Type', 'application/json')
  if (idempotencyKey) headers.set('Idempotency-Key', idempotencyKey)
  const user = tabUser()
  const sentIn = generation
  // `GET /me`는 지금 세션의 계정을 알아내는 요청이라 ID 없이 보낸다.
  const identify = method === 'GET' && path === '/me'
  const read = method === 'GET' && !identify
  // ID를 지운 뒤 화면이 바뀌기 전에 나간 조회가 새 계정의 값을 받지 않게 보내지 않는다.
  if (read && !user) {
    if (cleared === 'unannounced') {
      cleared = 'announced'
      readRefused?.()
    }
    throw new AccountError('SESSION_EXPIRED', 0, 401)
  }
  if (user && !identify) headers.set('X-QA-User', user)

  const response = await fetch(new URL('/api/v1/console' + path, window.location.origin), {
    credentials: 'same-origin',
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
    signal,
  })
  if (!response.ok) {
    const error = (await response.json().catch(() => null)) as ContractError | null
    const current = sentIn === generation && user === tabUser()
    if (error?.code === 'SESSION_EXPIRED' && !signal?.aborted && current) {
      forgetTabUser(user !== null && (method === 'GET' ? 'announced' : 'unannounced'))
      if (read) readRefused?.()
    }
    throw new AccountError(
      error?.code ?? 'UNAVAILABLE',
      Number(response.headers.get('Retry-After')) || 0,
      response.status,
      typeof error?.code === 'string',
    )
  }
  return response
}

export async function consoleRequest<T>(
  path: string,
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  body?: object,
  signal?: AbortSignal,
  idempotencyKey?: string,
): Promise<T> {
  const response = await send(path, method, body, signal, idempotencyKey)
  return (response.status === 204 ? undefined : await response.json()) as T
}

/** 파일 원본을 읽는다. 세션과 실패는 JSON 조회와 같게 처리한다. */
export async function consoleFile(path: string, signal: AbortSignal) {
  const response = await send(path, 'GET', undefined, signal)
  return response.blob()
}

export async function login(input: Login) {
  const result = await consoleRequest<LoginResult>('/login', 'POST', input)
  setTabUser(result.userId)
  return result
}

export async function logout() {
  await consoleRequest<void>('/session', 'DELETE')
  forgetTabUser('announced')
}

export async function me(signal: AbortSignal) {
  try {
    const current = await consoleRequest<CurrentUser>('/me', 'GET', undefined, signal)
    if (!signal.aborted) {
      adoptTabUser(current.id)
      noteSession(true)
    }
    return current
  } catch (error) {
    if (!signal.aborted && error instanceof AccountError && error.code === 'PASSWORD_CHANGE_REQUIRED') {
      noteSession(false)
    }
    throw error
  }
}

export function changePassword(input: ChangeOwnPassword | ChangeTemporaryPassword) {
  return consoleRequest<void>('/me/password', 'PUT', input)
}

export function users(signal: AbortSignal) {
  return consoleRequest<User[]>('/users', 'GET', undefined, signal)
}

export function createUser(input: CreateUser) {
  return consoleRequest<TemporaryPassword>('/users', 'POST', input)
}

export function reissuePassword(userId: string, input: ReissuePassword) {
  return consoleRequest<TemporaryPassword>(`/users/${encodeURIComponent(userId)}/temporary-password`, 'POST', input)
}

export function disableUser(userId: string, input: ReissuePassword) {
  return consoleRequest<void>(`/users/${encodeURIComponent(userId)}/disable`, 'POST', input)
}

export function reactivateUser(userId: string, input: ReissuePassword) {
  return consoleRequest<TemporaryPassword>(`/users/${encodeURIComponent(userId)}/reactivate`, 'POST', input)
}

export function authorKeyStatus(signal: AbortSignal) {
  return consoleRequest<KeyStatus | null>('/me/author-key', 'GET', undefined, signal)
}

export function issueAuthorKey() {
  return consoleRequest<Issued>('/me/author-key', 'POST')
}

export function rotateAuthorKey(keyId: string) {
  return consoleRequest<Issued>('/me/author-key', 'PUT', { keyId })
}

export function revokeAuthorKey(keyId: string) {
  return consoleRequest<void>('/me/author-key', 'DELETE', { keyId })
}
