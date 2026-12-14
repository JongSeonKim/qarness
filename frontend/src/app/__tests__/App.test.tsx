import { createMemoryHistory } from '@tanstack/react-router'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'

import { type CurrentUser, getCurrentUser } from '@/api/console'
import { App } from '@/app/App'

const origin = window.location.origin
const api = `${origin}/api/v1/console`
const me: CurrentUser = {
  accountId: '1a830e11-0e6d-4f36-8d85-cfd003bc9e51',
  email: 'owner@example.com',
  permissions: ['console.qa.read'],
  roles: ['admin'],
}
const setupInput = { setupSecret: 'A'.repeat(43), email: me.email, password: 'Password1!' }

function failure(status: number, code: string, headers?: HeadersInit) {
  return HttpResponse.json({ code, reason: code, retryable: status === 429 }, { status, headers })
}

const server = setupServer(
  http.get(`${origin}/ready`, () => HttpResponse.json({ state: 'setup_required' })),
  http.get(`${api}/me`, () => failure(401, 'SESSION_REQUIRED')),
)

beforeAll(() => server.listen({ onUnhandledFrame: 'error' }))
afterEach(() => {
  cleanup()
  server.resetHandlers()
  sessionStorage.clear()
  localStorage.clear()
  vi.unstubAllGlobals()
})
afterAll(() => server.close())

function open(path: string) {
  const history = createMemoryHistory({ initialEntries: [path] })
  render(<App history={history} />)
  return history
}

function enterReadyMode() {
  server.use(http.get(`${origin}/ready`, () => HttpResponse.json({ state: 'ready' })))
}

async function submitSetup(input = setupInput, confirm = input.password) {
  const submit = await screen.findByRole('button', { name: '관리자 계정 만들기' })
  fireEvent.change(screen.getByLabelText('설정 비밀'), { target: { value: input.setupSecret } })
  fireEvent.change(screen.getByLabelText('이메일'), { target: { value: input.email } })
  fireEvent.change(screen.getByLabelText('암호', { exact: true }), { target: { value: input.password } })
  fireEvent.change(screen.getByLabelText('암호 확인'), { target: { value: confirm } })
  await userEvent.click(submit)
}

async function submitLogin() {
  const submit = await screen.findByRole('button', { name: '로그인' })
  fireEvent.change(screen.getByLabelText('이메일'), { target: { value: me.email } })
  fireEvent.change(screen.getByLabelText('암호'), { target: { value: setupInput.password } })
  await userEvent.click(submit)
}

test('설정 전에는 /ready 결과에 따라 다른 화면에서 /setup으로 이동한다', async () => {
  const history = open('/tools')
  expect(await screen.findByRole('heading', { name: '첫 설정' })).toBeInTheDocument()
  expect(history.location.pathname).toBe('/setup')
  expect(screen.getByLabelText('설정 비밀')).toHaveAttribute('type', 'password')
})

test('설정 비밀의 정규형, 이메일, 암호 규칙과 일치 여부를 제출 전에 확인한다', async () => {
  const posted = vi.fn()
  server.use(http.post(`${api}/setup`, posted))
  open('/setup')
  await submitSetup(
    { setupSecret: 'A'.repeat(42) + 'B', email: 'owner', password: '一二三四五六七Ａ１！' },
    '다른 암호',
  )
  expect(screen.getByLabelText('설정 비밀')).toHaveAccessibleDescription('43자의 설정 비밀을 입력하세요.')
  expect(screen.getByLabelText('이메일')).toHaveAccessibleDescription('올바른 이메일을 입력하세요.')
  expect(screen.getByLabelText('암호', { exact: true })).toHaveAccessibleDescription(/영문 대문자, 숫자, 특수문자/)
  expect(screen.getByLabelText('암호 확인')).toHaveAccessibleDescription('암호 확인이 일치하지 않습니다.')
  expect(posted).not.toHaveBeenCalled()
})

test.each([
  [403, 'ORIGIN_MISMATCH', '설정된 주소로 접속한 뒤 다시 시도하세요.'],
  [403, 'INVALID_SETUP_SECRET', '설정 비밀이 일치하지 않습니다.'],
  [409, 'SETUP_CLOSED', '초기 설정을 완료할 수 없거나 이미 마쳤습니다.'],
  [422, 'INVALID_PAYLOAD', '설정 비밀, 이메일 또는 암호의 형식을 확인하세요.'],
  [429, 'RATE_LIMITED', '요청이 너무 많습니다. 60초 뒤 다시 시도하세요.'],
] as const)('설정 거절 %i %s를 화면 문구로 보여 준다', async (status, code, message) => {
  server.use(http.post(`${api}/setup`, () => failure(status, code, { 'Retry-After': '60' })))
  open('/setup')
  await submitSetup()
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  if (status === 429) expect(screen.getByRole('button', { name: '관리자 계정 만들기' })).toBeDisabled()
})

test('설정 성공 후 로그인 화면으로 이동하고 세션을 생성하지 않는다', async () => {
  const posted = vi.fn()
  const readSession = vi.fn()
  server.use(
    http.post(`${api}/setup`, async ({ request }) => {
      posted(await request.json(), request.headers.get('X-QA-User'))
      return new HttpResponse(null, { status: 201 })
    }),
    http.get(`${api}/me`, readSession),
  )
  const history = open('/setup')
  await submitSetup()
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeInTheDocument()
  expect(history.location.pathname).toBe('/login')
  expect(posted).toHaveBeenCalledExactlyOnceWith(setupInput, null)
  expect(readSession).not.toHaveBeenCalled()
})

test('서버가 준비되지 않으면 자동 재시도 없이 다시 시도 버튼을 제공한다', async () => {
  const ready = vi.fn()
  server.use(
    http.get(`${origin}/ready`, () => {
      ready()
      return HttpResponse.json({ state: 'unavailable' }, { status: 503 })
    }),
  )
  open('/')
  expect(await screen.findByRole('alert')).toHaveTextContent('불러오지 못했습니다.')
  expect(ready).toHaveBeenCalledTimes(1)
  enterReadyMode()
  await userEvent.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('button', { name: '로그인' })).toBeInTheDocument()
})

test.each([
  [401, 'INVALID_CREDENTIALS', '이메일 또는 암호가 올바르지 않습니다.'],
  [403, 'ORIGIN_MISMATCH', '설정된 주소로 접속한 뒤 다시 시도하세요.'],
  [422, 'INVALID_PAYLOAD', '이메일 또는 암호의 형식을 확인하세요.'],
  [429, 'RATE_LIMITED', '요청이 너무 많습니다. 60초 뒤 다시 시도하세요.'],
] as const)('로그인 거절 %i %s를 화면 문구로 보여 준다', async (status, code, message) => {
  enterReadyMode()
  server.use(http.post(`${api}/login`, () => failure(status, code, { 'Retry-After': '60' })))
  open('/login')
  await submitLogin()
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  if (status === 401) expect(screen.getByLabelText('암호')).toHaveValue('')
})

test('로그인 후 셸을 열고 X-QA-User를 보내 로그아웃한다', async () => {
  enterReadyMode()
  const writes = vi.fn()
  server.use(
    http.post(`${api}/login`, () => HttpResponse.json(me)),
    http.post(`${api}/logout`, ({ request }) => {
      writes(request.headers.get('X-QA-User'))
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const history = open('/')
  await submitLogin()
  expect(await screen.findByRole('heading', { name: '홈' })).toBeInTheDocument()
  expect(
    within(screen.getByRole('navigation'))
      .getAllByRole('link')
      .map((link) => link.textContent),
  ).toEqual(['홈', 'TC', 'Tool'])
  expect(screen.getByRole('group', { name: '대몬 연결 안 됨' })).toHaveAccessibleDescription(/연결된 대몬이 없습니다/)
  await userEvent.click(screen.getByRole('button', { name: '설정 및 계정' }))
  await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '로그아웃' }))
  expect(await screen.findByRole('button', { name: '로그인' })).toBeInTheDocument()
  expect(history.location.pathname).toBe('/login')
  expect(writes).toHaveBeenCalledExactlyOnceWith(me.accountId)
})

test.each([true, false])(
  '갱신 경합의 첫 401 뒤 원래 요청을 재시도한다 (다른 탭 쿠키 반영 %s)',
  async (cookieRotated) => {
    enterReadyMode()
    sessionStorage.setItem('qw-account-id', me.accountId)
    const events: string[] = []
    let refreshed = false
    server.use(
      http.get(`${api}/me`, () => {
        events.push('me')
        return refreshed ? HttpResponse.json(me) : failure(401, 'SESSION_REQUIRED')
      }),
      http.post(`${api}/refresh`, ({ request }) => {
        events.push('refresh')
        expect(request.headers.get('X-QA-User')).toBe(me.accountId)
        const firstRefresh = events.filter((event) => event === 'refresh').length === 1
        refreshed = cookieRotated || !firstRefresh
        return firstRefresh ? failure(401, 'SESSION_REQUIRED') : new HttpResponse(null, { status: 204 })
      }),
    )
    const history = open('/')
    expect(await screen.findByRole('heading', { name: '홈' })).toBeInTheDocument()
    expect(history.location.pathname).toBe('/')
    expect(events).toEqual(cookieRotated ? ['me', 'refresh', 'me'] : ['me', 'refresh', 'me', 'refresh', 'me'])
  },
)

test('갱신이 끝까지 401이면 로그인 화면으로 이동한다', async () => {
  enterReadyMode()
  sessionStorage.setItem('qw-account-id', me.accountId)
  server.use(http.post(`${api}/refresh`, () => failure(401, 'SESSION_REQUIRED')))
  const history = open('/')
  expect(await screen.findByRole('button', { name: '로그인' })).toBeInTheDocument()
  expect(history.location.pathname).toBe('/login')
})

test('Web Locks에서 대기한 탭은 갱신된 쿠키를 확인하고 재회전을 건너뛴다', async () => {
  sessionStorage.setItem('qw-account-id', me.accountId)
  let queue = Promise.resolve<unknown>(undefined)
  const lock = vi.fn((_name: string, callback: () => Promise<unknown>) => {
    const result = queue.then(callback)
    queue = result.catch(() => undefined)
    return result
  })
  const previousLocks = Object.getOwnPropertyDescriptor(navigator, 'locks')
  Object.defineProperty(navigator, 'locks', { configurable: true, value: { request: lock } })
  let expired = true
  const refresh = vi.fn(async () => {
    // 두 탭이 모두 만료 응답을 받고 잠금을 요청할 때까지 갱신을 보류한다.
    await waitFor(() => expect(lock).toHaveBeenCalledTimes(2))
    expired = false
    return new HttpResponse(null, { status: 204 })
  })
  server.use(
    http.get(`${api}/me`, () => (expired ? failure(401, 'SESSION_REQUIRED') : HttpResponse.json(me))),
    http.post(`${api}/refresh`, refresh),
  )
  try {
    expect(await Promise.all([getCurrentUser(), getCurrentUser()])).toEqual([me, me])
    expect(lock.mock.calls.map(([name]) => name)).toEqual(['qw-refresh', 'qw-refresh'])
    expect(refresh).toHaveBeenCalledTimes(1)
  } finally {
    if (previousLocks) Object.defineProperty(navigator, 'locks', previousLocks)
    else Reflect.deleteProperty(navigator, 'locks')
  }
})
