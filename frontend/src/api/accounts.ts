import type {
  ChangeOwnPassword,
  ChangeTemporaryPassword,
  ContractError,
  CreateUser,
  CurrentUser,
  Login,
  LoginResult,
  ReissuePassword,
  TemporaryPassword,
  User,
} from './schema.gen'

const tabUserKey = 'qarness-web:tab-user'

export function tabUser() {
  return sessionStorage.getItem(tabUserKey)
}

export function clearTabUser() {
  sessionStorage.removeItem(tabUserKey)
}

export class AccountError extends Error {
  readonly code: string
  readonly retryAfter: number

  constructor(code: string, retryAfter: number) {
    super(code)
    this.code = code
    this.retryAfter = retryAfter
  }
}

async function request<T>(
  path: string,
  method: 'GET' | 'POST' | 'PUT' | 'DELETE',
  body?: object,
  signal?: AbortSignal,
): Promise<T> {
  const headers = new Headers()
  if (body) headers.set('Content-Type', 'application/json')
  const user = tabUser()
  if (method !== 'GET' && user) headers.set('X-QA-User', user)

  const response = await fetch(new URL('/api/v1/console' + path, window.location.origin), {
    credentials: 'same-origin',
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
    signal,
  })
  if (!response.ok) {
    const error = (await response.json().catch(() => null)) as ContractError | null
    if (error?.code === 'SESSION_EXPIRED' && !signal?.aborted && user === tabUser()) clearTabUser()
    throw new AccountError(error?.code ?? 'UNAVAILABLE', Number(response.headers.get('Retry-After')) || 0)
  }

  return (response.status === 204 ? undefined : await response.json()) as T
}

export async function login(input: Login) {
  const result = await request<LoginResult>('/login', 'POST', input)
  sessionStorage.setItem(tabUserKey, result.userId)
  return result
}

export async function logout() {
  await request<void>('/session', 'DELETE')
  clearTabUser()
}

export function me(signal: AbortSignal) {
  return request<CurrentUser>('/me', 'GET', undefined, signal)
}

export function changePassword(input: ChangeOwnPassword | ChangeTemporaryPassword) {
  return request<void>('/me/password', 'PUT', input)
}

export function users(signal: AbortSignal) {
  return request<User[]>('/users', 'GET', undefined, signal)
}

export function createUser(input: CreateUser) {
  return request<TemporaryPassword>('/users', 'POST', input)
}

export function reissuePassword(userId: string, input: ReissuePassword) {
  return request<TemporaryPassword>(`/users/${encodeURIComponent(userId)}/temporary-password`, 'POST', input)
}
