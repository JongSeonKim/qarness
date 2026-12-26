import { dropEarlyRead, knownSessionKey, takeEarlyRead } from './early-reads'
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
const logins = new BroadcastChannel('qarness-web:login')
// 만료를 직접 처리하는 쓰기가 ID만 지운 경우(unannounced), 다음 조회가 세션 갱신을 알린다.
let cleared: false | 'announced' | 'unannounced' = false
// 같은 계정으로 다시 로그인해도 이전 요청의 만료나 로그인 응답이 새 세션을 바꾸면 안 된다.
let generation = 0

export function mayRestoreSession() {
  return !!tabUser() || !!localStorage.getItem(knownSessionKey)
}

function noteSession(userId: string | null) {
  try {
    if (userId) return localStorage.setItem(knownSessionKey, userId)
  } catch {
    // 저장에 실패해도 이전 계정의 ID는 지워야 한다.
  }
  localStorage.removeItem(knownSessionKey)
}

let lateLogin: ((userId: string) => void) | null = null

export function onLogin(listener: (userId: string) => void) {
  const changed = (event: MessageEvent<unknown>) => {
    if (typeof event.data === 'string' && event.data) listener(event.data)
  }
  lateLogin = listener
  logins.addEventListener('message', changed)
  return () => {
    if (lateLogin === listener) lateLogin = null
    logins.removeEventListener('message', changed)
  }
}

export function tabUser() {
  return sessionStorage.getItem(tabUserKey)
}

const protectedInputs = new Map<symbol, string | null>()

export function hasProtectedInput(userId: string) {
  return [...protectedInputs.values()].includes(userId)
}

export function protectInput() {
  const token = Symbol('input')
  protectedInputs.set(token, tabUser())
  return () => void protectedInputs.delete(token)
}

interface Hold {
  readonly userId: string
  // 같은 계정으로 로그인하면 권한을 다시 읽어야 하므로 쓰기보다 조회를 먼저 재개한다.
  phase: 'waiting' | 'confirming' | 'lifted'
  readonly resumed: Promise<boolean>
  settle: (resumed: boolean) => void
  // 화면을 덮은 동안에는 실패 안내가 보이지 않으므로 덮개를 걷은 뒤 알린다.
  unsent: Map<string, UnsentAction>
}
export type UnsentAction = 'save' | 'create'
let hold: Hold | null = null

const openReads = new Map<AbortController, string>()

function holdInput(userId: string) {
  if (!isInputHeld()) {
    let settle!: Hold['settle']
    const resumed = new Promise<boolean>((resolve) => {
      settle = resolve
    })
    const unsent = isCovered() ? hold!.unsent : new Map<string, UnsentAction>()
    hold = { userId, phase: 'waiting', resumed, settle, unsent }
  }
  // 덮기 전 조회는 다시 로그인한 계정의 현재 권한을 보장하지 못한다.
  for (const [read, sender] of openReads) if (sender === userId) read.abort(hold)
}

export function isInputHeld() {
  return hold?.phase === 'waiting'
}

export function isCovered() {
  return hold !== null && hold.phase !== 'lifted'
}

// 재로그인을 기다리는 동안에는 탭 ID를 지워도 보호 중인 입력의 계정은 유지된다.
export function keepsAccount(userId: string) {
  return tabUser() === userId || (isInputHeld() && hold?.userId === userId)
}

export function mayFollowUp(userId: string) {
  return tabUser() === userId && !isCovered()
}

export function settleHold(userId: string | null) {
  if (!hold || !isCovered()) return
  const resumed = hold.userId === userId
  hold.settle(resumed)
  if (resumed) {
    hold.phase = 'confirming'
    return
  }
  hold = null
  generation += 1
}

export function currentCover(): object | null {
  return hold?.phase === 'confirming' ? hold : null
}

// 권한을 확인하는 사이 다시 만료됐을 수 있어 확인을 시작한 덮개만 걷는다.
export function liftCover(cover: object | null) {
  if (!cover || cover !== currentCover()) return false
  hold!.phase = 'lifted'
  return true
}

let unsentNoted: (() => void) | null = null

export function onUnsent(listener: () => void) {
  unsentNoted = listener
  return () => {
    if (unsentNoted === listener) unsentNoted = null
  }
}

// 다른 계정으로 전환한 뒤 도착한 실패가 새 계정의 알림에 섞이면 안 된다.
export function noteUnsent(error: unknown, userId: string, action: UnsentAction, id: string) {
  if (hold?.userId !== userId || !keepsAccount(userId) || !isSessionExpired(error)) return false
  hold.unsent.set(id, action)
  if (!isCovered()) unsentNoted?.()
  return true
}

export function takeUnsent() {
  const unsent = hold?.unsent
  if (hold) hold.unsent = new Map()
  return unsent
}

async function waitForLogin(waiting: Hold, signal: AbortSignal | undefined) {
  signal?.throwIfAborted()
  const cancelled = new Promise<never>((_, reject) => {
    signal?.addEventListener('abort', () => reject(signal.reason as Error), { once: true })
  })
  const resumed = await Promise.race([waiting.resumed, cancelled])
  // 로그인을 기다리는 사이 탭의 계정이 바뀔 수 있다.
  if (!resumed || tabUser() !== waiting.userId) throw new AccountError('SESSION_EXPIRED', 0, 401)
}

export function resetTabUserPage() {
  settleHold(null)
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
  noteSession(null)
}

function adoptTabUser(userId: string) {
  if (tabUser() !== null) return
  if (cleared && !(isInputHeld() && hold?.userId === userId)) return
  setTabUser(userId)
}

let signingOut: Promise<void> | null = null

let readRefused: (() => void) | null = null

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

/** 저장이나 이동으로 입력 보호가 풀려도 이 응답을 받았을 때의 판단을 유지한다. */
export class SessionErrorDuringEdit extends AccountError {}

export function isUnreachable(error: unknown) {
  if (!error) return false
  return !(error instanceof AccountError) || (!error.answered && error.status >= 500)
}

export function isServerUnavailable(error: unknown) {
  return error instanceof AccountError && error.answered && error.code === 'UNAVAILABLE'
}

const accessDeniedCodes = new Set(['FORBIDDEN', 'NOT_FOUND', 'SESSION_EXPIRED', 'PASSWORD_CHANGE_REQUIRED'])

export function isAccessDenied(error: unknown) {
  return error instanceof AccountError && accessDeniedCodes.has(error.code)
}

export function needsSessionCheck(error: unknown) {
  return error instanceof AccountError && (error.code === 'FORBIDDEN' || error.code === 'PASSWORD_CHANGE_REQUIRED')
}

export function isSessionExpired(error: unknown) {
  return error instanceof AccountError && error.code === 'SESSION_EXPIRED'
}

export function isSessionFailure(error: unknown) {
  return (
    error instanceof AccountError && (error.code === 'SESSION_EXPIRED' || error.code === 'PASSWORD_CHANGE_REQUIRED')
  )
}

async function send<T>(
  parse: (response: Response) => Promise<T>,
  path: string,
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  body?: object,
  signal?: AbortSignal,
  idempotencyKey?: string,
  refreshOnExpiry = false,
): Promise<T> {
  // `GET /me`는 지금 세션의 계정을 알아내는 요청이라 ID 없이 보낸다.
  const identify = method === 'GET' && path === '/me'
  const read = method === 'GET' && !identify
  if (read && hold && isInputHeld()) await waitForLogin(hold, signal)
  if (method !== 'GET' && path !== '/login' && isCovered()) throw new AccountError('SESSION_EXPIRED', 0, 401)
  const headers = new Headers()
  if (body) headers.set('Content-Type', 'application/json')
  if (idempotencyKey) headers.set('Idempotency-Key', idempotencyKey)
  const user = tabUser()
  const sentIn = generation
  // ID를 지운 뒤 화면이 바뀌기 전에 나간 조회가 새 계정의 값을 받지 않게 보내지 않는다.
  if (read && !user) {
    if (cleared === 'unannounced') {
      cleared = 'announced'
      readRefused?.()
    }
    throw new AccountError('SESSION_EXPIRED', 0, 401)
  }
  if (user && !identify) headers.set('X-QA-User', user)

  const covering = new AbortController()
  if (read && user) openReads.set(covering, user)
  const stop = read ? AbortSignal.any([covering.signal, ...(signal ? [signal] : [])]) : signal
  try {
    const early = method === 'GET' ? takeEarlyRead(path, identify ? null : user, stop) : null
    const response =
      (early && (await early)) ??
      (await fetch(new URL('/api/v1/console' + path, window.location.origin), {
        credentials: 'same-origin',
        method,
        headers,
        body: body ? JSON.stringify(body) : undefined,
        signal: stop,
      }))
    if (response.ok) return await parse(response)

    const error = (await response.json().catch(() => null)) as ContractError | null
    const expired = error?.code === 'SESSION_EXPIRED'
    // 로그아웃에 성공하면 별도로 만료 처리를 할 필요가 없다.
    if (expired && signingOut && path !== '/session') await signingOut
    const current = sentIn === generation && user === tabUser()
    if (expired && !signal?.aborted && current) {
      const held = user !== null && [...protectedInputs.values()].includes(user)
      // 세션 조회와 만료를 직접 처리하는 쓰기는 호출자가 세션을 갱신한다.
      const refresh = !identify && (read || held || (refreshOnExpiry && response.status === 401 && user !== null))
      forgetTabUser(user !== null && (identify || refresh ? 'announced' : 'unannounced'))
      if (held) holdInput(user)
      if (refresh) readRefused?.()
    }
    const failure = new AccountError(
      error?.code ?? 'UNAVAILABLE',
      Number(response.headers.get('Retry-After')) || 0,
      response.status,
      typeof error?.code === 'string',
    )
    // 덮기 전 쓰기도 뒤늦게 거절될 수 있어 차단한 쓰기와 함께 로그인 후 한 번만 알린다.
    if (method !== 'GET' && path !== '/login' && user === hold?.userId && isCovered() && needsSessionCheck(failure)) {
      throw new AccountError('SESSION_EXPIRED', 0, 401)
    }
    throw failure
  } catch (error) {
    if (!covering.signal.aborted) throw error
  } finally {
    openReads.delete(covering)
  }
  await waitForLogin(covering.signal.reason as Hold, signal)
  return send(parse, path, method, body, signal, idempotencyKey)
}

async function parseJson<T>(response: Response) {
  return (response.status === 204 ? undefined : await response.json()) as T
}

export const writeTimeout = 10_000

// 만료되면 바로 세션을 다시 확인한다. 만료를 직접 처리하는 화면은 consoleRequest를 쓴다.
export function consoleWrite<T>(
  path: string,
  method: 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  body: object,
  signal?: AbortSignal,
  idempotencyKey?: string,
) {
  return send(parseJson<T>, path, method, body, signal, idempotencyKey, true)
}

export async function consoleRequest<T>(
  path: string,
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  body?: object,
  signal?: AbortSignal,
  idempotencyKey?: string,
): Promise<T> {
  return send(parseJson<T>, path, method, body, signal, idempotencyKey)
}

export async function consoleFile(path: string, signal: AbortSignal) {
  return send((response) => response.blob(), path, 'GET', undefined, signal)
}

export async function login(input: Login) {
  const sentIn = generation
  const result = await consoleRequest<LoginResult>('/login', 'POST', input)
  // 늦은 답을 버려도 공유 쿠키는 이미 바뀌었다. 새 탭은 로그인 알림을 놓칠 수 있어 저장한 계정도 먼저 갱신한다.
  noteSession(result.mustChangePassword ? null : result.userId)
  logins.postMessage(result.userId)
  if (sentIn !== generation) {
    lateLogin?.(result.userId)
    return null
  }
  setTabUser(result.userId)
  return result
}

export async function logout() {
  const sentIn = generation
  let answered!: () => void
  signingOut = new Promise((resolve) => {
    answered = resolve
  })
  try {
    await consoleRequest<void>('/session', 'DELETE')
    if (sentIn !== generation) return false
    forgetTabUser('announced')
    return true
  } finally {
    signingOut = null
    answered()
  }
}

export async function me(signal: AbortSignal) {
  try {
    const current = await consoleRequest<CurrentUser>('/me', 'GET', undefined, signal)
    if (!signal.aborted) {
      adoptTabUser(current.id)
      noteSession(current.id)
    }
    if (signal.aborted || tabUser() !== current.id) dropEarlyRead('/projects')
    return current
  } catch (error) {
    dropEarlyRead('/projects')
    if (!signal.aborted && error instanceof AccountError && error.code === 'PASSWORD_CHANGE_REQUIRED') {
      noteSession(null)
    }
    throw error
  }
}

export async function changePassword(input: ChangeOwnPassword | ChangeTemporaryPassword) {
  const userId = tabUser()
  await consoleRequest<void>('/me/password', 'PUT', input)
  if (userId) logins.postMessage(userId)
}

export function users(signal: AbortSignal) {
  return consoleRequest<User[]>('/users', 'GET', undefined, signal)
}

export function createUser(input: CreateUser) {
  return consoleRequest<TemporaryPassword>('/users', 'POST', input, AbortSignal.timeout(writeTimeout))
}

export function reissuePassword(userId: string, input: ReissuePassword) {
  return consoleRequest<TemporaryPassword>(
    `/users/${encodeURIComponent(userId)}/temporary-password`,
    'POST',
    input,
    AbortSignal.timeout(writeTimeout),
  )
}

export function disableUser(userId: string, input: ReissuePassword) {
  return consoleRequest<void>(
    `/users/${encodeURIComponent(userId)}/disable`,
    'POST',
    input,
    AbortSignal.timeout(writeTimeout),
  )
}

export function reactivateUser(userId: string, input: ReissuePassword) {
  return consoleRequest<TemporaryPassword>(
    `/users/${encodeURIComponent(userId)}/reactivate`,
    'POST',
    input,
    AbortSignal.timeout(writeTimeout),
  )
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
