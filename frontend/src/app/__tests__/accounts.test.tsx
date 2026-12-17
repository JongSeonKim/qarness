import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { tabUser } from '@/api/accounts'
import type {
  ContractError,
  CurrentUser,
  Issued,
  KeyStatus,
  LoginResult,
  TemporaryPassword,
  User,
} from '@/api/schema.gen'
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
const server = setupServer(http.get(endpoint('/projects'), () => HttpResponse.json([])))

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

function showRoute(path: string, client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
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

test('새 탭의 암호 변경 안내는 명시적으로 로그아웃할 때만 세션을 종료한다', async () => {
  const end = vi.fn()
  server.use(
    http.get(endpoint('/me'), () =>
      end.mock.calls.length
        ? HttpResponse.json<ContractError>(
            { code: 'SESSION_EXPIRED', reason: 'expired', retryable: false },
            { status: 401 },
          )
        : HttpResponse.json<ContractError>(
            { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
            { status: 403 },
          ),
    ),
    http.delete(endpoint('/session'), ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBeNull()
      end()
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/login')
  expect(await screen.findByRole('heading', { name: '암호 변경은 처음 로그인한 탭에서 계속하세요' })).toBeVisible()
  expect(screen.queryByRole('button', { name: '로그인' })).toBeNull()
  expect(end).not.toHaveBeenCalled()
  await input.click(screen.getByRole('button', { name: '로그아웃' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(end).toHaveBeenCalledTimes(1)
})

test('새로고침 뒤 탭 사용자로 로그아웃하면 모든 조회와 변경 캐시를 지운다', async () => {
  const client = new QueryClient()
  const ended = vi.fn()
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  client.setQueryData(['private', adminId], [{ value: 'cache' }])
  client.getMutationCache().build(client, { mutationKey: ['private-mutation'] })
  server.use(
    http.get(endpoint('/me'), () =>
      ended.mock.calls.length
        ? HttpResponse.json<ContractError>(
            { code: 'SESSION_EXPIRED', reason: 'expired', retryable: false },
            { status: 401 },
          )
        : HttpResponse.json(fullAdmin),
    ),
    http.delete(endpoint('/session'), ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(adminId)
      ended()
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/', client)
  await input.click(await screen.findByRole('button', { name: '로그아웃' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(tabUser()).toBeNull()
  expect(client.getQueryData(['private', adminId])).toBeUndefined()
  expect(client.getMutationCache().getAll()).toEqual([])
})

test('내 정보 조회에서 세션이 만료되면 로그인 상태와 나머지 캐시도 지운다', async () => {
  const client = new QueryClient()
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  client.setQueryData(['another-protected-query'], 'cache')
  client.getMutationCache().build(client, { mutationKey: ['pending-form'] })
  server.use(
    http.get(endpoint('/me'), () =>
      HttpResponse.json<ContractError>(
        { code: 'SESSION_EXPIRED', reason: 'expired', retryable: false },
        { status: 401 },
      ),
    ),
  )
  showRoute('/', client)
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(tabUser()).toBeNull()
  expect(client.getQueryData(['another-protected-query'])).toBeUndefined()
  expect(client.getMutationCache().getAll()).toEqual([])
})

test('다른 탭에서 계정을 바꾸면 현재 탭 쓰기를 새 계정으로 재전송하지 않는다', async () => {
  const sent = vi.fn()
  let signedIn = fullAdmin
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(signedIn)),
    http.get(endpoint('/users'), () => HttpResponse.json(roster)),
    http.post(endpoint('/users'), ({ request }) => {
      sent(request.headers.get('X-QA-User'))
      expect(request.headers.get('X-QA-User')).not.toBe(signedIn.id)
      return HttpResponse.json<ContractError>(
        { code: 'FORBIDDEN', reason: 'wrong account', retryable: false },
        { status: 403 },
      )
    }),
  )
  const input = showRoute('/admin/users')
  await input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
  const form = within(screen.getByRole('dialog', { name: '사용자 만들기' }))
  await input.type(form.getByLabelText('이메일'), 'new@example.org')
  signedIn = { ...fullAdmin, id: memberId, email: 'other@example.org' }
  await input.click(form.getByRole('button', { name: '만들기' }))
  expect(await form.findByRole('alert')).toHaveTextContent('권한이 없습니다')
  await waitFor(() => expect(sent).toHaveBeenCalledExactlyOnceWith(adminId))
  expect(tabUser()).toBe(adminId)
})

test('일반 사용자가 작성 키를 발급·교체·폐기하고 확인한 뒤에만 결과를 닫는다', async () => {
  const member: CurrentUser = {
    ...fullAdmin,
    id: memberId,
    email: 'writer@example.org',
    role: 'user',
    isAdmin: false,
    allProjectsAccess: false,
    adminCounts: null,
  }
  const first: Issued = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: '2026-12-18T00:00:00Z',
    secret: 'qwa_' + 'A'.repeat(44),
  }
  const second: Issued = {
    keyId: '22222222-2222-4222-8222-222222222222',
    issuedAt: '2026-12-18T01:00:00Z',
    secret: 'qwa_' + 'b'.repeat(44),
  }
  let current: KeyStatus | null = null
  const keyPath = endpoint('/me/author-key')
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(member)),
    http.get(keyPath, () => HttpResponse.json(current)),
    http.post(keyPath, async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(memberId)
      expect(await request.text()).toBe('')
      current = { keyId: first.keyId, issuedAt: first.issuedAt }
      return HttpResponse.json(first, { status: 201 })
    }),
    http.put(keyPath, async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(memberId)
      expect(await request.json()).toEqual({ keyId: first.keyId })
      current = { keyId: second.keyId, issuedAt: second.issuedAt }
      return HttpResponse.json(second)
    }),
    http.delete(keyPath, async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(memberId)
      expect(await request.json()).toEqual({ keyId: second.keyId })
      current = null
      return new HttpResponse(null, { status: 204 })
    }),
  )
  sessionStorage.setItem('qarness-web:tab-user', memberId)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/', client)
  const topBar = await screen.findByRole('navigation', { name: '계정' })
  await input.click(within(topBar).getByRole('link', { name: member.email }))

  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
  const issued = within(await screen.findByRole('dialog', { name: '작성 키를 발급했습니다' }))
  expect(issued.getByText(first.secret)).toBeVisible()
  const acknowledgement = issued.getByRole('checkbox', { name: '복사했거나 전달했습니다' })
  const close = issued.getByRole('button', { name: '닫기' })
  expect(close).toBeDisabled()
  await input.click(issued.getByRole('button', { name: '결과 창 닫기' }))
  expect(acknowledgement).toHaveFocus()
  await input.keyboard('{Escape}')
  expect(issued.getByText(first.secret)).toBeVisible()
  expect(issued.getByRole('status')).toHaveTextContent('복사했거나 전달했는지 확인하세요.')
  await input.click(issued.getByRole('button', { name: '작성 키 복사' }))
  expect(await navigator.clipboard.readText()).toBe(first.secret)
  expect(acknowledgement).not.toBeChecked()
  await input.click(acknowledgement)
  await waitFor(() => expect(close).toBeEnabled())
  await input.click(close)
  expect(screen.queryByText(first.secret)).not.toBeInTheDocument()
  expect(await within(panel).findByText(first.keyId)).toBeVisible()
  expect(client.getQueryData(['author-key-status', memberId])).toEqual({ keyId: first.keyId, issuedAt: first.issuedAt })

  await input.click(within(panel).getByRole('button', { name: '교체' }))
  const rotate = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  expect(rotate.getByText(first.keyId)).toBeVisible()
  await input.click(rotate.getByRole('button', { name: '교체' }))
  const rotated = within(await screen.findByRole('dialog', { name: '작성 키를 교체했습니다' }))
  expect(rotated.getByText(second.secret)).toBeVisible()
  expect(rotated.getByText('작성 Agent MCP를 다시 연결하세요.')).toBeVisible()
  await input.click(rotated.getByRole('checkbox'))
  const closeRotated = rotated.getByRole('button', { name: '닫기' })
  await waitFor(() => expect(closeRotated).toBeEnabled())
  await input.click(closeRotated)
  expect(screen.queryByText(second.secret)).not.toBeInTheDocument()

  await input.click(within(panel).getByRole('button', { name: '폐기' }))
  const revoke = within(await screen.findByRole('dialog', { name: '작성 키를 폐기할까요?' }))
  expect(revoke.getByText(second.keyId)).toBeVisible()
  await input.click(revoke.getByRole('button', { name: '폐기' }))
  expect(await within(panel).findByText('발급한 작성 키가 없습니다.')).toBeVisible()
})

test.each(['조회', '발급', '교체', '폐기'])(
  '%s 중 작성 계정이 비활성이면 키 영역만 안내로 바뀐다',
  async (operation) => {
    const key: KeyStatus = {
      keyId: '11111111-1111-4111-8111-111111111111',
      issuedAt: '2026-12-18T00:00:00Z',
    }
    const inactive = () =>
      HttpResponse.json<ContractError>(
        { code: 'AUTHOR_ACCOUNT_DISABLED', reason: 'Author account disabled', retryable: false },
        { status: 409 },
      )
    const path = endpoint('/me/author-key')
    const read = vi.fn(() => {
      if (operation === '조회') return inactive()
      return HttpResponse.json(operation === '발급' ? null : key)
    })
    const write = vi.fn(inactive)
    server.use(
      http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
      http.get(path, read),
      http.post(path, write),
      http.put(path, write),
      http.delete(path, write),
    )
    sessionStorage.setItem('qarness-web:tab-user', adminId)
    const input = showRoute('/account')

    if (operation !== '조회') {
      const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
      const action = operation === '발급' ? '작성 키 발급' : operation
      await input.click(await within(panel).findByRole('button', { name: action }))
      if (operation !== '발급') {
        const confirm = within(await screen.findByRole('dialog'))
        await input.click(confirm.getByRole('button', { name: action }))
      }
      expect(write).toHaveBeenCalledTimes(1)
    }

    const unavailable = await screen.findByRole('region', { name: '작성 Agent 계정이 비활성화되었습니다' })
    expect(within(unavailable).getByText('키를 관리하려면 관리자에게 문의하세요.')).toBeVisible()
    expect(within(unavailable).queryByText(key.keyId)).not.toBeInTheDocument()
    expect(within(unavailable).queryByRole('button')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '계정 설정' })).toBeVisible()
    expect(screen.getByLabelText('현재 암호')).toBeEnabled()
    expect(screen.getByLabelText('새 암호', { exact: true })).toBeEnabled()
    expect(read).toHaveBeenCalledTimes(1)
  },
)
