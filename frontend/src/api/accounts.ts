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
/**
 * 이 페이지에서 저장한 ID를 지웠는지다.
 * `unannounced`는 쓰기가 만료로 거절돼 지웠고 세션을 다시 읽으라고 아직 알리지 않은 것이다.
 */
let cleared: false | 'announced' | 'unannounced' = false
/** 이 탭의 계정을 새로 정하거나 버린 횟수다. 그 전에 보낸 요청의 만료와 로그인 응답은 지금 계정에 적용하지 않는다. */
let generation = 0

export function mayRestoreSession() {
  return !!tabUser() || !!localStorage.getItem(knownSessionKey)
}

function noteSession(userId: string | null) {
  try {
    if (userId) return localStorage.setItem(knownSessionKey, userId)
  } catch {
    // 저장 공간이 없으면 남기지 않는다. 이전 계정이 남지 않게 아래에서 지운다.
  }
  localStorage.removeItem(knownSessionKey)
}

let lateLogin: ((userId: string) => void) | null = null

/** 다른 탭의 로그인과 이 탭이 버린 늦은 로그인은 세션을 다시 확인한다. */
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

/** 만료된 뒤에도 화면을 두어 지킬 입력과 그 입력을 쓴 계정이다. 저장하지 않은 입력이 있는 화면마다 하나씩 둔다. */
const protectedInputs = new Map<symbol, string | null>()

export function hasProtectedInput(userId: string) {
  return [...protectedInputs.values()].includes(userId)
}

/** 이 화면에 저장하지 않은 입력이 있음을 알린다. 돌려준 함수를 부르면 거둔다. */
export function protectInput() {
  const token = Symbol('input')
  protectedInputs.set(token, tabUser())
  return () => void protectedInputs.delete(token)
}

/** 입력을 지키느라 화면을 덮은 것이다. */
interface Hold {
  readonly userId: string
  /**
   * `waiting`은 같은 계정의 로그인을 기다리는 동안이다. 조회는 보내지 않고 기다린다.
   * `confirming`은 그 계정의 지금 권한을 확인하는 동안이고, `lifted`는 덮개를 걷은 뒤다.
   */
  phase: 'waiting' | 'confirming' | 'lifted'
  /** 같은 계정으로 다시 로그인했으면 true, 입력을 버렸으면 false다. */
  readonly resumed: Promise<boolean>
  settle: (resumed: boolean) => void
  /** 만료로 거절됐거나 덮여 있어 보내지 않은 쓰기다. 덮개를 걷은 뒤에 알린다. */
  unsent: Map<string, UnsentAction>
}
export type UnsentAction = 'save' | 'create'
let hold: Hold | null = null

/** 답을 기다리는 조회와 그 조회를 보낸 계정이다. */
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
  // 덮기 전에 보낸 조회의 답은 쓰지 않는다. 다시 로그인한 뒤 새로 보낸다.
  for (const [read, sender] of openReads) if (sender === userId) read.abort(hold)
}

/** 화면을 덮고 다시 로그인하기를 기다린다. */
export function isInputHeld() {
  return hold?.phase === 'waiting'
}

/** 화면이 덮여 있다. 쓰기를 보내지 않는다. */
export function isCovered() {
  return hold !== null && hold.phase !== 'lifted'
}

/** 이 탭의 계정이 `userId`다. 그 계정의 입력을 지키며 다시 로그인하기를 기다리는 동안도 그렇다. */
export function keepsAccount(userId: string) {
  return tabUser() === userId || (isInputHeld() && hold?.userId === userId)
}

/** 앞선 쓰기에 이어 보내도 되는지다. 시작한 계정이 이 탭의 계정이고 화면이 덮여 있지 않아야 한다. */
export function mayFollowUp(userId: string) {
  return tabUser() === userId && !isCovered()
}

/** 기다림을 끝낸다. 기다리던 계정으로 로그인했으면 멈춘 조회를 보내고, 아니면 모두 거절하고 덮개를 버린다. */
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

/** 지금 확인할 덮개다. */
export function currentCover(): object | null {
  return hold?.phase === 'confirming' ? hold : null
}

/** 권한을 확인한 덮개를 걷는다. 확인하는 사이 다시 만료됐으면 걷지 않고 false를 준다. */
export function liftCover(cover: object | null) {
  if (!cover || cover !== currentCover()) return false
  hold!.phase = 'lifted'
  return true
}

let unsentNoted: (() => void) | null = null

/** 덮개를 걷은 뒤에야 거절된 쓰기를 맡았음을 알린다. */
export function onUnsent(listener: () => void) {
  unsentNoted = listener
  return () => {
    if (unsentNoted === listener) unsentNoted = null
  }
}

/**
 * `userId`의 쓰기가 만료로 거절됐으면 맡아 둔다. 맡았으면 화면은 따로 알리지 않는다. 그사이 다른 계정의 화면을
 * 덮었으면 맡지 않는다.
 */
export function noteUnsent(error: unknown, userId: string, action: UnsentAction, id: string) {
  if (hold?.userId !== userId || !keepsAccount(userId) || !isSessionExpired(error)) return false
  hold.unsent.set(id, action)
  if (!isCovered()) unsentNoted?.()
  return true
}

/** 맡아 둔 쓰기를 한 번만 돌려준다. */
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
  // 그사이 다른 계정이 로그인했으면 그 계정으로 보내지 않는다.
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
  // 입력을 지키는 동안 다른 탭에서 같은 계정이 로그인하면 이어 쓴다.
  if (cleared && !(isInputHeld() && hold?.userId === userId)) return
  setTabUser(userId)
}

/** 로그아웃의 답을 기다리는 동안이다. */
let signingOut: Promise<void> | null = null

let readRefused: (() => void) | null = null

/** 이 탭의 계정으로 보낸 요청이 만료로 거절됐음을 알린다. 받은 쪽이 세션을 다시 읽고, 지킬 입력이 없으면 개인 데이터를 지운다. */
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

/** 서버에 닿지 못한 실패다. 권한 거절처럼 서버가 답한 오류는 아니다. */
export function isUnreachable(error: unknown) {
  if (!error) return false
  return !(error instanceof AccountError) || (!error.answered && error.status >= 500)
}

/** 서버가 상태를 알 수 없다고 답했다. */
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
  // 덮은 동안에는 쓰기를 보내지 않는다. 만료로 거절된 것과 같게 다룬다.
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

  /** 화면을 덮으면 끊는다. */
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
    // 로그아웃을 눌렀으면 만료로 다루지 않고 그 답을 기다린다. 로그아웃하지 못했을 때만 만료로 처리한다.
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
    // 덮기 전에 보낸 쓰기가 뒤늦게 거절되면 덮은 동안 막은 쓰기처럼 로그인 뒤 한 번만 알린다.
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

/** 만료되면 조회처럼 바로 세션을 다시 확인한다. 만료를 직접 처리하는 화면은 consoleRequest를 쓴다. */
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

/** 파일 원본을 읽는다. 세션과 실패는 JSON 조회와 같게 처리한다. */
export async function consoleFile(path: string, signal: AbortSignal) {
  return send((response) => response.blob(), path, 'GET', undefined, signal)
}

/** 로그인한다. 답을 기다리는 사이 이 탭의 계정이 바뀌었거나 입력을 버렸으면 늦은 답을 버리고 `null`을 준다. */
export async function login(input: Login) {
  const sentIn = generation
  const result = await consoleRequest<LoginResult>('/login', 'POST', input)
  // 이 탭이 늦은 답을 버려도 다른 탭과 공유하는 쿠키는 이미 바뀌었다. 막 여는 탭은 알림을 받지 못해 저장한 계정으로 안다.
  noteSession(result.mustChangePassword ? null : result.userId)
  logins.postMessage(result.userId)
  if (sentIn !== generation) {
    lateLogin?.(result.userId)
    return null
  }
  setTabUser(result.userId)
  return result
}

/** 로그아웃하는 사이 이 탭에서 다시 로그인했으면 새 계정은 그대로 둔다. */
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
    // 이 탭의 계정이 아니면 그 계정으로 먼저 읽은 프로젝트를 쓰지 않는다.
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
