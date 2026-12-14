import type { components, paths } from './schema.gen'

export type SetupInput = components['schemas']['Setup']
export type LoginInput = components['schemas']['LoginInput']
export type CurrentUser = components['schemas']['CurrentUserView']

const consolePath = '/api/v1/console'
const accountStorageKey = 'qw-account-id'

export class ApiError extends Error {
  readonly status: number
  readonly code?: string
  readonly retryAfter?: number

  constructor(status: number, code?: string, retryAfter?: number) {
    super(code ?? `HTTP ${status}`)
    this.status = status
    this.code = code
    this.retryAfter = retryAfter
  }
}

function request(path: keyof paths, init?: RequestInit) {
  return fetch(new URL(path, window.location.origin), { credentials: 'same-origin', ...init })
}

async function requireOk(response: Response) {
  if (response.ok) return response
  const body: unknown = await response.json().catch(() => undefined)
  const code =
    typeof body === 'object' && body !== null && 'code' in body && typeof body.code === 'string' ? body.code : undefined
  const retryAfter = Number(response.headers.get('Retry-After'))
  throw new ApiError(response.status, code, Number.isSafeInteger(retryAfter) && retryAfter > 0 ? retryAfter : undefined)
}

function jsonPost(body: SetupInput | LoginInput): RequestInit {
  return { method: 'POST', body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } }
}

export async function getReadiness(): Promise<Exclude<components['schemas']['ReadyState'], 'unavailable'>> {
  const response = await requireOk(await request('/ready'))
  const { state } = (await response.json()) as components['schemas']['Ready']
  if (state === 'ready' || state === 'setup_required') return state
  throw new ApiError(503)
}

export async function setup(input: SetupInput) {
  await requireOk(await request(`${consolePath}/setup`, jsonPost(input)))
}

function rememberAccount(user: CurrentUser) {
  // UUID는 갱신 요청의 탭 사용자 표시에만 쓴다. 인증은 HttpOnly 쿠키가 맡는다.
  sessionStorage.setItem(accountStorageKey, user.accountId)
  localStorage.setItem(accountStorageKey, user.accountId)
  return user
}

export async function login(input: LoginInput) {
  const response = await requireOk(await request(`${consolePath}/login`, jsonPost(input)))
  return rememberAccount((await response.json()) as CurrentUser)
}

function writeHeaders(accountId: string) {
  return { 'X-QA-User': accountId }
}

async function withRefresh(send: () => Promise<Response>, accountId: string | null) {
  const initial = await send()
  if (initial.status !== 401 || !accountId) return requireOk(initial)

  const refresh = () => request(`${consolePath}/refresh`, { method: 'POST', headers: writeHeaders(accountId) })

  async function recover() {
    const refreshed = await refresh()
    if (refreshed.status === 401) {
      // Web Locks를 쓰지 못한 다른 탭과 겹치면 회전 전 비밀이 거절될 수 있다.
      const afterRace = await send()
      if (afterRace.status !== 401) return requireOk(afterRace)
      await requireOk(await refresh())
    } else {
      await requireOk(refreshed)
    }
    return requireOk(await send())
  }

  if (!navigator.locks) return recover()
  return navigator.locks.request('qw-refresh', async () => {
    // 잠금을 기다리는 동안 다른 탭이 쿠키를 갱신했을 수 있다.
    const current = await send()
    return current.status === 401 ? recover() : requireOk(current)
  })
}

export function isSessionEnded(error: unknown) {
  return error instanceof ApiError && (error.status === 401 || error.code === 'SESSION_USER_MISMATCH')
}

export async function getCurrentUser() {
  const accountId = sessionStorage.getItem(accountStorageKey) ?? localStorage.getItem(accountStorageKey)
  try {
    const response = await withRefresh(() => request(`${consolePath}/me`), accountId)
    return rememberAccount((await response.json()) as CurrentUser)
  } catch (error) {
    if (isSessionEnded(error)) return null
    throw error
  }
}

export async function logout(accountId: string) {
  try {
    await withRefresh(
      () => request(`${consolePath}/logout`, { method: 'POST', headers: writeHeaders(accountId) }),
      accountId,
    )
  } catch (error) {
    if (!isSessionEnded(error)) throw error
  }
  sessionStorage.removeItem(accountStorageKey)
  if (localStorage.getItem(accountStorageKey) === accountId) localStorage.removeItem(accountStorageKey)
}
