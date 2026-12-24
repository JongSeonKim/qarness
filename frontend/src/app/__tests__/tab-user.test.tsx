import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { AccountError, login, logout, me, resetTabUserPage, tabUser } from '@/api/accounts'
import type { ContractError, CurrentUser, LoginResult } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { environmentHandler } from '@/test/environment'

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
const server = setupServer(environmentHandler)

let meState: AccountKey | 'none' | 'restricted' = 'none'
let loginKey: AccountKey = 'A'

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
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
] as const

test.each(tabUserScenarios)('탭 계정: $initial · $events → 저장 $stored, 사용 $usable', async (scenario) => {
  useAccounts()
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
        return HttpResponse.json(users[scenario.displayed])
      }),
      http.get(endpoint('/projects'), () => {
        projectCalls += 1
        return HttpResponse.json([])
      }),
    )
    resetTabUserPage()
    if (scenario.stored) sessionStorage.setItem(tabUserKey, ids[scenario.stored])
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    client.setQueryData(['console-session'], { state: 'full', user: users[scenario.displayed] })
    const router = makeRouter(createMemoryHistory({ initialEntries: ['/'] }))
    render(
      <StrictMode>
        <QueryClientProvider client={client}>
          <RouterProvider router={router} />
        </QueryClientProvider>
      </StrictMode>,
    )
    expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
    const firstProjectCalls = projectCalls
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
        return HttpResponse.json<ContractError>(
          { code: 'SESSION_EXPIRED', reason: 'expired', retryable: false },
          { status: 401 },
        )
      }
      return HttpResponse.json(users.B)
    }),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
  )
  resetTabUserPage()
  sessionStorage.setItem(tabUserKey, ids.A)
  function renderPage() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const router = makeRouter(createMemoryHistory({ initialEntries: ['/'] }))
    render(
      <StrictMode>
        <QueryClientProvider client={client}>
          <RouterProvider router={router} />
        </QueryClientProvider>
      </StrictMode>,
    )
  }
  renderPage()
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(tabUser()).toBeNull()
  cleanup()
  signedIn = true
  renderPage()
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  expect(tabUser()).toBe(ids.B)
})
