import '@testing-library/jest-dom/vitest'

import { QueryClient } from '@tanstack/react-query'
import { act, cleanup, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { toast } from 'sonner'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import {
  AccountError,
  authorKeyStatus,
  issueAuthorKey,
  login,
  logout,
  me,
  onReadRefused,
  resetTabUserPage,
  tabUser,
} from '@/api/accounts'
import type { ContractError, CurrentUser, KeyStatus, LoginResult } from '@/api/schema.gen'
import { refusal } from '@/test/contract-error'
import { connectedEnvironment, environmentHandler, workloadHandler } from '@/test/environment'
import { helpHtml } from '@/test/help-html'
import { holdResponse } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'
import { renderRoute } from '@/test/render-route'

const endpoint = (path: string) => `*/api/v1/console${path}`
const tabUserKey = 'qarness-web:tab-user'
const ids = {
  A: 'a3cfa240-84e3-4990-83e6-e9fb4f89d528',
  B: '8cb48973-03fd-46ba-a072-37c76f67d5cb',
} as const
type AccountKey = keyof typeof ids
const users: Record<AccountKey, CurrentUser> = {
  A: {
    id: ids.A,
    email: 'owner@example.org',
    role: 'admin',
    isAdmin: true,
    allProjectsAccess: true,
    accessibleProjects: [],
    adminCounts: { activeAdminCount: 1 },
  },
  B: {
    id: ids.B,
    email: 'member@example.org',
    role: 'user',
    isAdmin: false,
    allProjectsAccess: false,
    accessibleProjects: [],
    adminCounts: null,
  },
}
const server = setupServer(inboxHandler, workloadHandler, environmentHandler)

let meState: AccountKey | 'none' | 'restricted' = 'none'
let loginKey: AccountKey = 'A'
let readSession: AccountKey = 'A'

/** 계약대로 `X-QA-User`가 세션의 계정과 다른 조회를 거절한다. */
function refusedFor(request: Request, session: AccountKey) {
  const header = request.headers.get('X-QA-User')
  return header !== null && header !== ids[session] ? refusal('SESSION_EXPIRED', 401) : null
}

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  toast.dismiss()
  sessionStorage.clear()
  localStorage.clear()
  server.resetHandlers()
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

function useAccounts() {
  server.use(
    http.get(endpoint('/me'), () => {
      if (meState === 'none') {
        return HttpResponse.json<ContractError>(
          { code: 'SESSION_EXPIRED', reason: 'none', retryable: false },
          { status: 401 },
        )
      }
      if (meState === 'restricted') {
        return HttpResponse.json<ContractError>(
          { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'restricted', retryable: false },
          { status: 403 },
        )
      }
      return HttpResponse.json(users[meState])
    }),
    http.post(endpoint('/login'), () =>
      HttpResponse.json<LoginResult>({ userId: ids[loginKey], mustChangePassword: false }),
    ),
    http.delete(endpoint('/session'), () => new HttpResponse(null, { status: 204 })),
  )
}

const tabUserScenarios = [
  { initial: null, events: ['me:A'], stored: 'A', usable: true },
  { initial: 'A', events: ['page', 'me:A'], stored: 'A', usable: true },
  { initial: null, events: ['me:none', 'login:A', 'me:A'], stored: 'A', usable: true },
  { initial: null, events: ['me:none', 'me:A'], stored: 'A', usable: true },
  { initial: null, events: ['me:A', 'me:B'], stored: 'A', usable: false },
  { initial: 'A', events: ['page', 'me:B'], stored: 'A', usable: false },
  { initial: 'A', events: ['me:B', 'login:B', 'me:B'], stored: 'B', usable: true },
  { initial: 'A', events: ['me:none', 'me:B'], stored: null, usable: false },
  { initial: 'A', events: ['me:none', 'page', 'me:B'], stored: 'B', usable: true },
  { initial: 'A', events: ['logout', 'me:none', 'me:B'], stored: null, usable: false },
  { initial: null, events: ['me:restricted'], stored: null, usable: false },
  { initial: null, events: ['me:restricted', 'me:A'], stored: 'A', usable: true },
  { initial: 'A', events: ['me:A', 'read:A'], stored: 'A', usable: true },
  { initial: 'A', events: ['me:A', 'read:B'], stored: null, usable: false },
  { initial: 'A', events: ['me:A', 'read:B', 'me:B'], stored: null, usable: false },
  { initial: 'A', events: ['me:A', 'read:B', 'me:B', 'login:A', 'me:A', 'read:A'], stored: 'A', usable: true },
  { initial: 'A', events: ['me:A', 'read:B', 'page', 'me:B'], stored: 'B', usable: true },
] as const

test.each(tabUserScenarios)('탭 계정: $initial · $events → 저장 $stored, 사용 $usable', async (scenario) => {
  useAccounts()
  server.use(
    http.get(
      endpoint('/me/author-key'),
      ({ request }): Response => refusedFor(request, readSession) ?? HttpResponse.json<KeyStatus | null>(null),
    ),
  )
  resetTabUserPage()
  localStorage.clear()
  sessionStorage.clear()
  if (scenario.initial) sessionStorage.setItem(tabUserKey, ids[scenario.initial])
  let displayedId: string | null = null
  let displayedFull = false
  for (const event of scenario.events) {
    if (event === 'page') {
      resetTabUserPage()
      continue
    }
    if (event === 'logout') {
      await logout()
      displayedId = null
      displayedFull = false
      continue
    }
    if (event.startsWith('read:')) {
      readSession = event.slice('read:'.length) as AccountKey
      await authorKeyStatus(new AbortController().signal).catch((error: unknown) => {
        expect(error).toBeInstanceOf(AccountError)
        displayedId = null
        displayedFull = false
      })
      continue
    }
    if (event.startsWith('login:')) {
      loginKey = event.slice('login:'.length) as AccountKey
      await login({ email: users[loginKey].email, password: 'fixture-password' })
      displayedId = ids[loginKey]
      displayedFull = true
      continue
    }
    meState = event.slice('me:'.length) as AccountKey | 'none' | 'restricted'
    if (meState === 'none' || meState === 'restricted') {
      await expect(me(new AbortController().signal)).rejects.toBeInstanceOf(AccountError)
      displayedId = null
      displayedFull = false
    } else {
      const current = await me(new AbortController().signal)
      displayedId = current.id
      displayedFull = true
    }
  }
  expect(tabUser()).toBe(scenario.stored ? ids[scenario.stored] : null)
  expect(displayedFull && tabUser() === displayedId).toBe(scenario.usable)
})

const restoredScenarios = [
  { stored: 'A', displayed: 'A', reload: false },
  { stored: 'B', displayed: 'A', reload: true },
  { stored: null, displayed: 'A', reload: true },
] as const

test.each(restoredScenarios)(
  '뒤로 가기 복원: 저장 $stored · 화면 $displayed → 세션 재조회 $reload',
  async (scenario) => {
    let meCalls = 0
    let projectCalls = 0
    server.use(
      http.get(endpoint('/me'), () => {
        meCalls += 1
        return HttpResponse.json(users[scenario.stored ?? scenario.displayed])
      }),
      http.get(endpoint('/projects'), () => {
        projectCalls += 1
        return HttpResponse.json([])
      }),
    )
    resetTabUserPage()
    sessionStorage.setItem(tabUserKey, ids[scenario.displayed])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    client.setQueryData(['console-session'], { state: 'full', user: users[scenario.displayed] })
    renderRoute('/', client)
    expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
    // 프로젝트 조회의 답이 화면에 그려지기 전에 캐시를 버리면 다시 읽기가 탭 계정 없이 시작한다.
    expect(await screen.findByRole('button', { name: '프로젝트 선택' })).toBeEnabled()
    const firstProjectCalls = projectCalls
    if (scenario.stored) sessionStorage.setItem(tabUserKey, ids[scenario.stored])
    else sessionStorage.removeItem(tabUserKey)
    await act(async () => {
      const event = new Event('pageshow')
      Object.defineProperty(event, 'persisted', { value: true })
      window.dispatchEvent(event)
      await Promise.resolve()
    })
    if (scenario.reload) {
      await waitFor(() => expect(meCalls).toBe(1))
      expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
      await waitFor(() => expect(projectCalls).toBeGreaterThan(firstProjectCalls))
    } else {
      await act(async () => {
        await Promise.resolve()
      })
      expect(meCalls).toBe(0)
      expect(projectCalls).toBe(firstProjectCalls)
    }
  },
)

test('새로 고친 페이지는 지웠음 표시를 풀고 다음 일반 세션의 계정 ID를 저장한다', async () => {
  let signedIn = false
  server.use(
    http.get(endpoint('/me'), () => {
      if (!signedIn) {
        return refusal('SESSION_EXPIRED', 401)
      }
      return HttpResponse.json(users.B)
    }),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
  )
  resetTabUserPage()
  sessionStorage.setItem(tabUserKey, ids.A)
  const renderPage = () => renderRoute('/', new QueryClient({ defaultOptions: { queries: { retry: false } } }))
  renderPage()
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(tabUser()).toBeNull()
  cleanup()
  signedIn = true
  renderPage()
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  expect(tabUser()).toBe(ids.B)
})

test.each([
  { refused: '조회', first: () => authorKeyStatus(new AbortController().signal), notified: 1 },
  { refused: '쓰기', first: () => issueAuthorKey(), notified: 0 },
])('$refused 만료 거절: 그 뒤의 조회는 보내지 않고 세션 재조회를 한 번만 알린다', async ({ first, notified }) => {
  let reads = 0
  server.use(
    http.get(endpoint('/me/author-key'), () => {
      reads += 1
      return refusal('SESSION_EXPIRED', 401)
    }),
    http.post(endpoint('/me/author-key'), () => refusal('SESSION_EXPIRED', 401)),
  )
  resetTabUserPage()
  sessionStorage.setItem(tabUserKey, ids.A)
  const listener = vi.fn()
  const unsubscribe = onReadRefused(listener)
  await expect(first()).rejects.toBeInstanceOf(AccountError)
  expect(listener).toHaveBeenCalledTimes(notified)
  const sent = reads

  await expect(authorKeyStatus(new AbortController().signal)).rejects.toBeInstanceOf(AccountError)
  await expect(authorKeyStatus(new AbortController().signal)).rejects.toBeInstanceOf(AccountError)
  expect(reads).toBe(sent)
  expect(listener).toHaveBeenCalledTimes(1)
  unsubscribe()
})

test.each([
  { sent: '쓰기', method: 'post', path: '/me/author-key', request: () => issueAuthorKey() },
  { sent: '조회', method: 'get', path: '/me/author-key', request: () => authorKeyStatus(new AbortController().signal) },
  { sent: '세션 조회', method: 'get', path: '/me', request: () => me(new AbortController().signal) },
] as const)(
  '$sent 응답: 다시 로그인하기 전에 보낸 요청의 만료는 지금 탭 계정을 지우지 않는다',
  async ({ method, path, request }) => {
    const response = holdResponse()
    const received = vi.fn()
    server.use(
      http[method](endpoint(path), async () => {
        received()
        await response.pending
        return refusal('SESSION_EXPIRED', 401)
      }),
      http.post(endpoint('/login'), () => HttpResponse.json<LoginResult>({ userId: ids.A, mustChangePassword: false })),
    )
    resetTabUserPage()
    sessionStorage.setItem(tabUserKey, ids.A)
    const listener = vi.fn()
    const unsubscribe = onReadRefused(listener)
    const late = expect(request()).rejects.toBeInstanceOf(AccountError)
    await waitFor(() => expect(received).toHaveBeenCalled())
    await login({ email: users.A.email, password: 'fixture-password' })

    response.release()
    await late

    expect(tabUser()).toBe(ids.A)
    expect(listener).not.toHaveBeenCalled()
    unsubscribe()
  },
)

const slots = { A: { used: 1, total: 4 }, B: { used: 3, total: 9 } } as const
const chipName = { A: '실행 환경 · 슬롯 1/4', B: '슬롯 3/9' } as const

/** 쿠키의 계정을 시험이 바꿀 수 있는 서버다. 다른 탭의 로그인을 흉내 낸다. */
function useSharedCookie() {
  const cookie: { account: AccountKey; reads: (string | null)[] } = { account: 'A', reads: [] }
  server.use(
    http.get(endpoint('/me'), ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBeNull()
      return HttpResponse.json(users[cookie.account])
    }),
    http.post(endpoint('/login'), () => {
      cookie.account = 'A'
      return HttpResponse.json<LoginResult>({ userId: ids.A, mustChangePassword: false })
    }),
    http.get(endpoint('/me/daemon'), ({ request }): Response => {
      cookie.reads.push(request.headers.get('X-QA-User'))
      return (
        refusedFor(request, cookie.account) ??
        HttpResponse.json({ ...connectedEnvironment, slots: slots[cookie.account] })
      )
    }),
    http.get(endpoint('/me/author-key'), ({ request }): Response => {
      cookie.reads.push(request.headers.get('X-QA-User'))
      return refusedFor(request, cookie.account) ?? HttpResponse.json<KeyStatus | null>(null)
    }),
    http.get(endpoint('/projects'), ({ request }) => refusedFor(request, cookie.account) ?? HttpResponse.json([])),
    http.get('*/settings/help', () => HttpResponse.html(helpHtml)),
  )
  resetTabUserPage()
  return cookie
}

async function signInAsA(input: ReturnType<typeof renderRoute>['input']) {
  await input.type(screen.getByLabelText('이메일'), users.A.email)
  await input.type(screen.getByLabelText('암호'), 'fixture-password')
  await input.click(screen.getByRole('button', { name: '로그인' }))
}

function expectOnlySignIn() {
  expect(screen.queryByRole('navigation', { name: '사이드바' })).not.toBeInTheDocument()
  expect(screen.queryByRole('banner')).not.toBeInTheDocument()
  expect(document.body).not.toHaveTextContent(users.B.email)
  expect(document.body).not.toHaveTextContent(chipName.B)
}

test.each([
  { read: '상단 칩의 조회', path: '/inbox', key: 'daemon-environment' },
  { read: '화면의 조회', path: '/account', key: 'author-key-status' },
])(
  '$read 거절: 다른 탭에서 계정이 바뀌면 같은 주소에 로그인 화면만 보이고 다시 로그인하면 돌아온다',
  async ({ path, key }) => {
    const cookie = useSharedCookie()
    const { client, input, router } = renderRoute(path)
    expect(await screen.findByRole('button', { name: chipName.A })).toBeVisible()
    await waitFor(() => expect(client.isFetching()).toBe(0))
    expect(new Set(cookie.reads)).toEqual(new Set([ids.A]))

    cookie.account = 'B'
    await act(() => client.refetchQueries({ queryKey: [key] }))

    expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
    expectOnlySignIn()
    expect(router.state.location.pathname).toBe(path)
    expect(tabUser()).toBeNull()
    expect(client.getQueryData(['daemon-environment', ids.A])).toBeUndefined()

    await signInAsA(input)
    expect(await screen.findByRole('button', { name: chipName.A })).toBeVisible()
    expect(router.state.location.pathname).toBe(path)
  },
)

test.each(['/', '/account', '/admin/users'])(
  '저장한 ID와 다른 계정의 세션이면 %s에서 조회 없이 로그인 화면만 보인다',
  async (path) => {
    const cookie = useSharedCookie()
    cookie.account = 'B'
    sessionStorage.setItem(tabUserKey, ids.A)
    const { router } = renderRoute(path)
    expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
    expectOnlySignIn()
    expect(router.state.location.pathname).toBe(path)
    expect(tabUser()).toBe(ids.A)
    expect(cookie.reads).toEqual([])
  },
)

test('저장한 ID와 다른 계정의 세션이면 도움말은 앱 틀 없이 공개 본문을 보인다', async () => {
  const cookie = useSharedCookie()
  cookie.account = 'B'
  sessionStorage.setItem(tabUserKey, ids.A)
  const { client } = renderRoute('/settings/help')
  expect(await screen.findByRole('navigation', { name: '도움말 주제' })).toBeVisible()
  await waitFor(() => expect(client.isFetching()).toBe(0))
  expectOnlySignIn()
  expect(cookie.reads).toEqual([])
})

test('다른 탭의 계정 전환을 세션 조회로 알면 이전 계정의 값을 지우고 로그인 화면을 보인다', async () => {
  const cookie = useSharedCookie()
  const { client } = renderRoute('/account')
  expect(await screen.findByRole('button', { name: chipName.A })).toBeVisible()
  await waitFor(() => expect(client.isFetching()).toBe(0))

  cookie.account = 'B'
  await act(() => client.refetchQueries({ queryKey: ['console-session'] }))

  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expectOnlySignIn()
  expect(client.getQueryData(['daemon-environment', ids.A])).toBeUndefined()
  expect(client.getQueryData(['author-key-status', ids.A])).toBeUndefined()
  expect(tabUser()).toBe(ids.A)
})

test('로그인하면 다른 탭에 계정 ID만 한 번 알리고 세션을 읽을 때는 다시 알리지 않는다', async ({ onTestFinished }) => {
  useSharedCookie()
  const notice = vi.spyOn(BroadcastChannel.prototype, 'postMessage')
  onTestFinished(() => notice.mockRestore())
  await login({ email: users.A.email, password: 'fixture-password' })
  await me(new AbortController().signal)
  expect(notice.mock.calls).toEqual([[ids.A]])
})

test('이전 계정의 로그아웃 성공이 늦게 와도 새로 로그인한 계정의 탭 ID를 지우지 않는다', async () => {
  const received = holdResponse()
  const response = holdResponse()
  server.use(
    http.delete(endpoint('/session'), async () => {
      received.release()
      await response.pending
      return new HttpResponse(null, { status: 204 })
    }),
    http.post(endpoint('/login'), () => HttpResponse.json<LoginResult>({ userId: ids.B, mustChangePassword: false })),
  )
  resetTabUserPage()
  sessionStorage.setItem(tabUserKey, ids.A)
  const late = logout()
  await received.pending
  await login({ email: users.B.email, password: 'fixture-password' })
  response.release()
  await late
  expect(tabUser()).toBe(ids.B)
})

test('다른 계정으로 로그인하면 이전 계정의 알림을 다시 표시하지 않는다', async () => {
  const cookie = useSharedCookie()
  const { client, input } = renderRoute('/account')
  await screen.findByRole('button', { name: chipName.A })
  await waitFor(() => expect(client.isFetching()).toBe(0))
  const message = '‘주문’을 추가했습니다.'
  toast(message)
  expect(await screen.findByText(message)).toBeVisible()

  cookie.account = 'B'
  await act(() => client.refetchQueries({ queryKey: ['console-session'] }))
  await screen.findByRole('heading', { name: '로그인' })
  server.use(
    http.post(endpoint('/login'), () => HttpResponse.json<LoginResult>({ userId: ids.B, mustChangePassword: false })),
  )
  await input.type(screen.getByLabelText('이메일'), users.B.email)
  await input.type(screen.getByLabelText('암호'), 'fixture-password')
  await input.click(screen.getByRole('button', { name: '로그인' }))
  await screen.findByRole('button', { name: /슬롯 3\/9/ })
  toast('새 알림')
  expect(await screen.findByText('새 알림')).toBeVisible()
  expect(screen.queryByText(message)).not.toBeInTheDocument()
})
