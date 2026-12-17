import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { tabUser } from '@/api/accounts'
import type { ContractError, CurrentUser, LoginResult, TemporaryPassword, User } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'

const endpoint = (path: string) => `*/api/v1/console${path}`
const adminId = 'a3cfa240-84e3-4990-83e6-e9fb4f89d528'
const memberId = '8cb48973-03fd-46ba-a072-37c76f67d5cb'
const fullAdmin: CurrentUser = {
  id: adminId,
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}
const roster: User[] = [
  {
    userId: adminId,
    email: fullAdmin.email,
    role: 'admin',
    status: 'active',
    mustChangePassword: false,
    expiresAt: null,
    version: 1,
  },
]
const server = setupServer()

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  sessionStorage.clear()
  server.resetHandlers()
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

function showRoute(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  const input = userEvent.setup()
  render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return input
}

test('첫 로그인에서 CLI 안내 없이 임시 암호를 변경하고 원래 화면을 연다', async () => {
  let state: 'anonymous' | 'restricted' | 'full' = 'anonymous'
  server.use(
    http.get(endpoint('/me'), () => {
      if (state === 'full') return HttpResponse.json(fullAdmin)
      const code = state === 'anonymous' ? 'SESSION_EXPIRED' : 'PASSWORD_CHANGE_REQUIRED'
      return HttpResponse.json<ContractError>(
        { code, reason: code, retryable: false },
        { status: state === 'anonymous' ? 401 : 403 },
      )
    }),
    http.post(endpoint('/login'), async ({ request }) => {
      expect(await request.json()).toEqual({ email: fullAdmin.email, password: 'fixture-temporary' })
      state = 'restricted'
      return HttpResponse.json<LoginResult>({ userId: adminId, mustChangePassword: true })
    }),
    http.put(endpoint('/me/password'), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(adminId)
      expect(await request.json()).toEqual({ newPassword: 'Fixture replacement 9!' })
      state = 'full'
      return new HttpResponse(null, { status: 204 })
    }),
    http.get(endpoint('/users'), () => HttpResponse.json(roster)),
  )

  const input = showRoute('/admin/users')
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(screen.queryByText(/qarness users|docker compose/i)).toBeNull()
  await input.type(screen.getByLabelText('이메일'), fullAdmin.email)
  await input.type(screen.getByLabelText('암호', { exact: true }), 'fixture-temporary')
  await input.click(screen.getByRole('button', { name: '로그인' }))

  expect(await screen.findByRole('heading', { name: '암호 바꾸기' })).toBeVisible()
  expect(tabUser()).toBe(adminId)
  await input.type(screen.getByLabelText('새 암호', { exact: true }), 'Fixture replacement 9!')
  await input.type(screen.getByLabelText('새 암호 확인'), 'Fixture replacement 9!')
  await input.click(screen.getByRole('button', { name: '저장' }))

  expect(await screen.findByRole('heading', { name: '사용자' })).toBeVisible()
  expect(await screen.findByRole('button', { name: '사용자 만들기' })).toBeVisible()
})

test('사용자 발급 결과는 전달 확인 뒤 닫히며 화면에서 임시 암호를 버린다', async () => {
  const issued: TemporaryPassword = {
    userId: memberId,
    temporaryPassword: 'Q'.repeat(16),
    expiresAt: '2026-12-18T00:00:00Z',
    version: 1,
  }
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json(roster)),
    http.post(endpoint('/users'), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(adminId)
      expect(await request.json()).toEqual({ email: 'member@example.org' })
      return HttpResponse.json(issued, { status: 201 })
    }),
  )
  const input = showRoute('/admin/users')
  await input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
  const create = within(await screen.findByRole('dialog', { name: '사용자 만들기' }))
  await input.type(create.getByLabelText('이메일'), 'member@example.org')
  await input.click(create.getByRole('button', { name: '만들기' }))
  const dialog = await screen.findByRole('dialog', { name: '사용자를 만들었습니다' })
  expect(within(dialog).getByText(issued.temporaryPassword)).toBeVisible()
  expect(within(dialog).getByRole('button', { name: '닫기' })).toBeDisabled()
  await input.keyboard('{Escape}')
  expect(dialog).toBeVisible()
  await input.click(within(dialog).getByRole('checkbox', { name: '복사했거나 전달했습니다' }))
  await input.click(within(dialog).getByRole('button', { name: '닫기' }))
  expect(screen.queryByText(issued.temporaryPassword)).toBeNull()
})
