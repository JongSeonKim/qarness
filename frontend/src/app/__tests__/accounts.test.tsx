import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { toast } from 'sonner'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { tabUser } from '@/api/accounts'
import type {
  AuditPage,
  ContractError,
  CurrentUser,
  Issued,
  KeyStatus,
  LoginResult,
  TemporaryPassword,
  User,
} from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { clickTwiceBeforeRender } from '@/test/click-twice-before-render'
import { refusal } from '@/test/contract-error'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { streams } from '@/test/event-source'
import { forbidWrite, sessions } from '@/test/forbidden-write'
import { holdResponse } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'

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
const server = setupServer(
  inboxHandler,
  workloadHandler,
  environmentHandler,
  http.get(endpoint('/projects'), () => HttpResponse.json([])),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  toast.dismiss()
  vi.useRealTimers()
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

async function chooseUserAction(input: ReturnType<typeof showRoute>, email: string, action: string) {
  await input.click(await screen.findByRole('button', { name: `${email} 동작` }))
  await input.click(await screen.findByRole('menuitem', { name: action }))
}

async function flushPromises() {
  await act(async () => {
    for (let i = 0; i < 5; i += 1) await Promise.resolve()
  })
}

test('첫 로그인에서 CLI 안내 없이 임시 암호를 변경하고 원래 화면을 연다', async ({ onTestFinished }) => {
  const replacement = 'a1' + '\u{20000}'.repeat(62)
  const overlong = replacement + 'z'
  const submitChange = vi.fn()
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
      submitChange()
      expect(request.headers.get('X-QA-User')).toBe(adminId)
      expect(await request.json()).toEqual({ newPassword: replacement })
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

  expect(await screen.findByRole('heading', { name: '암호 변경' })).toBeVisible()
  expect(tabUser()).toBe(adminId)
  const notice = vi.spyOn(BroadcastChannel.prototype, 'postMessage')
  onTestFinished(() => notice.mockRestore())
  const passwordField = screen.getByLabelText('새 암호', { exact: true })
  const confirmationField = screen.getByLabelText('새 암호 확인')
  expect(passwordField).toHaveAccessibleDescription('8~64자, 영문자와 숫자를 각각 하나 이상 포함하세요.')
  expect(passwordField).toHaveAttribute('passwordrules', expect.stringContaining('required: digit;'))

  await input.click(passwordField)
  await input.paste(overlong)
  await input.click(confirmationField)
  await input.paste(overlong)
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('암호 조건을 모두 충족해 주세요.')
  expect(passwordField).toHaveValue(overlong)
  expect(confirmationField).toHaveValue(overlong)
  expect(submitChange).not.toHaveBeenCalled()

  await input.clear(passwordField)
  await input.clear(confirmationField)
  await input.click(passwordField)
  await input.paste(replacement)
  await input.click(confirmationField)
  await input.paste(replacement)
  await input.click(screen.getByRole('button', { name: '저장' }))

  expect(await screen.findByRole('heading', { name: '사용자' })).toBeVisible()
  expect(await screen.findByRole('table', { name: '사용자' })).toBeVisible()
  expect(await screen.findByRole('button', { name: '사용자 만들기' })).toBeVisible()
  expect(submitChange).toHaveBeenCalledTimes(1)
  expect(notice.mock.calls).toEqual([[adminId]])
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
  expect(tabUser()).toBeNull()
  expect(screen.queryByRole('button', { name: '로그인' })).toBeNull()
  expect(end).not.toHaveBeenCalled()
  await input.click(screen.getByRole('button', { name: '로그아웃' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(end).toHaveBeenCalledTimes(1)
})

test('만료로 탭 ID를 지운 뒤 다른 탭에서 다른 계정으로 로그인하면 이 페이지는 다시 저장하지 않는다', async () => {
  const otherUser: CurrentUser = { ...fullAdmin, id: memberId, email: 'other@example.org' }
  let meCalls = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      if (meCalls === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'SESSION_EXPIRED', reason: 'expired', retryable: false },
          { status: 401 },
        )
      }
      return HttpResponse.json(otherUser)
    }),
  )
  showRoute('/login')
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(tabUser()).toBeNull()
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    await Promise.resolve()
  })
  await waitFor(() => expect(meCalls).toBe(2))
  expect(tabUser()).toBeNull()
})

test('로그아웃으로 탭 ID를 지운 뒤 다른 탭에서 다른 계정으로 로그인해도 이 페이지는 다시 저장하지 않는다', async () => {
  const otherUser: CurrentUser = { ...fullAdmin, id: memberId, email: 'other@example.org' }
  let meCalls = 0
  let otherSignedIn = false
  let loggedOut = false
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      if (otherSignedIn) return HttpResponse.json(otherUser)
      if (!loggedOut) return HttpResponse.json(fullAdmin)
      return HttpResponse.json<ContractError>(
        { code: 'SESSION_EXPIRED', reason: 'expired', retryable: false },
        { status: 401 },
      )
    }),
    http.delete(endpoint('/session'), () => {
      loggedOut = true
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/')
  await input.click(await screen.findByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '로그아웃' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(tabUser()).toBeNull()
  const before = meCalls
  otherSignedIn = true
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    await Promise.resolve()
  })
  await waitFor(() => expect(meCalls).toBeGreaterThan(before))
  expect(tabUser()).toBeNull()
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
  await input.click(await screen.findByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '로그아웃' }))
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

test('관리자 사용자 목록은 임시 암호 만료 전후를 알리고 행 메뉴에서 암호를 재설정할 수 있다', async () => {
  vi.setSystemTime(new Date(2026, 11, 15, 13, 12, 0))
  const expiresAt = new Date(2026, 11, 16, 13, 12, 0).toISOString()
  const expiredAt = new Date(2026, 11, 14, 13, 12, 0).toISOString()
  const activeId = '5b58ff36-65d0-4ae2-98b1-a74f3e5d2e22'
  const disabledId = '6f47fd18-4b27-4aa8-a4a4-93e2a8f9d111'
  const listed: User[] = [
    {
      userId: adminId,
      email: fullAdmin.email,
      role: 'admin',
      status: 'active',
      mustChangePassword: false,
      expiresAt: null,
      version: 1,
    },
    {
      userId: memberId,
      email: 'active-member@example.org',
      role: 'user',
      status: 'active',
      mustChangePassword: true,
      expiresAt,
      version: 1,
    },
    {
      userId: 'fa1c5a77-064b-40b1-badd-32ca20878dee',
      email: 'expired@example.org',
      role: 'user',
      status: 'active',
      mustChangePassword: true,
      expiresAt: expiredAt,
      version: 1,
    },
    {
      userId: activeId,
      email: 'observer@example.org',
      role: 'user',
      status: 'active',
      mustChangePassword: false,
      expiresAt: null,
      version: 1,
    },
    {
      userId: disabledId,
      email: 'disabled@example.org',
      role: 'user',
      status: 'disabled',
      mustChangePassword: false,
      expiresAt: null,
      version: 1,
    },
  ]
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json(listed)),
  )

  const input = showRoute('/admin/users')
  const table = within(await screen.findByRole('table', { name: '사용자' }))
  const selfHeader = table.getByRole('rowheader', { name: `${fullAdmin.email} 나` })
  const selfRow = selfHeader.closest('tr')
  expect(selfRow).not.toBeNull()
  const selfCells = within(selfRow!).getAllByRole('cell')
  expect(selfCells[0]).toHaveTextContent('관리자')
  expect(selfCells[1]).toHaveTextContent(/^활성$/)
  expect(selfCells[2]).toHaveAccessibleName('없음')
  expect(within(selfRow!).queryByRole('button')).toBeNull()

  const activeRow = table.getByRole('rowheader', { name: 'active-member@example.org' }).closest('tr')
  expect(activeRow).not.toBeNull()
  const activeCells = within(activeRow!).getAllByRole('cell')
  expect(activeCells[0]).toHaveTextContent('사용자')
  const needsPassword = within(activeRow!).getByText('암호 변경 필요')
  const upcoming = '임시 암호는 12. 16. 13:12에 만료됩니다.'
  expect(needsPassword).toHaveAccessibleDescription(upcoming)
  await input.hover(needsPassword)
  expect(await screen.findByText(upcoming)).toBeVisible()
  expect(needsPassword).toHaveAccessibleDescription(upcoming)
  await input.unhover(needsPassword)
  const actions = within(activeRow!).getByRole('button', { name: 'active-member@example.org 동작' })
  actions.focus()
  await input.keyboard('{ArrowDown}')
  const menu = within(await screen.findByRole('menu'))
  expect(menu.getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['암호 재설정', '비활성화'])
  await input.keyboard('{Enter}')
  const confirm = within(await screen.findByRole('dialog', { name: '암호를 재설정할까요?' }))
  await input.click(confirm.getByRole('button', { name: '취소' }))
  await waitFor(() => expect(actions).toHaveFocus())

  const expired = table.getByText('임시 암호 만료')
  const past = '임시 암호는 12. 14. 13:12에 만료됐습니다.'
  expect(expired).toHaveAccessibleDescription(past)
  await input.tab()
  expect(expired).toHaveFocus()
  expect(await screen.findByText(past)).toBeVisible()
  expect(expired).toHaveAccessibleDescription(past)

  const activeNoExpiryRow = table.getByRole('rowheader', { name: 'observer@example.org' }).closest('tr')
  expect(activeNoExpiryRow).not.toBeNull()
  const activeNoExpiryCells = within(activeNoExpiryRow!).getAllByRole('cell')
  expect(activeNoExpiryCells[1]).toHaveTextContent(/^활성$/)
  expect(within(activeNoExpiryRow!).getByRole('button', { name: 'observer@example.org 동작' })).toBeVisible()

  const disabledRow = table.getByRole('rowheader', { name: 'disabled@example.org' }).closest('tr')
  expect(disabledRow).not.toBeNull()
  const disabledCells = within(disabledRow!).getAllByRole('cell')
  expect(disabledCells[1]).toHaveTextContent('비활성')
  await input.click(within(disabledRow!).getByRole('button', { name: 'disabled@example.org 동작' }))
  const disabledMenu = within(await screen.findByRole('menu'))
  expect(disabledMenu.getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['재활성화'])
  await input.keyboard('{Escape}')

  const dashes = screen.getAllByText('—')
  expect(dashes.length).toBeGreaterThan(0)
  for (const dash of dashes) expect(dash).toBeVisible()
})

test('관리자가 아닌 사용자가 사용자 주소에 직접 들어오면 목록을 요청하지 않고 권한 안내를 보인다', async () => {
  const member: CurrentUser = {
    ...fullAdmin,
    id: memberId,
    email: 'writer@example.org',
    role: 'user',
    isAdmin: false,
    allProjectsAccess: false,
    adminCounts: null,
  }
  let userRequests = 0
  sessionStorage.setItem('qarness-web:tab-user', memberId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(member)),
    http.get(endpoint('/users'), () => {
      userRequests += 1
      return HttpResponse.json<User[]>([])
    }),
  )

  const input = showRoute('/admin/users')
  const alert = await screen.findByRole('alert')
  expect(screen.getByRole('heading', { name: '사용자' })).toBeVisible()
  expect(within(alert).getByText('접근 권한이 없습니다.')).toBeVisible()
  expect(within(alert).getByText('접근이 필요하면 관리자에게 문의하세요.')).toBeVisible()
  expect(screen.queryByRole('button', { name: '사용자 만들기' })).toBeNull()
  expect(screen.queryByRole('button', { name: '다시 시도' })).toBeNull()
  expect(screen.queryByRole('table')).toBeNull()
  expect(userRequests).toBe(0)
  const header = screen.getByRole('banner')
  const location = within(header).getByRole('button', { name: '현재 위치 사용자 · 화면 전환' })
  expect(location).toHaveTextContent('사용자')
  const nav = screen.getByRole('navigation', { name: '사이드바' })
  expect(within(nav).getAllByRole('link')).toHaveLength(10)
  expect(within(nav).queryByRole('link', { name: '사용자' })).toBeNull()
  await input.click(location)
  const menu = await screen.findByRole('menu')
  expect(within(menu).getAllByRole('menuitem')).toHaveLength(10)
  expect(within(menu).queryByRole('menuitem', { name: '사용자' })).toBeNull()
  expect(within(menu).queryByRole('menuitem', { name: '프로젝트' })).toBeNull()
})

test('사용자 목록 조회가 FORBIDDEN이면 권한 안내만 보이고 만들기와 다시 시도가 없다', async () => {
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () =>
      HttpResponse.json<ContractError>({ code: 'FORBIDDEN', reason: 'forbidden', retryable: false }, { status: 403 }),
    ),
  )

  showRoute('/admin/users')
  const alert = await screen.findByRole('alert')
  expect(screen.getByRole('heading', { name: '사용자' })).toBeVisible()
  expect(screen.getAllByText('접근 권한이 없습니다.')).toHaveLength(1)
  expect(screen.getAllByText('접근이 필요하면 관리자에게 문의하세요.')).toHaveLength(1)
  expect(within(alert).getByText('접근 권한이 없습니다.')).toBeVisible()
  expect(screen.queryByRole('button', { name: '사용자 만들기' })).toBeNull()
  expect(screen.queryByRole('button', { name: '다시 시도' })).toBeNull()
  expect(screen.queryByRole('table')).toBeNull()
  expect(screen.queryByRole('row')).toBeNull()
})

test('목록을 본 뒤 재조회가 FORBIDDEN이면 사용자 행을 치우고 권한 안내만 보인다', async () => {
  const issued: TemporaryPassword = {
    userId: '6f47fd18-4b27-4aa8-a4a4-93e2a8f9d111',
    temporaryPassword: 'Q'.repeat(15) + '2',
    expiresAt: '2026-12-18T00:00:00Z',
    version: 1,
  }
  let userRequests = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), (): HttpResponse<ContractError | User[]> => {
      userRequests += 1
      if (userRequests === 1) {
        return HttpResponse.json<User[]>([
          ...roster,
          {
            userId: memberId,
            email: 'visible-member@example.org',
            role: 'user',
            status: 'active',
            mustChangePassword: false,
            expiresAt: null,
            version: 1,
          },
        ])
      }
      return HttpResponse.json<ContractError>(
        { code: 'FORBIDDEN', reason: 'forbidden', retryable: false },
        { status: 403 },
      )
    }),
    http.post(endpoint('/users'), () => HttpResponse.json(issued, { status: 201 })),
  )

  const input = showRoute('/admin/users')
  expect(await screen.findByRole('rowheader', { name: 'visible-member@example.org' })).toBeVisible()
  const heading = screen.getByRole('heading', { name: '사용자' })
  await input.click(screen.getByRole('button', { name: '사용자 만들기' }))
  const create = within(await screen.findByRole('dialog', { name: '사용자 만들기' }))
  await input.type(create.getByLabelText('이메일'), 'new@example.org')
  await input.click(create.getByRole('button', { name: '만들기' }))
  const resultDialog = await screen.findByRole('dialog', { name: '사용자를 만들었습니다' })
  await waitFor(() => expect(screen.queryByText('visible-member@example.org')).toBeNull())
  expect(screen.getByText('접근 권한이 없습니다.')).toBeInTheDocument()
  expect(screen.getByText('접근이 필요하면 관리자에게 문의하세요.')).toBeInTheDocument()
  expect(screen.queryByText('사용자 만들기')).toBeNull()
  expect(resultDialog).toBeVisible()
  await input.click(within(resultDialog).getByRole('button', { name: '닫기' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('접근 권한이 없습니다.')
  expect(screen.queryByRole('table')).toBeNull()
  expect(heading).toHaveFocus()
})

test('재설정 경합 뒤 재조회가 거절되면 권한 안내만 보인다', async () => {
  let forbidUsers = false
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), (): HttpResponse<ContractError | User[]> => {
      if (!forbidUsers) {
        return HttpResponse.json<User[]>([
          ...roster,
          {
            userId: memberId,
            email: 'reset-target@example.org',
            role: 'user',
            status: 'active',
            mustChangePassword: false,
            expiresAt: null,
            version: 1,
          },
        ])
      }
      return HttpResponse.json<ContractError>(
        { code: 'FORBIDDEN', reason: 'forbidden', retryable: false },
        { status: 403 },
      )
    }),
    http.post(endpoint(`/users/${memberId}/temporary-password`), () => {
      forbidUsers = true
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'stale', retryable: false },
        { status: 409 },
      )
    }),
  )

  const input = showRoute('/admin/users')
  await chooseUserAction(input, 'reset-target@example.org', '암호 재설정')
  const dialog = within(await screen.findByRole('dialog', { name: '암호를 재설정할까요?' }))
  await input.click(dialog.getByRole('button', { name: '암호 재설정' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('접근 권한이 없습니다.')
  expect(within(alert).getByText('접근이 필요하면 관리자에게 문의하세요.')).toBeVisible()
  expect(screen.queryByText('사용자 정보가 바뀌었습니다. 최신 목록에서 다시 확인하세요.')).toBeNull()
  expect(screen.queryByText('reset-target@example.org')).toBeNull()
  expect(screen.queryByRole('table')).toBeNull()
})

test('일반 사용자 목록 조회 실패에는 권한 안내가 없다', async () => {
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () =>
      HttpResponse.json<ContractError>({ code: 'UNAVAILABLE', reason: 'offline', retryable: true }, { status: 503 }),
    ),
  )

  showRoute('/admin/users')
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('사용자 목록을 불러오지 못했습니다.')
  expect(alert).not.toHaveTextContent('권한')
  expect(screen.queryByText('접근 권한이 없습니다.')).toBeNull()
  expect(screen.queryByText('접근이 필요하면 관리자에게 문의하세요.')).toBeNull()
  expect(screen.queryByRole('button', { name: '사용자 만들기' })).toBeNull()
})

test('감사 기록에서 사용자 조회가 거절되면 사용자 화면의 재조회에 실패해도 이전 목록을 숨긴다', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const readStatus = vi.fn()
  let status = 200
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/audit-events'), () => HttpResponse.json<AuditPage>({ items: [], nextCursor: null })),
    http.get(endpoint('/users'), () => {
      readStatus(status)
      if (status === 200) return HttpResponse.json(roster)
      const code = status === 403 ? 'FORBIDDEN' : 'UNAVAILABLE'
      return HttpResponse.json<ContractError>({ code, reason: code, retryable: status === 503 }, { status })
    }),
  )

  const input = showRoute('/admin/users', client)
  expect(await screen.findByRole('table', { name: '사용자' })).toBeVisible()

  status = 403
  await input.click(screen.getByRole('link', { name: '감사 기록' }))
  const userFilter = await screen.findByRole('combobox', { name: '사용자' })
  await waitFor(() => expect(userFilter).toBeDisabled())

  status = 503
  await input.click(screen.getByRole('link', { name: '사용자' }))
  await waitFor(() => expect(readStatus).toHaveBeenLastCalledWith(503))
  await waitFor(() => expect(client.isFetching()).toBe(0))
  expect(screen.getByText('접근 권한이 없습니다.')).toBeVisible()
  expect(screen.queryByRole('table', { name: '사용자' })).toBeNull()
  expect(screen.queryByRole('button', { name: '사용자 만들기' })).toBeNull()
})

const staleNotice = '사용자 정보가 바뀌었습니다. 최신 목록에서 다시 확인하세요.'

test.each([403, 503])('사용자는 다시 시도에 %i 뒤 버튼이 사라지면 화면으로 초점을 옮긴다', async (status) => {
  let failure = 0
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () =>
      failure ? refusal(failure === 403 ? 'FORBIDDEN' : 'UNAVAILABLE', failure) : HttpResponse.json(roster),
    ),
  )
  const input = showRoute('/admin/users', client)
  await screen.findByRole('table', { name: '사용자' })

  failure = 503
  const reread = () => act(() => client.invalidateQueries({ queryKey: ['users'] }))
  await reread()
  const button = await screen.findByRole('button', { name: '다시 시도' })
  button.focus()

  failure = status
  await input.keyboard('{Enter}')
  if (status === 403) {
    const notice = await screen.findByRole('alert')
    expect(notice).toHaveTextContent('접근 권한이 없습니다.')
    expect(notice).toHaveFocus()
  } else {
    await waitFor(() => expect(client.isFetching()).toBe(0))
    expect(button).toHaveFocus()
    failure = 0
    await reread()
    await waitFor(() => expect(button).not.toBeInTheDocument())
    expect(screen.getByRole('heading', { name: '사용자', level: 1 })).toHaveFocus()
  }
})

test('사용자 만들기가 10초 뒤 응답을 잃으면 입력을 남기고 생성된 사용자를 다시 읽는다', async ({ onTestFinished }) => {
  const started = holdResponse()
  const response = holdResponse()
  const deadline = new AbortController()
  const email = 'fresh@example.org'
  let created = false
  const user: User = { ...roster[0]!, userId: memberId, role: 'user', email }
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json(created ? [...roster, user] : roster)),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
    http.post(endpoint('/users'), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(adminId)
      expect(await request.json()).toEqual({ email })
      created = true
      started.release()
      await response.pending
      return new HttpResponse(null, { status: 503 })
    }),
  )
  const input = showRoute('/admin/users')
  await input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
  const dialog = within(await screen.findByRole('dialog', { name: '사용자 만들기' }))
  const field = dialog.getByLabelText('이메일')
  await input.type(field, email)
  const timeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(deadline.signal)
  onTestFinished(() => {
    timeout.mockRestore()
    response.release()
  })
  await input.click(dialog.getByRole('button', { name: '만들기' }))
  await started.pending
  expect(timeout).toHaveBeenCalledWith(10_000)
  deadline.abort(new DOMException('', 'TimeoutError'))
  expect(await dialog.findByRole('alert')).toBeVisible()
  expect(field).toHaveValue(email)
  await input.keyboard('{Escape}')
  expect(await screen.findByRole('button', { name: `${email} 동작` })).toBeVisible()
})

test('사용자 쓰기 응답 전에 세션이 끝나면 뒤늦은 실패가 로그인 입력을 지우지 않는다', async () => {
  const started = holdResponse()
  const response = holdResponse()
  let expired = false
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => (expired ? refusal('SESSION_EXPIRED', 401) : HttpResponse.json(fullAdmin))),
    http.get(endpoint('/users'), () => HttpResponse.json(roster)),
    http.post(endpoint('/users'), async () => {
      started.release()
      await response.pending
      return refusal('UNAVAILABLE', 503)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const staleReads: unknown[] = []
  const unsubscribe = client.getQueryCache().subscribe((event) => {
    const key = event.query.queryKey as readonly unknown[]
    if (event.type === 'updated' && event.action.type === 'fetch' && key[0] === 'users' && !tabUser()) {
      staleReads.push(key)
    }
  })
  const input = showRoute('/admin/users', client)
  await input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
  const dialog = within(await screen.findByRole('dialog', { name: '사용자 만들기' }))
  await input.type(dialog.getByLabelText('이메일'), 'created@example.org')
  await input.click(dialog.getByRole('button', { name: '만들기' }))
  await started.pending
  try {
    expired = true
    await act(() => client.invalidateQueries({ queryKey: ['console-session'] }))
    await screen.findByRole('heading', { name: '로그인' })
    await input.type(screen.getByLabelText('이메일'), 'next@example.org')
    staleReads.length = 0
  } finally {
    await act(async () => {
      response.release()
      await new Promise((resolve) => setTimeout(resolve, 30))
    })
    unsubscribe()
  }
  expect(staleReads).toEqual([])
  expect(screen.getByLabelText('이메일')).toHaveValue('next@example.org')
})

test('사용자 만들기 요청은 이메일과 고른 프로젝트를 보내고 중복 오류를 입력에 연결한다', async () => {
  const issued: TemporaryPassword = {
    userId: memberId,
    temporaryPassword: 'Q'.repeat(15) + '2',
    expiresAt: '2026-12-18T00:00:00Z',
    version: 1,
  }
  const requests: unknown[] = []
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json(roster)),
    http.get(endpoint('/projects'), () =>
      HttpResponse.json([
        { id: 'project-a', name: '프로젝트 A' },
        { id: 'project-b', name: '프로젝트 B' },
      ]),
    ),
    http.post(endpoint('/users'), async ({ request }) => {
      requests.push(await request.json())
      if (requests.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'EMAIL_IN_USE', reason: 'duplicate', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(issued, { status: 201 })
    }),
  )

  const input = showRoute('/admin/users')
  await input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
  const dialog = within(await screen.findByRole('dialog', { name: '사용자 만들기' }))
  const email = dialog.getByLabelText('이메일')
  await input.type(email, 'taken@example.org')
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  await input.click(dialog.getByRole('button', { name: '만들기' }))

  const duplicate = await dialog.findByRole('alert')
  expect(duplicate).toHaveTextContent('이미 사용 중인 이메일입니다.')
  expect(email).toHaveAttribute('aria-invalid', 'true')
  expect(email).toHaveAttribute('aria-describedby', duplicate.id)
  expect(email).toHaveAccessibleDescription('이미 사용 중인 이메일입니다.')
  await waitFor(() => expect(email).toHaveFocus())

  await input.type(email, '-x')
  expect(dialog.queryByText('이미 사용 중인 이메일입니다.')).toBeNull()
  expect(email).not.toHaveAttribute('aria-invalid')
  await input.clear(email)
  await input.type(email, 'fresh@example.org')
  await input.click(dialog.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(requests).toHaveLength(2))
  expect(requests[0]).toEqual({ email: 'taken@example.org', projectIds: ['project-b'] })
  expect(requests[1]).toEqual({ email: 'fresh@example.org', projectIds: ['project-b'] })
})

test('암호 재설정이 겹치면 최신 역할을 보여 주고 다시 누를 때만 새 버전으로 요청한다', async () => {
  const held = holdResponse()
  const issued: TemporaryPassword = {
    userId: memberId,
    temporaryPassword: 'Q'.repeat(15) + '2',
    expiresAt: '2026-12-18T00:00:00Z',
    version: 2,
  }
  const bodies: unknown[] = []
  let target: User = {
    userId: memberId,
    email: 'reset-target@example.org',
    role: 'user',
    status: 'active',
    mustChangePassword: false,
    expiresAt: null,
    version: 1,
  }
  let listCalls = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), async () => {
      listCalls += 1
      if (listCalls === 1) return HttpResponse.json([...roster, target])
      await held.pending
      target = { ...target, role: 'admin', version: 2 }
      return HttpResponse.json([...roster, target])
    }),
    http.post(endpoint(`/users/${memberId}/temporary-password`), async ({ request }) => {
      bodies.push(await request.json())
      if (bodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'stale', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(issued)
    }),
  )

  const input = showRoute('/admin/users')
  await chooseUserAction(input, 'reset-target@example.org', '암호 재설정')
  const dialog = within(await screen.findByRole('dialog', { name: '암호를 재설정할까요?' }))
  const submit = dialog.getByRole('button', { name: '암호 재설정' })
  await input.click(submit)
  await waitFor(() => expect(bodies).toHaveLength(1))
  await waitFor(() => expect(listCalls).toBe(2))

  expect(submit).toHaveAttribute('aria-disabled', 'true')
  expect(submit).not.toHaveAttribute('disabled')
  await input.click(submit)
  expect(bodies).toHaveLength(1)

  held.release()
  await waitFor(() => expect(document.activeElement).toHaveTextContent('그사이'))
  expect(dialog.getByText('reset-target@example.org').closest('p')).toHaveTextContent('관리자')
  expect(bodies).toEqual([{ expectedVersion: 1 }])
  await waitFor(() => expect(submit).toHaveAttribute('aria-disabled', 'false'))
  await input.click(submit)
  expect(await screen.findByRole('dialog', { name: '암호를 재설정했습니다' })).toBeVisible()
  expect(bodies).toEqual([{ expectedVersion: 1 }, { expectedVersion: 2 }])
})

test('암호 재설정 경합 뒤에는 409 이후에 시작한 목록 조회 결과만 쓴다', async () => {
  const oldHeld = holdResponse()
  let target: User = {
    userId: memberId,
    email: 'reset-target@example.org',
    role: 'user',
    status: 'active',
    mustChangePassword: false,
    expiresAt: null,
    version: 1,
  }
  let listCalls = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), async () => {
      listCalls += 1
      const snapshot = [...roster, target]
      if (listCalls === 1) return HttpResponse.json(snapshot)
      if (listCalls === 2) {
        await oldHeld.pending
        return HttpResponse.json(snapshot)
      }
      return HttpResponse.json([...roster, { ...target, role: 'admin', version: 2 }])
    }),
    http.post(endpoint(`/users/${memberId}/temporary-password`), () => {
      target = { ...target, role: 'admin', version: 2 }
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'stale', retryable: false },
        { status: 409 },
      )
    }),
  )

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/admin/users', client)
  expect(await screen.findByRole('rowheader', { name: 'reset-target@example.org' })).toBeVisible()
  await act(async () => {
    void client.invalidateQueries({ queryKey: ['users', adminId] })
    await Promise.resolve()
  })
  await waitFor(() => expect(listCalls).toBe(2))
  const row = screen.getByRole('rowheader', { name: 'reset-target@example.org' }).closest('tr')
  expect(row).not.toBeNull()
  await chooseUserAction(input, 'reset-target@example.org', '암호 재설정')
  const dialog = within(await screen.findByRole('dialog', { name: '암호를 재설정할까요?' }))
  await input.click(dialog.getByRole('button', { name: '암호 재설정' }))

  await waitFor(() => expect(listCalls).toBe(3))
  await waitFor(() => expect(document.activeElement).toHaveTextContent('그사이'))
  const targetLine = dialog.getByText('reset-target@example.org').closest('p')
  expect(targetLine).toHaveTextContent('관리자')
  oldHeld.release()
  await act(async () => {
    await Promise.resolve()
  })
  expect(targetLine).toHaveTextContent('관리자')
})

test('암호 재설정 경합 뒤 대상이 비활성이면 창에 남아 더 보낼 수 없다', async () => {
  let target: User = {
    userId: memberId,
    email: 'reset-target@example.org',
    role: 'user',
    status: 'active',
    mustChangePassword: false,
    expiresAt: null,
    version: 1,
  }
  let listCalls = 0
  let posts = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => {
      listCalls += 1
      if (listCalls > 1) target = { ...target, status: 'disabled', version: 2 }
      return HttpResponse.json([...roster, target])
    }),
    http.post(endpoint(`/users/${memberId}/temporary-password`), () => {
      posts += 1
      return HttpResponse.json<ContractError>(
        { code: 'ACCOUNT_DISABLED', reason: 'disabled', retryable: false },
        { status: 403 },
      )
    }),
  )

  const input = showRoute('/admin/users')
  await chooseUserAction(input, 'reset-target@example.org', '암호 재설정')
  const dialog = within(await screen.findByRole('dialog', { name: '암호를 재설정할까요?' }))
  await input.click(dialog.getByRole('button', { name: '암호 재설정' }))

  await waitFor(() => expect(document.activeElement).toHaveTextContent('그사이'))
  expect(dialog.getByRole('button', { name: '암호 재설정' })).toBeDisabled()
  await input.click(dialog.getByRole('button', { name: '취소' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(posts).toBe(1)
  const updatedRow = screen.getByRole('rowheader', { name: 'reset-target@example.org' }).closest('tr')
  expect(updatedRow).not.toBeNull()
  expect(within(updatedRow!).getByText('비활성')).toBeVisible()
  expect(within(updatedRow!).getByRole('button', { name: 'reset-target@example.org 동작' })).toBeVisible()
})

test('암호 재설정 경합 뒤 목록을 읽지 못하면 창을 닫고 안내를 보인다', async () => {
  const target: User = {
    userId: memberId,
    email: 'reset-target@example.org',
    role: 'user',
    status: 'active',
    mustChangePassword: false,
    expiresAt: null,
    version: 1,
  }
  let listCalls = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), (): HttpResponse<ContractError | User[]> => {
      listCalls += 1
      if (listCalls === 1) return HttpResponse.json<User[]>([...roster, target])
      return HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
        { status: 503 },
      )
    }),
    http.post(endpoint(`/users/${memberId}/temporary-password`), () =>
      HttpResponse.json<ContractError>({ code: 'STALE_REVISION', reason: 'stale', retryable: false }, { status: 409 }),
    ),
  )

  const input = showRoute('/admin/users')
  await chooseUserAction(input, 'reset-target@example.org', '암호 재설정')
  const dialog = within(await screen.findByRole('dialog', { name: '암호를 재설정할까요?' }))
  await input.click(dialog.getByRole('button', { name: '암호 재설정' }))

  expect(await screen.findByText(staleNotice)).toBeVisible()
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

test('암호 재설정 경합 뒤 목록 재조회에서 세션이 끝나면 세션을 다시 읽는다', async () => {
  for (const code of ['SESSION_EXPIRED', 'PASSWORD_CHANGE_REQUIRED'] as const) {
    cleanup()
    server.resetHandlers()
    sessionStorage.clear()
    sessionStorage.setItem('qarness-web:tab-user', adminId)
    const status = code === 'SESSION_EXPIRED' ? 401 : 403
    let listCalls = 0
    let expired = false
    const target: User = {
      userId: memberId,
      email: 'reset-target@example.org',
      role: 'user',
      status: 'active',
      mustChangePassword: false,
      expiresAt: null,
      version: 1,
    }
    server.use(
      http.get(endpoint('/me'), () =>
        expired
          ? HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status })
          : HttpResponse.json(fullAdmin),
      ),
      http.get(endpoint('/users'), (): HttpResponse<ContractError | User[]> => {
        listCalls += 1
        if (listCalls === 1) return HttpResponse.json<User[]>([...roster, target])
        return HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status })
      }),
      http.post(endpoint(`/users/${memberId}/temporary-password`), () => {
        expired = true
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'stale', retryable: false },
          { status: 409 },
        )
      }),
    )

    const input = showRoute('/admin/users')
    await chooseUserAction(input, 'reset-target@example.org', '암호 재설정')
    const dialog = within(await screen.findByRole('dialog', { name: '암호를 재설정할까요?' }))
    await input.click(dialog.getByRole('button', { name: '암호 재설정' }))

    expect(
      await screen.findByRole('heading', { name: code === 'SESSION_EXPIRED' ? '로그인' : '암호 변경' }),
    ).toBeVisible()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(listCalls).toBeGreaterThan(1)
  }
})

test('계정이 없어져 창을 닫아야 하면 목록을 다시 읽은 뒤 닫고 제목으로 초점을 옮긴다', async () => {
  const held = holdResponse()
  let listCalls = 0
  const target: User = {
    userId: memberId,
    email: 'reset-target@example.org',
    role: 'user',
    status: 'active',
    mustChangePassword: false,
    expiresAt: null,
    version: 1,
  }
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), async () => {
      listCalls += 1
      if (listCalls === 1) return HttpResponse.json([...roster, target])
      await held.pending
      return HttpResponse.json(roster)
    }),
    http.post(endpoint(`/users/${memberId}/temporary-password`), () =>
      HttpResponse.json<ContractError>({ code: 'NOT_FOUND', reason: 'missing', retryable: false }, { status: 404 }),
    ),
  )

  const input = showRoute('/admin/users')
  await chooseUserAction(input, 'reset-target@example.org', '암호 재설정')
  const dialog = within(await screen.findByRole('dialog', { name: '암호를 재설정할까요?' }))
  await input.click(dialog.getByRole('button', { name: '암호 재설정' }))

  await waitFor(() => expect(listCalls).toBe(2))
  expect(screen.getByRole('dialog', { name: '암호를 재설정할까요?' })).toBeVisible()
  expect(dialog.getByRole('button', { name: '암호 재설정' })).toHaveAttribute('aria-disabled', 'true')
  held.release()

  expect(await screen.findByText(staleNotice)).toBeVisible()
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(screen.queryByRole('rowheader', { name: 'reset-target@example.org' })).toBeNull()
  await waitFor(() => expect(screen.getByRole('heading', { name: '사용자' })).toHaveFocus())
})

test('결과 창은 바깥을 눌러서는 닫히지 않고 Esc로 바로 닫아 임시 암호를 버리며 만들기 알림을 한 번 띄운다', async () => {
  const issued: TemporaryPassword = {
    userId: memberId,
    temporaryPassword: 'Q'.repeat(15) + '2',
    expiresAt: '2026-12-18T00:00:00Z',
    version: 1,
  }
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json(roster)),
    http.post(endpoint('/users'), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(adminId)
      expect(await request.json()).toEqual({ email: 'new-user@example.org' })
      return HttpResponse.json(issued, { status: 201 })
    }),
  )

  const input = showRoute('/admin/users')
  await input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
  const create = within(await screen.findByRole('dialog', { name: '사용자 만들기' }))
  await input.type(create.getByLabelText('이메일'), 'new-user@example.org')
  await input.click(create.getByRole('button', { name: '만들기' }))

  const element = await screen.findByRole('dialog', { name: '사용자를 만들었습니다' })
  const dialog = within(element)
  expect(dialog.getByText(issued.temporaryPassword)).toBeVisible()
  expect(element).toHaveAccessibleDescription(/한 번만/)
  const copy = dialog.getByRole('button', { name: '임시 암호 복사' })
  await waitFor(() => expect(copy).toHaveFocus())
  await input.click(document.querySelector<HTMLElement>('[data-slot="dialog-overlay"]')!)
  expect(element).toBeVisible()
  await input.click(copy)
  expect(await dialog.findByText('임시 암호를 복사했습니다.')).toBeVisible()

  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(document.body.innerHTML).not.toContain(issued.temporaryPassword)
  await waitFor(() => expect(screen.getByRole('button', { name: '사용자 만들기' })).toHaveFocus())
})

test('암호 재설정 결과를 닫으면 알림을 띄우지 않는다', async () => {
  const issued: TemporaryPassword = {
    userId: memberId,
    temporaryPassword: 'Q'.repeat(15) + '2',
    expiresAt: '2026-12-18T00:00:00Z',
    version: 2,
  }
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () =>
      HttpResponse.json([
        ...roster,
        {
          userId: memberId,
          email: 'reset-target@example.org',
          role: 'user',
          status: 'active',
          mustChangePassword: false,
          expiresAt: null,
          version: 1,
        },
      ]),
    ),
    http.post(endpoint(`/users/${memberId}/temporary-password`), () => HttpResponse.json(issued)),
  )

  const input = showRoute('/admin/users')
  await chooseUserAction(input, 'reset-target@example.org', '암호 재설정')
  const dialog = within(await screen.findByRole('dialog', { name: '암호를 재설정할까요?' }))
  await input.click(dialog.getByRole('button', { name: '암호 재설정' }))
  const result = within(await screen.findByRole('dialog', { name: '암호를 재설정했습니다' }))
  await input.click(result.getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

test('마지막 복사 결과만 남고 닫은 창의 늦은 복사는 다음 창에 보이지 않는다', async () => {
  const firstIssued: TemporaryPassword = {
    userId: memberId,
    temporaryPassword: 'Q'.repeat(15) + '2',
    expiresAt: '2026-12-18T00:00:00Z',
    version: 1,
  }
  const secondIssued: TemporaryPassword = {
    userId: memberId,
    temporaryPassword: 'R'.repeat(15) + '3',
    expiresAt: '2026-12-18T00:00:00Z',
    version: 2,
  }
  let rejectFirst!: (reason?: unknown) => void
  const first = new Promise<void>((_, reject) => {
    rejectFirst = reject
  })
  let resolveThird!: () => void
  const third = new Promise<void>((resolve) => {
    resolveThird = resolve
  })
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () =>
      HttpResponse.json([
        ...roster,
        {
          userId: memberId,
          email: 'reset-target@example.org',
          role: 'user',
          status: 'active',
          mustChangePassword: false,
          expiresAt: null,
          version: 1,
        },
      ]),
    ),
    http.post(endpoint('/users'), () => HttpResponse.json(firstIssued, { status: 201 })),
    http.post(endpoint(`/users/${memberId}/temporary-password`), () => HttpResponse.json(secondIssued)),
  )

  const input = showRoute('/admin/users')
  const writeText = vi.spyOn(navigator.clipboard, 'writeText')
  await input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
  const create = within(await screen.findByRole('dialog', { name: '사용자 만들기' }))
  await input.type(create.getByLabelText('이메일'), 'new-user@example.org')
  await input.click(create.getByRole('button', { name: '만들기' }))
  const firstDialog = within(await screen.findByRole('dialog', { name: '사용자를 만들었습니다' }))
  writeText.mockImplementationOnce(() => first)
  await input.click(firstDialog.getByRole('button', { name: '임시 암호 복사' }))
  await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1))
  writeText.mockImplementationOnce(() => Promise.resolve())
  await input.click(firstDialog.getByRole('button', { name: '임시 암호 복사' }))
  expect(await firstDialog.findByText('임시 암호를 복사했습니다.')).toBeVisible()
  await act(async () => {
    rejectFirst(new Error('copy failed'))
    await Promise.resolve()
  })
  expect(firstDialog.getByText('임시 암호를 복사했습니다.')).toBeVisible()
  expect(firstDialog.queryByText('임시 암호를 선택해 직접 복사하세요.')).toBeNull()

  writeText.mockImplementationOnce(() => third)
  await input.click(firstDialog.getByRole('button', { name: '임시 암호 복사' }))
  await waitFor(() => expect(writeText).toHaveBeenCalledTimes(3))
  await input.click(firstDialog.getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

  await chooseUserAction(input, 'reset-target@example.org', '암호 재설정')
  const confirm = within(await screen.findByRole('dialog', { name: '암호를 재설정할까요?' }))
  await input.click(confirm.getByRole('button', { name: '암호 재설정' }))
  const secondDialog = within(await screen.findByRole('dialog', { name: '암호를 재설정했습니다' }))
  expect(secondDialog.getByText(secondIssued.temporaryPassword)).toBeVisible()
  expect(secondDialog.queryByText('임시 암호를 복사했습니다.')).toBeNull()
  await act(async () => {
    resolveThird()
    await Promise.resolve()
  })
  expect(secondDialog.queryByText('임시 암호를 복사했습니다.')).toBeNull()
  expect(secondDialog.queryByText('임시 암호를 선택해 직접 복사하세요.')).toBeNull()
  writeText.mockRestore()
})

test('비활성 행의 재활성화는 요청 주소와 버전을 보내고 결과 창 뒤 바뀐 행 버튼으로 초점을 돌린다', async () => {
  const disabledId = '6f47fd18-4b27-4aa8-a4a4-93e2a8f9d111'
  const issued: TemporaryPassword = {
    userId: disabledId,
    temporaryPassword: 'R'.repeat(15) + '3',
    expiresAt: '2026-12-18T00:00:00Z',
    version: 2,
  }
  let listed: User[] = [
    ...roster,
    {
      userId: disabledId,
      email: 'disabled@example.org',
      role: 'user',
      status: 'disabled',
      mustChangePassword: false,
      expiresAt: null,
      version: 1,
    },
  ]
  const bodies: unknown[] = []
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json(listed)),
    http.post(endpoint(`/users/${disabledId}/reactivate`), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(adminId)
      bodies.push(await request.json())
      listed = listed.map((user) =>
        user.userId === disabledId ? { ...user, status: 'active', mustChangePassword: true, version: 2 } : user,
      )
      return HttpResponse.json(issued)
    }),
  )

  const input = showRoute('/admin/users')
  await chooseUserAction(input, 'disabled@example.org', '재활성화')
  const dialog = within(await screen.findByRole('dialog', { name: '사용자를 재활성화할까요?' }))
  expect(dialog.getByText('disabled@example.org').closest('p')).toHaveTextContent('disabled@example.org · 사용자')
  await input.click(dialog.getByRole('button', { name: '재활성화' }))
  const result = within(await screen.findByRole('dialog', { name: '사용자를 재활성화했습니다' }))
  expect(result.getByText(issued.temporaryPassword)).toBeVisible()
  await waitFor(() => {
    const updatedRow = screen.getByRole('rowheader', { name: 'disabled@example.org', hidden: true }).closest('tr')
    expect(updatedRow).not.toBeNull()
    expect(within(updatedRow!).getByText('암호 변경 필요')).toBeVisible()
  })
  expect(bodies).toEqual([{ expectedVersion: 1 }])

  await input.click(result.getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  const convertedRow = screen.getByRole('rowheader', { name: 'disabled@example.org' }).closest('tr')
  expect(convertedRow).not.toBeNull()
  const actions = within(convertedRow!).getByRole('button', { name: 'disabled@example.org 동작' })
  await waitFor(() => expect(actions).toHaveFocus())
  await input.keyboard('{ArrowDown}')
  expect(await screen.findByRole('menuitem', { name: '비활성화' })).toBeVisible()
})

test('재활성화 경합 뒤 대상이 이미 활성이면 창을 닫고 알린 뒤 같은 자리 버튼에 초점을 둔다', async () => {
  const disabledId = '6f47fd18-4b27-4aa8-a4a4-93e2a8f9d111'
  let listed: User[] = [
    ...roster,
    {
      userId: disabledId,
      email: 'disabled@example.org',
      role: 'user',
      status: 'disabled',
      mustChangePassword: false,
      expiresAt: null,
      version: 1,
    },
  ]
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json(listed)),
    http.post(endpoint(`/users/${disabledId}/reactivate`), () => {
      listed = listed.map((user) =>
        user.userId === disabledId ? { ...user, status: 'active', mustChangePassword: true, version: 2 } : user,
      )
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'stale', retryable: false },
        { status: 409 },
      )
    }),
  )

  const input = showRoute('/admin/users')
  await chooseUserAction(input, 'disabled@example.org', '재활성화')
  const dialog = within(await screen.findByRole('dialog', { name: '사용자를 재활성화할까요?' }))
  await input.click(dialog.getByRole('button', { name: '재활성화' }))

  expect(await screen.findByText('이미 활성화된 사용자입니다.')).toBeVisible()
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  const updatedRow = screen.getByRole('rowheader', { name: 'disabled@example.org' }).closest('tr')
  expect(updatedRow).not.toBeNull()
  expect(within(updatedRow!).getByText('암호 변경 필요')).toBeVisible()
  await waitFor(() =>
    expect(within(updatedRow!).getByRole('button', { name: 'disabled@example.org 동작' })).toHaveFocus(),
  )
})

const disableTarget: User = {
  userId: memberId,
  email: 'leaving@example.org',
  role: 'user',
  status: 'active',
  mustChangePassword: false,
  expiresAt: null,
  version: 4,
}

/** 비활성화 요청마다 `respond`가 정한 대로 목록을 바꾸고 답한다. */
async function openDisable(respond: (attempt: number) => { target: User; code?: string }) {
  let target = disableTarget
  const bodies: unknown[] = []
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json([...roster, target])),
    http.post(endpoint(`/users/${memberId}/disable`), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(adminId)
      bodies.push(await request.json())
      const answer = respond(bodies.length)
      target = answer.target
      return answer.code
        ? HttpResponse.json<ContractError>(
            { code: answer.code, reason: answer.code, retryable: false },
            { status: 409 },
          )
        : new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/admin/users')
  await chooseUserAction(input, 'leaving@example.org', '비활성화')
  const element = await screen.findByRole('alertdialog', { name: '사용자를 비활성화할까요?' })
  return { input, bodies, element, dialog: within(element) }
}

test('동작 메뉴를 연 뒤 연결이 끊기면 항목과 버튼 모두 확인 창을 열지 않고 연결 안내에 초점을 둔다', async () => {
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json([...roster, disableTarget])),
  )

  const input = showRoute('/admin/users')
  const trigger = await screen.findByRole('button', { name: 'leaving@example.org 동작' })
  await input.click(trigger)
  const item = await screen.findByRole('menuitem', { name: '비활성화' })
  const stream = streams.current()!
  await waitFor(() => expect(stream.opened).toBe(true))
  streams.autoOpen = false
  act(() => stream.fail())

  const notice = await screen.findByText(/서버 연결 끊김/)
  expect(item).toHaveAttribute('aria-disabled', 'true')
  expect(item).toHaveAccessibleDescription(/서버 연결 끊김/)
  await input.click(item)
  await waitFor(() => expect(notice).toHaveFocus())
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(screen.queryByRole('menu')).toBeNull()

  expect(trigger).toHaveAttribute('aria-disabled', 'true')
  expect(trigger).toHaveAccessibleDescription(/서버 연결 끊김/)
  trigger.focus()
  await input.keyboard('{Enter}')
  expect(notice).toHaveFocus()
  expect(screen.queryByRole('menu')).toBeNull()
})

const disabledTarget: User = { ...disableTarget, status: 'disabled', version: 5 }

test('열린 동작 메뉴에서 다른 행의 동작 버튼을 누르면 그 행의 메뉴와 키보드 초점이 이어진다', async () => {
  const other = { ...disabledTarget, userId: '6f47fd18-4b27-4aa8-a4a4-93e2a8f9d111', email: 'disabled@example.org' }
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json([...roster, disableTarget, other])),
  )

  const input = showRoute('/admin/users')
  const first = await screen.findByRole('button', { name: `${disableTarget.email} 동작` })
  const second = screen.getByRole('button', { name: `${other.email} 동작` })
  await input.click(first)
  expect(await screen.findByRole('menuitem', { name: '비활성화' })).toBeVisible()

  // Chromium에서는 새 메뉴가 열리면서 이전 메뉴가 문서의 pointerdown을 받기 전에 닫힌다.
  second.closest('body > div')!.addEventListener('pointerdown', (event) => event.stopPropagation(), { once: true })
  await input.click(second)
  const menu = await screen.findByRole('menu', { name: `${other.email} 동작` })
  await input.keyboard('{ArrowDown}')
  expect(within(menu).getByRole('menuitem', { name: '재활성화' })).toHaveFocus()
  await input.keyboard('{Escape}')
  await waitFor(() => expect(second).toHaveFocus())
})

test('목록을 다시 읽어 열린 메뉴의 사용자 상태가 바뀌면 메뉴를 닫고 같은 행 버튼으로 초점을 돌린다', async () => {
  let target = disableTarget
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json([...roster, target])),
  )

  const client = new QueryClient()
  const input = showRoute('/admin/users', client)
  const trigger = await screen.findByRole('button', { name: `${target.email} 동작` })
  trigger.focus()
  await input.keyboard('{ArrowDown}')
  const reset = await screen.findByRole('menuitem', { name: '암호 재설정' })
  await waitFor(() => expect(reset).toHaveFocus())

  target = disabledTarget
  await act(() => client.invalidateQueries({ queryKey: ['users'] }))
  await waitFor(() => expect(trigger).toHaveFocus())
  expect(screen.queryByRole('menu')).toBeNull()

  await input.keyboard('{ArrowDown}')
  expect(await screen.findByRole('menuitem', { name: '재활성화' })).toHaveFocus()
})

test('끊긴 메뉴의 항목을 눌렀다가 연결이 돌아오면 같은 행의 메뉴 버튼으로 초점을 돌린다', async () => {
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json([...roster, disableTarget])),
  )

  const input = showRoute('/admin/users')
  const trigger = await screen.findByRole('button', { name: `${disableTarget.email} 동작` })
  trigger.focus()
  await input.keyboard('{ArrowDown}')
  const reset = await screen.findByRole('menuitem', { name: '암호 재설정' })
  await waitFor(() => expect(reset).toHaveFocus())
  const stream = streams.current()!
  await waitFor(() => expect(stream.opened).toBe(true))
  streams.autoOpen = false
  act(() => stream.fail())

  const notice = await screen.findByText(/서버 연결 끊김/)
  await input.keyboard('{Enter}')
  expect(notice).toHaveFocus()
  await waitFor(() => expect(streams.current()).toBeDefined())
  act(() => streams.current()?.open())

  await waitFor(() => expect(trigger).toHaveFocus())
  expect(screen.queryByRole('menu')).toBeNull()
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('비활성화 확인 창은 취소에 초점을 두고, 성공하면 닫은 뒤 같은 행의 메뉴 버튼에 초점을 둔다', async () => {
  const { input, bodies, element, dialog } = await openDisable(() => ({ target: disabledTarget }))
  await waitFor(() => expect(dialog.getByRole('button', { name: '취소' })).toHaveFocus())
  expect(element).toHaveAccessibleDescription(/leaving@example\.org · 사용자.*로그아웃.*확정 전 회차/)
  await input.click(document.querySelector<HTMLElement>('[data-slot="dialog-overlay"]')!)
  expect(element).toBeVisible()

  await input.click(dialog.getByRole('button', { name: '비활성화' }))

  await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
  expect(bodies).toEqual([{ expectedVersion: 4 }])
  await waitFor(() => expect(screen.getByRole('button', { name: 'leaving@example.org 동작' })).toHaveFocus())
  await input.keyboard('{ArrowDown}')
  expect(await screen.findByRole('menuitem', { name: '재활성화' })).toBeVisible()
  expect(await screen.findByText('사용자를 비활성화했습니다.')).toBeVisible()
})

test('비활성화가 겹쳤는데 대상이 아직 활성이면 다시 누를 때만 새 버전으로 보낸다', async () => {
  const { input, bodies, dialog } = await openDisable((attempt) =>
    attempt === 1
      ? { target: { ...disableTarget, version: 5 }, code: 'STALE_REVISION' }
      : { target: { ...disabledTarget, version: 6 } },
  )
  await input.click(dialog.getByRole('button', { name: '비활성화' }))
  await waitFor(() => expect(document.activeElement).toHaveTextContent('그사이'))
  expect(bodies).toEqual([{ expectedVersion: 4 }])

  await input.click(dialog.getByRole('button', { name: '비활성화' }))
  await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
  expect(bodies).toEqual([{ expectedVersion: 4 }, { expectedVersion: 5 }])
})

test.each([
  {
    when: '담당을 맡을 사람이 없으면',
    code: 'ROUND_ASSIGNEE_REQUIRED',
    after: disableTarget,
    title: '비활성화하지 못했습니다',
  },
  {
    when: '대상이 이미 비활성이면',
    code: 'STALE_REVISION',
    after: disabledTarget,
    title: '이미 비활성화된 사용자입니다',
  },
])('비활성화를 $when 닫기만 남기고, 닫으면 누른 행의 같은 자리 버튼에 초점을 둔다', async (scenario) => {
  const { input, dialog } = await openDisable(() => ({ target: scenario.after, code: scenario.code }))
  await input.click(dialog.getByRole('button', { name: '비활성화' }))

  await waitFor(() => expect(dialog.getByRole('heading', { name: scenario.title })).toHaveFocus())
  expect(dialog.getAllByRole('button').map((button) => button.textContent)).toEqual(['닫기'])
  await input.click(dialog.getByRole('button', { name: '닫기' }))

  await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
  await waitFor(() => expect(screen.getByRole('button', { name: `${disableTarget.email} 동작` })).toHaveFocus())
})

test('요청 중에는 두 번 눌러도 한 번만 보내고 Esc로 창을 닫지 않는다', async () => {
  const held = holdResponse()
  const issued: TemporaryPassword = {
    userId: memberId,
    temporaryPassword: 'Q'.repeat(15) + '2',
    expiresAt: '2026-12-18T00:00:00Z',
    version: 1,
  }
  const bodies: unknown[] = []
  let posts = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json(roster)),
    http.post(endpoint('/users'), async ({ request }) => {
      posts += 1
      bodies.push(await request.json())
      await held.pending
      return HttpResponse.json(issued, { status: 201 })
    }),
  )

  const input = showRoute('/admin/users')
  await input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
  const dialog = within(await screen.findByRole('dialog', { name: '사용자 만들기' }))
  const email = dialog.getByLabelText('이메일')
  await input.type(email, 'new@example.org')
  const submit = dialog.getByRole('button', { name: '만들기' })
  submit.focus()
  clickTwiceBeforeRender(submit)
  await waitFor(() => expect(posts).toBe(1))
  expect(submit).toHaveFocus()
  expect(submit).toHaveAttribute('aria-disabled', 'true')
  expect(submit).not.toHaveAttribute('disabled')
  expect(email).toBeDisabled()

  const cancel = dialog.getByRole('button', { name: '취소' })
  expect(cancel).toHaveAttribute('aria-disabled', 'true')
  await input.click(cancel)
  await input.keyboard('{Escape}')
  expect(screen.getByRole('dialog', { name: '사용자 만들기' })).toBeVisible()
  expect(posts).toBe(1)

  held.release()
  expect(await screen.findByRole('dialog', { name: '사용자를 만들었습니다' })).toBeVisible()
  expect(posts).toBe(1)
  expect(bodies).toEqual([{ email: 'new@example.org' }])
})

test('일반 사용자가 작성 키를 발급·교체·폐기하고 닫은 결과의 원문은 남지 않는다', async () => {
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
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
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
  await input.click(await screen.findByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '계정 설정' }))

  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
  const issued = within(await screen.findByRole('dialog', { name: '작성 키를 발급했습니다' }))
  expect(issued.getByText(first.secret)).toBeVisible()
  expect(issued.getByText('한 번만 볼 수 있는 작성 키이므로 MCP 설정의 비밀값 칸에 등록하세요.')).toBeVisible()
  expect(issued.getByText('잃어버리면 작성 키를 교체하세요.')).toBeVisible()
  const close = issued.getByRole('button', { name: '닫기' })
  await input.click(issued.getByRole('button', { name: '작성 키 복사' }))
  expect(await navigator.clipboard.readText()).toBe(first.secret)
  expect(await issued.findByText('작성 키를 복사했습니다.')).toBeVisible()
  await input.click(close)
  expect(screen.queryByText(first.secret)).not.toBeInTheDocument()
  expect(document.body.innerHTML).not.toContain(first.secret)
  const keyLine = await within(panel).findByText(/키 ID/)
  expect(keyLine).toHaveTextContent(`키 ID ${first.keyId} · 발급 12. 15. 14:20`)
  expect(within(keyLine).getByText('12. 15. 14:20').tagName).toBe('TIME')
  expect(within(keyLine).getByText('12. 15. 14:20')).toHaveAttribute('dateTime', first.issuedAt)
  expect(client.getQueryData(['author-key-status', memberId])).toEqual({ keyId: first.keyId, issuedAt: first.issuedAt })
  await waitFor(() => expect(within(panel).getByRole('heading', { name: '작성 Agent 키' })).toHaveFocus())

  await input.click(within(panel).getByRole('button', { name: '교체' }))
  const rotate = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  expect(rotate.getByText(first.keyId)).toBeVisible()
  await input.click(rotate.getByRole('button', { name: '취소' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await waitFor(() => expect(within(panel).getByRole('button', { name: '교체' })).toHaveFocus())

  await input.click(within(panel).getByRole('button', { name: '교체' }))
  const rotateAgain = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  await input.click(rotateAgain.getByRole('button', { name: '교체' }))
  const rotated = within(await screen.findByRole('dialog', { name: '작성 키를 교체했습니다' }))
  expect(rotated.getByText(second.secret)).toBeVisible()
  expect(rotated.getByText('한 번만 볼 수 있는 작성 키이므로 MCP 설정의 비밀값 칸에 등록하세요.')).toBeVisible()
  expect(rotated.getByText('작성 Agent MCP를 다시 연결하세요.')).toBeVisible()
  expect(rotated.getByText('잃어버리면 작성 키를 교체하세요.')).toBeVisible()
  const closeRotated = rotated.getByRole('button', { name: '닫기' })
  await input.click(closeRotated)
  expect(screen.queryByText(second.secret)).not.toBeInTheDocument()
  expect(document.body.innerHTML).not.toContain(second.secret)
  await waitFor(() => expect(within(panel).getByRole('button', { name: '교체' })).toHaveFocus())

  await input.click(within(panel).getByRole('button', { name: '폐기' }))
  const revoke = within(await screen.findByRole('dialog', { name: '작성 키를 폐기할까요?' }))
  expect(revoke.getByText(second.keyId)).toBeVisible()
  await input.click(revoke.getByRole('button', { name: '폐기' }))
  expect(await within(panel).findByText('발급한 작성 키가 없습니다.')).toBeVisible()
  expect(within(panel).getByText('작성 Agent 키를 폐기했습니다.')).toHaveAttribute('role', 'status')
  await waitFor(() => expect(within(panel).getByRole('heading', { name: '작성 Agent 키' })).toHaveFocus())
})

test('작성 키를 다시 읽는 동안에도 버튼을 켜 두고, 그사이 바뀐 키는 거절을 알린 뒤 다시 읽는다', async () => {
  const member: CurrentUser = { ...fullAdmin, id: memberId, role: 'user', isAdmin: false, adminCounts: null }
  const other: KeyStatus = { keyId: '33333333-3333-4333-8333-333333333333', issuedAt: '2026-12-18T01:00:00Z' }
  const reread = holdResponse()
  const keyPath = endpoint('/me/author-key')
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(member)),
    http.get(keyPath, async () => {
      await reread.pending
      return HttpResponse.json<KeyStatus>(other)
    }),
    http.post(keyPath, () => {
      reread.release()
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'stale', retryable: false },
        { status: 409 },
      )
    }),
  )
  sessionStorage.setItem('qarness-web:tab-user', memberId)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['author-key-status', memberId], null)
  const input = showRoute('/', client)
  await input.click(await screen.findByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '계정 설정' }))

  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  const issue = within(panel).getByRole('button', { name: '작성 키 발급' })
  expect(client.isFetching({ queryKey: ['author-key-status', memberId] })).toBe(1)
  expect(issue).toHaveAttribute('aria-disabled', 'false')
  await input.click(issue)

  expect(await within(panel).findByRole('alert')).toHaveTextContent('작성 키 상태를 다시 확인하세요.')
  expect(await within(panel).findByText(other.keyId, { exact: false })).toBeVisible()
  await waitFor(() => expect(within(panel).getByRole('heading', { name: '작성 Agent 키' })).toHaveFocus())
})

const expiredSession = () =>
  HttpResponse.json<ContractError>({ code: 'SESSION_EXPIRED', reason: 'expired', retryable: false }, { status: 401 })

test('자격 오류와 연결 오류 뒤에도 이메일을 남기고 암호만 비워 다시 로그인하게 한다', async () => {
  const attempts: unknown[] = []
  let signedIn = false
  server.use(
    http.get(endpoint('/me'), () => (signedIn ? HttpResponse.json(fullAdmin) : expiredSession())),
    http.post(endpoint('/login'), async ({ request }) => {
      const body = await request.json()
      attempts.push(body)
      const password = (body as { password: string }).password
      if (password === 'wrong-pass')
        return HttpResponse.json<ContractError | LoginResult>(
          { code: 'INVALID_CREDENTIALS', reason: 'invalid', retryable: false },
          { status: 401 },
        )
      if (password === 'offline-pass')
        return HttpResponse.json<ContractError | LoginResult>(
          { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
          { status: 503 },
        )
      signedIn = true
      return HttpResponse.json<ContractError | LoginResult>({ userId: adminId, mustChangePassword: false })
    }),
  )
  const input = showRoute('/')
  const email = await screen.findByLabelText('이메일')
  const password = screen.getByLabelText('암호', { exact: true })
  await input.type(email, fullAdmin.email)
  await input.type(password, 'wrong-pass')
  await input.click(screen.getByRole('button', { name: '로그인' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('이메일 또는 암호가 올바르지 않습니다.')
  expect(email).toHaveValue(fullAdmin.email)
  expect(password).toHaveValue('')
  expect(password).toHaveFocus()
  expect(screen.getByRole('button', { name: '로그인' })).toBeEnabled()
  expect(screen.getByText('암호를 잊었으면 관리자에게 문의하세요.')).toBeVisible()

  await input.type(password, 'offline-pass')
  await input.click(screen.getByRole('button', { name: '로그인' }))
  expect(await screen.findByText('로그인하지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')).toBeVisible()
  expect(email).toHaveValue(fullAdmin.email)
  expect(password).toHaveValue('')
  expect(password).toHaveFocus()

  await input.type(password, 'right-pass')
  await input.click(screen.getByRole('button', { name: '로그인' }))
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  expect(attempts).toEqual([
    { email: fullAdmin.email, password: 'wrong-pass' },
    { email: fullAdmin.email, password: 'offline-pass' },
    { email: fullAdmin.email, password: 'right-pass' },
  ])
})

test('임시 암호 만료 안내에서 로그인으로를 누르면 이메일이 남은 폼으로 돌아간다', async () => {
  let logins = 0
  server.use(
    http.get(endpoint('/me'), () => expiredSession()),
    http.post(endpoint('/login'), () => {
      logins += 1
      return HttpResponse.json<ContractError>(
        { code: 'TEMPORARY_PASSWORD_EXPIRED', reason: 'expired', retryable: false },
        { status: 401 },
      )
    }),
  )
  const input = showRoute('/')
  await input.type(await screen.findByLabelText('이메일'), fullAdmin.email)
  await input.type(screen.getByLabelText('암호', { exact: true }), 'temporary-pass')
  await input.click(screen.getByRole('button', { name: '로그인' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('임시 암호가 만료되었습니다. 관리자에게 새 암호를 요청하세요.')
  expect(alert).toHaveFocus()
  expect(screen.queryByLabelText('이메일')).toBeNull()
  expect(screen.queryByLabelText('암호', { exact: true })).toBeNull()
  expect(screen.queryByText('암호를 잊었으면 관리자에게 문의하세요.')).toBeNull()
  expect(screen.queryByRole('button', { name: '로그인' })).toBeNull()
  const back = screen.getByRole('button', { name: '로그인으로' })
  expect(back).toBeEnabled()

  await input.click(back)
  const formEmail = await screen.findByLabelText('이메일')
  const formPassword = screen.getByLabelText('암호', { exact: true })
  expect(formEmail).toHaveValue(fullAdmin.email)
  expect(formPassword).toHaveValue('')
  expect(formPassword).toHaveFocus()
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.getByRole('button', { name: '로그인' })).toBeVisible()
  expect(logins).toBe(1)
})

test('시도 제한에서 남은 초는 지나기 전까지 다시 로그인을 막고 지나면 초 안내를 지운다', async () => {
  server.use(
    http.get(endpoint('/me'), () => expiredSession()),
    http.post(endpoint('/login'), () =>
      HttpResponse.json<ContractError>(
        { code: 'RATE_LIMITED', reason: 'limited', retryable: true },
        { status: 429, headers: { 'Retry-After': '3' } },
      ),
    ),
  )
  const input = showRoute('/')
  await input.type(await screen.findByLabelText('이메일'), fullAdmin.email)
  await input.type(screen.getByLabelText('암호', { exact: true }), 'password')
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
  fireEvent.click(screen.getByRole('button', { name: '로그인' }))
  await flushPromises()
  const alert = screen.getByRole('alert')
  expect(alert).toHaveTextContent('로그인 시도가 너무 많습니다.')
  expect(alert).not.toHaveTextContent('초 뒤에')
  expect(screen.getByText('3초 뒤에 다시 로그인하세요.')).toBeVisible()
  expect(alert).toHaveFocus()
  expect(screen.queryByLabelText('이메일')).toBeNull()
  expect(screen.queryByLabelText('암호', { exact: true })).toBeNull()
  expect(screen.queryByText('암호를 잊었으면 관리자에게 문의하세요.')).toBeNull()
  const retry = screen.getByRole('button', { name: '다시 로그인' })
  expect(retry).toBeDisabled()

  await act(async () => {
    vi.advanceTimersByTime(2999)
    await Promise.resolve()
  })
  expect(screen.getByText('1초 뒤에 다시 로그인하세요.')).toBeVisible()
  expect(retry).toBeDisabled()

  await act(async () => {
    vi.advanceTimersByTime(1)
    await Promise.resolve()
  })
  expect(retry).toBeEnabled()
  expect(screen.queryByText(/초 뒤에 다시 로그인하세요\./)).toBeNull()
  expect(screen.getByRole('alert')).toHaveTextContent('로그인 시도가 너무 많습니다.')
})

test('시도 제한 남은 시간은 타이머가 늦어도 시각으로 맞추고 헤더가 없으면 바로 활성화한다', async () => {
  let retryAfter: string | null = '3'
  server.use(
    http.get(endpoint('/me'), () => expiredSession()),
    http.post(endpoint('/login'), () =>
      HttpResponse.json<ContractError>(
        { code: 'RATE_LIMITED', reason: 'limited', retryable: true },
        { status: 429, headers: retryAfter ? { 'Retry-After': retryAfter } : undefined },
      ),
    ),
  )
  const input = showRoute('/')
  await input.type(await screen.findByLabelText('이메일'), fullAdmin.email)
  await input.type(screen.getByLabelText('암호', { exact: true }), 'password')
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
  fireEvent.click(screen.getByRole('button', { name: '로그인' }))
  await flushPromises()
  expect(screen.getByText('3초 뒤에 다시 로그인하세요.')).toBeVisible()
  const firstRetry = screen.getByRole('button', { name: '다시 로그인' })
  expect(firstRetry).toBeDisabled()

  vi.setSystemTime(Date.now() + 2500)
  await act(async () => {
    vi.advanceTimersByTime(1000)
    await Promise.resolve()
  })
  expect(firstRetry).toBeEnabled()
  expect(screen.queryByText(/초 뒤에 다시 로그인하세요\./)).toBeNull()

  fireEvent.click(firstRetry)
  const password = screen.getByLabelText('암호', { exact: true })
  fireEvent.change(password, { target: { value: 'password' } })
  retryAfter = null
  fireEvent.click(screen.getByRole('button', { name: '로그인' }))
  await flushPromises()
  const secondRetry = screen.getByRole('button', { name: '다시 로그인' })
  expect(secondRetry).toBeEnabled()
  expect(screen.queryByText(/초 뒤에 다시 로그인하세요\./)).toBeNull()
})

test('새 암호 조건을 어기면 요청하지 않고 새 암호 입력에 오류를 연결하며 통과한 값만 보낸다', async () => {
  let changes = 0
  let full = false
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () =>
      full
        ? HttpResponse.json(fullAdmin)
        : HttpResponse.json<ContractError>(
            { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
            { status: 403 },
          ),
    ),
    http.put(endpoint('/me/password'), async ({ request }) => {
      changes += 1
      expect(await request.json()).toEqual({ newPassword: 'abcd1234' })
      full = true
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/')
  await screen.findByRole('heading', { name: '암호 변경' })
  const newField = screen.getByLabelText('새 암호', { exact: true })
  const confirmField = screen.getByLabelText('새 암호 확인')
  const invalid = ['abc1234', 'a1' + 'b'.repeat(63), 'abcdefgh', '12345678']
  for (const value of invalid) {
    await input.clear(newField)
    await input.clear(confirmField)
    if (value.length > 64) {
      await input.click(newField)
      await input.paste(value)
      await input.click(confirmField)
      await input.paste(value)
    } else {
      await input.type(newField, value)
      await input.type(confirmField, value)
    }
    await input.click(screen.getByRole('button', { name: '저장' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('암호 조건을 모두 충족해 주세요.')
    expect(newField).toHaveAttribute('aria-invalid', 'true')
    expect(newField).toHaveAccessibleDescription(
      '8~64자, 영문자와 숫자를 각각 하나 이상 포함하세요. 암호 조건을 모두 충족해 주세요.',
    )
    expect(newField).toHaveFocus()
    expect(changes).toBe(0)
  }

  await input.clear(newField)
  expect(screen.queryByRole('alert')).toBeNull()
  await input.clear(confirmField)
  await input.type(newField, 'abcd1234')
  await input.type(confirmField, 'abcd1234')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  expect(changes).toBe(1)
})

test('로그인은 새 암호 규칙을 적용하지 않고 1,024자 암호를 그대로 보낸다', async () => {
  const longPassword = 'a1'.repeat(512)
  let sent: unknown
  let signedIn = false
  server.use(
    http.get(endpoint('/me'), () => (signedIn ? HttpResponse.json(fullAdmin) : expiredSession())),
    http.post(endpoint('/login'), async ({ request }) => {
      sent = await request.json()
      signedIn = true
      return HttpResponse.json<LoginResult>({ userId: adminId, mustChangePassword: false })
    }),
  )
  const input = showRoute('/')
  const email = await screen.findByLabelText('이메일')
  const password = screen.getByLabelText('암호', { exact: true })
  await input.type(email, fullAdmin.email)
  await input.click(password)
  await input.paste(longPassword)
  await input.click(screen.getByRole('button', { name: '로그인' }))
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  expect(sent).toEqual({ email: fullAdmin.email, password: longPassword })
})

test('새 암호 확인이 다르면 확인 입력에 오류를 연결하고 초점을 옮기며 고치면 지운다', async () => {
  let changes = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () =>
      HttpResponse.json<ContractError>(
        { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
        { status: 403 },
      ),
    ),
    http.put(endpoint('/me/password'), () => {
      changes += 1
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/')
  await screen.findByRole('heading', { name: '암호 변경' })
  const newField = screen.getByLabelText('새 암호', { exact: true })
  const confirmField = screen.getByLabelText('새 암호 확인')
  await input.type(newField, 'abcd1234')
  await input.type(confirmField, 'abcd1235')
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('새 암호와 암호 확인이 일치하지 않습니다.')
  expect(confirmField).toHaveAttribute('aria-invalid', 'true')
  expect(confirmField).toHaveAccessibleDescription('새 암호와 암호 확인이 일치하지 않습니다.')
  expect(newField).toHaveAccessibleDescription('8~64자, 영문자와 숫자를 각각 하나 이상 포함하세요.')
  expect(confirmField).toHaveFocus()
  expect(changes).toBe(0)
  await input.type(confirmField, 'x')
  expect(screen.queryByRole('alert')).toBeNull()
})

test('서버가 새 암호를 거절하면 새 암호 입력에 안내를 연결하고 입력을 유지한다', async () => {
  let changes = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () =>
      HttpResponse.json<ContractError>(
        { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
        { status: 403 },
      ),
    ),
    http.put(endpoint('/me/password'), () => {
      changes += 1
      return HttpResponse.json<ContractError>(
        { code: 'INVALID_PAYLOAD', reason: 'rule', retryable: false },
        { status: 422 },
      )
    }),
  )
  const input = showRoute('/')
  await screen.findByRole('heading', { name: '암호 변경' })
  const newField = screen.getByLabelText('새 암호', { exact: true })
  const confirmField = screen.getByLabelText('새 암호 확인')
  await input.type(newField, 'abcd1234')
  await input.type(confirmField, 'abcd1234')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('암호 규칙을 확인하고 이전 암호와 다른 값을 입력하세요.')
  expect(newField).toHaveValue('abcd1234')
  expect(confirmField).toHaveValue('abcd1234')
  expect(newField).toHaveAttribute('aria-invalid', 'true')
  expect(newField).toHaveAccessibleDescription(
    '8~64자, 영문자와 숫자를 각각 하나 이상 포함하세요. 암호 규칙을 확인하고 이전 암호와 다른 값을 입력하세요.',
  )
  expect(newField).toHaveFocus()
  await input.type(newField, 'x')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(changes).toBe(1)
})

for (const code of ['SESSION_EXPIRED', 'TEMPORARY_PASSWORD_EXPIRED'] as const) {
  test(`제한 세션 암호 변경이 ${code}로 실패하면 만료 안내와 캐시 정리, 안내 상자 초점을 보인다`, async () => {
    let alive = true
    let deletes = 0
    sessionStorage.setItem('qarness-web:tab-user', adminId)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(['private'], 'cache')
    client.getMutationCache().build(client, { mutationKey: ['private-mutation'] })
    server.use(
      http.get(endpoint('/me'), () =>
        alive
          ? HttpResponse.json<ContractError>(
              { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
              { status: 403 },
            )
          : expiredSession(),
      ),
      http.put(endpoint('/me/password'), () => {
        alive = false
        return HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status: 401 })
      }),
      http.delete(endpoint('/session'), () => {
        deletes += 1
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const input = showRoute('/', client)
    await screen.findByRole('heading', { name: '암호 변경' })
    await input.type(screen.getByLabelText('새 암호', { exact: true }), 'abcd1234')
    await input.type(screen.getByLabelText('새 암호 확인'), 'abcd1234')
    await input.click(screen.getByRole('button', { name: '저장' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.')
    expect(alert).toHaveFocus()
    expect(screen.getByRole('heading', { name: '암호 변경' })).toBeVisible()
    expect(document.title).toBe('암호 변경 | qarness')
    expect(screen.queryByLabelText('새 암호', { exact: true })).toBeNull()
    expect(screen.queryByLabelText('새 암호 확인')).toBeNull()
    expect(screen.queryByRole('button', { name: '저장' })).toBeNull()
    expect(screen.queryByRole('button', { name: '로그아웃' })).toBeNull()
    expect(client.getQueryData(['private'])).toBeUndefined()
    expect(client.getMutationCache().getAll()).toEqual([])
    await input.click(screen.getByRole('button', { name: '로그인으로' }))
    expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
    expect(deletes).toBe(1)
  })
}

test('창으로 돌아왔을 때 제한 세션이 만료되면 변경 대신 만료 안내를 보이고 캐시를 지운다', async () => {
  let alive = true
  let deletes = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['private'], 'cache')
  server.use(
    http.get(endpoint('/me'), () =>
      alive
        ? HttpResponse.json<ContractError>(
            { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
            { status: 403 },
          )
        : expiredSession(),
    ),
    http.delete(endpoint('/session'), () => {
      deletes += 1
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/', client)
  await screen.findByRole('heading', { name: '암호 변경' })
  expect(screen.getByLabelText('새 암호', { exact: true })).toBeVisible()
  alive = false
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    await Promise.resolve()
  })
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.')
  expect(alert).toHaveFocus()
  expect(screen.queryByLabelText('새 암호', { exact: true })).toBeNull()
  expect(screen.queryByRole('button', { name: '로그아웃' })).toBeNull()
  expect(client.getQueryData(['private'])).toBeUndefined()
  expect(tabUser()).toBeNull()
  await input.click(screen.getByRole('button', { name: '로그인으로' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(deletes).toBe(1)
})

test('만료 화면의 로그인으로가 실패하면 안내 상자 아래에 로그아웃 실패 문구를 보인다', async () => {
  let failLogout = true
  let alive = true
  let meCalls = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      return alive
        ? HttpResponse.json<ContractError>(
            { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
            { status: 403 },
          )
        : expiredSession()
    }),
    http.put(endpoint('/me/password'), () => {
      alive = false
      return expiredSession()
    }),
    http.delete(endpoint('/session'), () =>
      failLogout
        ? HttpResponse.json<ContractError>({ code: 'UNAVAILABLE', reason: 'offline', retryable: true }, { status: 503 })
        : new HttpResponse(null, { status: 204 }),
    ),
  )
  const input = showRoute('/')
  await screen.findByRole('heading', { name: '암호 변경' })
  await input.type(screen.getByLabelText('새 암호', { exact: true }), 'abcd1234')
  await input.type(screen.getByLabelText('새 암호 확인'), 'abcd1234')
  await input.click(screen.getByRole('button', { name: '저장' }))
  const warning = await screen.findByRole('alert')
  expect(warning).toHaveTextContent('암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.')
  const back = screen.getByRole('button', { name: '로그인으로' })
  await input.click(back)
  expect(await screen.findByText('로그아웃하지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')).toBeVisible()
  expect(screen.getByRole('heading', { name: '암호 변경' })).toBeVisible()
  expect(document.title).toBe('암호 변경 | qarness')
  const callsBefore = meCalls
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    await Promise.resolve()
  })
  await waitFor(() => expect(meCalls).toBe(callsBefore + 1))
  expect(screen.getByText('로그아웃하지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')).toBeVisible()
  failLogout = false
  await input.click(screen.getByRole('button', { name: '로그인으로' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
})

test('일반 세션이 만료되면 만료 안내 없이 로그인 화면으로 돌아간다', async () => {
  let alive = true
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['private'], 'cache')
  server.use(http.get(endpoint('/me'), () => (alive ? HttpResponse.json(fullAdmin) : expiredSession())))
  showRoute('/', client)
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  alive = false
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    await Promise.resolve()
  })
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(screen.queryByText('암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.')).toBeNull()
  expect(client.getQueryData(['private'])).toBeUndefined()
  expect(tabUser()).toBeNull()
})

test('제한 세션 만료 안내는 창으로 두 번 돌아와도 남는다', async () => {
  let alive = true
  let meCalls = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      return alive
        ? HttpResponse.json<ContractError>(
            { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
            { status: 403 },
          )
        : expiredSession()
    }),
    http.put(endpoint('/me/password'), () => {
      alive = false
      return expiredSession()
    }),
  )
  const input = showRoute('/')
  await screen.findByRole('heading', { name: '암호 변경' })
  await input.type(screen.getByLabelText('새 암호', { exact: true }), 'abcd1234')
  await input.type(screen.getByLabelText('새 암호 확인'), 'abcd1234')
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.')
  expect(alert).toHaveFocus()
  for (let index = 0; index < 2; index += 1) {
    const callsBefore = meCalls
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
      await Promise.resolve()
    })
    await waitFor(() => expect(meCalls).toBe(callsBefore + 1))
    expect(screen.getByRole('alert')).toHaveTextContent(
      '암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.',
    )
    expect(screen.queryByLabelText('새 암호', { exact: true })).toBeNull()
    expect(screen.getByRole('button', { name: '로그인으로' })).toBeVisible()
  }
})

test('임시 암호 만료 뒤 세션을 다시 조회해도 만료 안내를 유지한다', async () => {
  let meCalls = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      return HttpResponse.json<ContractError>(
        { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
        { status: 403 },
      )
    }),
    http.put(endpoint('/me/password'), () =>
      HttpResponse.json<ContractError>(
        { code: 'TEMPORARY_PASSWORD_EXPIRED', reason: 'expired', retryable: false },
        { status: 401 },
      ),
    ),
  )
  const input = showRoute('/')
  await screen.findByRole('heading', { name: '암호 변경' })
  await input.type(screen.getByLabelText('새 암호', { exact: true }), 'abcd1234')
  await input.type(screen.getByLabelText('새 암호 확인'), 'abcd1234')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    '암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.',
  )
  const callsBefore = meCalls
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    await Promise.resolve()
  })
  await waitFor(() => expect(meCalls).toBe(callsBefore + 1))
  expect(screen.getByRole('alert')).toHaveTextContent(
    '암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.',
  )
  expect(screen.queryByLabelText('새 암호', { exact: true })).toBeNull()
  expect(screen.queryByRole('button', { name: '저장' })).toBeNull()
})

test('만료 화면에서 로그아웃 응답을 기다리는 동안 창으로 돌아와도 버튼이 비활성이고 요청은 한 번만 나간다', async () => {
  const held = holdResponse()
  let alive = true
  let deletes = 0
  let meCalls = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      return alive
        ? HttpResponse.json<ContractError>(
            { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
            { status: 403 },
          )
        : expiredSession()
    }),
    http.put(endpoint('/me/password'), () => {
      alive = false
      return expiredSession()
    }),
    http.delete(endpoint('/session'), async () => {
      deletes += 1
      await held.pending
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/')
  await screen.findByRole('heading', { name: '암호 변경' })
  await input.type(screen.getByLabelText('새 암호', { exact: true }), 'abcd1234')
  await input.type(screen.getByLabelText('새 암호 확인'), 'abcd1234')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    '암호 변경 시간이 끝났습니다. 관리자에게 새 임시 암호를 요청하세요.',
  )
  await input.click(screen.getByRole('button', { name: '로그인으로' }))
  await waitFor(() => expect(deletes).toBe(1))
  expect(screen.getByRole('button', { name: '로그인으로' })).toBeDisabled()
  const callsBefore = meCalls
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    await Promise.resolve()
  })
  await waitFor(() => expect(meCalls).toBe(callsBefore + 1))
  expect(screen.getByRole('button', { name: '로그인으로' })).toBeDisabled()
  expect(deletes).toBe(1)
  held.release()
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(deletes).toBe(1)
})

test('창으로 돌아오면 다음 정수 초 경계에 맞춰 남은 초를 바로 표시한다', async () => {
  server.use(
    http.get(endpoint('/me'), () => expiredSession()),
    http.post(endpoint('/login'), () =>
      HttpResponse.json<ContractError>(
        { code: 'RATE_LIMITED', reason: 'limited', retryable: true },
        { status: 429, headers: { 'Retry-After': '3' } },
      ),
    ),
  )
  const input = showRoute('/')
  await input.type(await screen.findByLabelText('이메일'), fullAdmin.email)
  await input.type(screen.getByLabelText('암호', { exact: true }), 'password')
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
  fireEvent.click(screen.getByRole('button', { name: '로그인' }))
  await flushPromises()
  expect(screen.getByText('3초 뒤에 다시 로그인하세요.')).toBeVisible()
  vi.setSystemTime(Date.now() + 900)
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    await Promise.resolve()
  })
  expect(screen.getByText('3초 뒤에 다시 로그인하세요.')).toBeVisible()
  await act(async () => {
    vi.advanceTimersByTime(200)
    await Promise.resolve()
  })
  expect(screen.getByText('2초 뒤에 다시 로그인하세요.')).toBeVisible()
  await act(async () => {
    vi.advanceTimersByTime(1000)
    await Promise.resolve()
  })
  expect(screen.getByText('1초 뒤에 다시 로그인하세요.')).toBeVisible()
})

test('입력 이벤트 없이 DOM에 넣은 이메일과 암호로 로그인한다', async () => {
  let sent: unknown
  let signedIn = false
  server.use(
    http.get(endpoint('/me'), () => (signedIn ? HttpResponse.json(fullAdmin) : expiredSession())),
    http.post(endpoint('/login'), async ({ request }) => {
      sent = await request.json()
      signedIn = true
      return HttpResponse.json<LoginResult>({ userId: adminId, mustChangePassword: false })
    }),
  )
  showRoute('/')
  const email = await screen.findByLabelText<HTMLInputElement>('이메일')
  const password = screen.getByLabelText<HTMLInputElement>('암호', { exact: true })
  email.value = fullAdmin.email
  password.value = 'dom-secret-1'
  const form = email.closest('form')
  expect(form).not.toBeNull()
  fireEvent.submit(form!)
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  expect(sent).toEqual({ email: fullAdmin.email, password: 'dom-secret-1' })
})

test('입력 이벤트 없이 DOM에 넣은 새 암호로 첫 로그인 암호를 바꾼다', async () => {
  let full = false
  let changes = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () =>
      full
        ? HttpResponse.json(fullAdmin)
        : HttpResponse.json<ContractError>(
            { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
            { status: 403 },
          ),
    ),
    http.put(endpoint('/me/password'), async ({ request }) => {
      changes += 1
      expect(await request.json()).toEqual({ newPassword: 'abcd1234' })
      full = true
      return new HttpResponse(null, { status: 204 })
    }),
  )
  showRoute('/')
  await screen.findByRole('heading', { name: '암호 변경' })
  const newField = screen.getByLabelText<HTMLInputElement>('새 암호', { exact: true })
  const confirmField = screen.getByLabelText<HTMLInputElement>('새 암호 확인')
  newField.value = 'abcd1234'
  confirmField.value = 'abcd1234'
  const form = newField.closest('form')
  expect(form).not.toBeNull()
  fireEvent.submit(form!)
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  expect(changes).toBe(1)
})

test('새 암호를 고쳐 확인 값과 같아지면 확인 불일치 오류를 지운다', async () => {
  let changes = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () =>
      HttpResponse.json<ContractError>(
        { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
        { status: 403 },
      ),
    ),
    http.put(endpoint('/me/password'), () => {
      changes += 1
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/')
  await screen.findByRole('heading', { name: '암호 변경' })
  const newField = screen.getByLabelText('새 암호', { exact: true })
  const confirmField = screen.getByLabelText('새 암호 확인')
  await input.type(newField, 'abcd1234')
  await input.type(confirmField, 'abcd1235')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('새 암호와 암호 확인이 일치하지 않습니다.')
  await input.clear(newField)
  await input.type(newField, 'abcd1235')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(confirmField).not.toHaveAttribute('aria-invalid', 'true')
  expect(changes).toBe(0)
})

test('/account에서 일반 세션이 만료되면 로그인 화면이 나오고 입력과 캐시를 남기지 않는다', async () => {
  let alive = true
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['private'], 'cache')
  server.use(
    http.get(endpoint('/me'), () => (alive ? HttpResponse.json(fullAdmin) : expiredSession())),
    http.get(endpoint('/me/author-key'), () => HttpResponse.json(null)),
    http.put(endpoint('/me/password'), async ({ request }) => {
      expect(await request.json()).toEqual({ newPassword: 'abcd1234', currentPassword: 'old-password' })
      alive = false
      return expiredSession()
    }),
  )
  showRoute('/account', client)
  await screen.findByRole('heading', { name: '계정 설정' })
  await screen.findByRole('heading', { name: '암호 변경' })
  const current = screen.getByLabelText<HTMLInputElement>('현재 암호')
  const newField = screen.getByLabelText<HTMLInputElement>('새 암호', { exact: true })
  const confirmField = screen.getByLabelText<HTMLInputElement>('새 암호 확인')
  current.value = 'old-password'
  newField.value = 'abcd1234'
  confirmField.value = 'abcd1234'
  const form = newField.closest('form')
  expect(form).not.toBeNull()
  fireEvent.submit(form!)
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(screen.queryByLabelText('새 암호', { exact: true })).toBeNull()
  expect(screen.queryByLabelText('현재 암호')).toBeNull()
  expect(client.getQueryData(['private'])).toBeUndefined()
  expect(tabUser()).toBeNull()
})

test('로그인 요청 중에는 버튼에 초점을 남기고 다시 보내지 않는다', async () => {
  const held = holdResponse()
  let logins = 0
  server.use(
    http.get(endpoint('/me'), () => expiredSession()),
    http.post(endpoint('/login'), async () => {
      logins += 1
      await held.pending
      return HttpResponse.json<ContractError>(
        { code: 'INVALID_CREDENTIALS', reason: 'invalid', retryable: false },
        { status: 401 },
      )
    }),
  )
  const input = showRoute('/')
  await input.type(await screen.findByLabelText('이메일'), fullAdmin.email)
  await input.type(screen.getByLabelText('암호', { exact: true }), 'wrong-pass')
  const submit = screen.getByRole('button', { name: '로그인' })
  submit.focus()
  await input.keyboard('{Enter}')
  await waitFor(() => expect(logins).toBe(1))
  try {
    expect(submit).toHaveFocus()
    expect(submit).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByLabelText('암호', { exact: true })).toHaveAttribute('readonly')
    expect(screen.getByRole('button', { name: '암호 보기' })).toHaveAttribute('aria-disabled', 'true')
    await input.keyboard('{Enter}')
  } finally {
    held.release()
  }
  expect(await screen.findByRole('alert')).toHaveTextContent('이메일 또는 암호가 올바르지 않습니다.')
  expect(submit).not.toHaveAttribute('aria-disabled')
  expect(logins).toBe(1)
})

test('암호 저장 요청 중에는 버튼에 초점을 남기고 저장과 로그아웃을 막는다', async () => {
  const held = holdResponse()
  let full = false
  let changes = 0
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () =>
      full
        ? HttpResponse.json(fullAdmin)
        : HttpResponse.json<ContractError>(
            { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'change', retryable: false },
            { status: 403 },
          ),
    ),
    http.put(endpoint('/me/password'), async ({ request }) => {
      changes += 1
      expect(await request.json()).toEqual({ newPassword: 'abcd1234' })
      await held.pending
      full = true
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/')
  await screen.findByRole('heading', { name: '암호 변경' })
  await input.type(screen.getByLabelText('새 암호', { exact: true }), 'abcd1234')
  await input.type(screen.getByLabelText('새 암호 확인'), 'abcd1234')
  const save = screen.getByRole('button', { name: '저장' })
  save.focus()
  await input.keyboard('{Enter}')
  await waitFor(() => expect(changes).toBe(1))
  try {
    expect(save).toHaveFocus()
    expect(save).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByRole('button', { name: '로그아웃' })).toHaveAttribute('aria-disabled', 'true')
    await input.keyboard('{Enter}')
  } finally {
    held.release()
  }
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  expect(changes).toBe(1)
})

function accountFixtures() {
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/me/author-key'), () => HttpResponse.json(null)),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
  )
}

test('계정 설정은 내 계정 카드에 세션 사용자의 역할과 프로젝트를 보여 준다', async () => {
  accountFixtures()
  showRoute('/account')
  const myAccount = await screen.findByRole('heading', { name: '내 계정' })
  expect(screen.getAllByRole('heading').map((heading) => heading.textContent)).toEqual([
    '계정 설정',
    '내 계정',
    '암호 변경',
    '작성 Agent 키',
  ])
  const card = within(myAccount.closest('section')!)
  expect(card.getByText(fullAdmin.email)).toBeVisible()
  expect(card.getByText('관리자')).toBeVisible()
  expect(card.getByText('모든 프로젝트')).toBeVisible()
})

test('내 계정 카드는 접근 가능한 프로젝트 이름을 쉼표로 잇고 없으면 안내를 보인다', async () => {
  const member: CurrentUser = {
    ...fullAdmin,
    id: memberId,
    email: 'writer@example.org',
    role: 'user',
    isAdmin: false,
    allProjectsAccess: false,
    accessibleProjects: [
      { id: 'project-a', key: 'A', name: '프로젝트 A' },
      { id: 'project-b', key: 'B', name: '프로젝트 B' },
    ],
    adminCounts: null,
  }
  sessionStorage.setItem('qarness-web:tab-user', memberId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(member)),
    http.get(endpoint('/me/author-key'), () => HttpResponse.json(null)),
  )
  showRoute('/account')
  const heading = await screen.findByRole('heading', { name: '내 계정' })
  let card = within(heading.closest('section')!)
  expect(card.getByText('writer@example.org')).toBeVisible()
  expect(card.getByText('사용자')).toBeVisible()
  expect(card.getByText('프로젝트 A, 프로젝트 B')).toBeVisible()

  cleanup()
  server.resetHandlers()
  sessionStorage.setItem('qarness-web:tab-user', memberId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json({ ...member, accessibleProjects: [] })),
    http.get(endpoint('/me/author-key'), () => HttpResponse.json(null)),
  )
  showRoute('/account')
  card = within((await screen.findByRole('heading', { name: '내 계정' })).closest('section')!)
  expect(card.getByText('접근 가능한 프로젝트가 없습니다.')).toBeVisible()
})

test('일반 암호 변경은 현재·새·확인 순서와 안내를 보이고 규칙 오류와 불일치에 초점을 옮긴다', async () => {
  let changes = 0
  accountFixtures()
  server.use(
    http.put(endpoint('/me/password'), () => {
      changes += 1
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/account')
  const heading = await screen.findByRole('heading', { name: '암호 변경' })
  const form = within(heading.closest('form')!)
  const current = form.getByLabelText('현재 암호')
  const newField = form.getByLabelText('새 암호', { exact: true })
  const confirmField = form.getByLabelText('새 암호 확인')
  expect(current.compareDocumentPosition(newField) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(newField.compareDocumentPosition(confirmField) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(form.getByRole('button', { name: '암호 변경' })).toBeVisible()
  expect(form.getByText('8~64자, 영문자와 숫자를 각각 하나 이상 포함하세요.')).toBeVisible()
  expect(newField).toHaveAccessibleDescription('8~64자, 영문자와 숫자를 각각 하나 이상 포함하세요.')

  await input.type(current, 'old-pass1')
  await input.type(newField, 'bad')
  await input.type(confirmField, 'different')
  await input.click(form.getByRole('button', { name: '암호 변경' }))
  expect(await form.findByText('암호 조건을 모두 충족해 주세요.')).toBeVisible()
  expect(form.getByText('새 암호와 암호 확인이 일치하지 않습니다.')).toBeVisible()
  expect(newField).toHaveFocus()
  expect(newField).toHaveAttribute('aria-invalid', 'true')

  await input.clear(newField)
  await input.type(newField, 'abcd1234')
  await input.clear(confirmField)
  await input.type(confirmField, 'abcd1235{Enter}')
  expect(await form.findByText('새 암호와 암호 확인이 일치하지 않습니다.')).toBeVisible()
  expect(confirmField).toHaveFocus()

  await input.type(confirmField, 'x')
  await input.click(form.getByRole('button', { name: '암호 변경' }))
  expect(await form.findByText('새 암호와 암호 확인이 일치하지 않습니다.')).toBeVisible()
  expect(confirmField).toHaveFocus()
  expect(changes).toBe(0)
})

test('현재 암호 오류는 현재 암호 입력에 연결하고 고치면 지운다', async () => {
  const bodies: unknown[] = []
  accountFixtures()
  server.use(
    http.put(endpoint('/me/password'), async ({ request }) => {
      bodies.push(await request.json())
      return HttpResponse.json<ContractError>(
        { code: 'INVALID_CREDENTIALS', reason: 'invalid', retryable: false },
        { status: 401 },
      )
    }),
  )
  const input = showRoute('/account')
  const heading = await screen.findByRole('heading', { name: '암호 변경' })
  const form = within(heading.closest('form')!)
  const current = form.getByLabelText('현재 암호')
  await input.type(current, 'wrong-old')
  await input.type(form.getByLabelText('새 암호', { exact: true }), 'abcd1234')
  await input.type(form.getByLabelText('새 암호 확인'), 'abcd1234')
  await input.click(form.getByRole('button', { name: '암호 변경' }))
  const error = await form.findByText('현재 암호가 올바르지 않습니다.')
  expect(error).toHaveAttribute('role', 'alert')
  expect(current).toHaveAttribute('aria-invalid', 'true')
  expect(current).toHaveAttribute('aria-describedby', error.id)
  expect(current).toHaveAccessibleDescription('현재 암호가 올바르지 않습니다.')
  expect(current).toHaveFocus()
  expect(current).toHaveValue('wrong-old')
  expect(bodies).toEqual([{ newPassword: 'abcd1234', currentPassword: 'wrong-old' }])

  await input.type(current, 'x')
  expect(form.queryByText('현재 암호가 올바르지 않습니다.')).toBeNull()
  expect(current).not.toHaveAttribute('aria-invalid')
})

test('INVALID_PAYLOAD는 현재 암호가 1,024자를 넘을 때만 현재 암호에 안내하고 요청을 막지 않는다', async () => {
  const bodies: unknown[] = []
  accountFixtures()
  server.use(
    http.put(endpoint('/me/password'), async ({ request }) => {
      bodies.push(await request.json())
      return HttpResponse.json<ContractError>(
        { code: 'INVALID_PAYLOAD', reason: 'rule', retryable: false },
        { status: 422 },
      )
    }),
  )
  const input = showRoute('/account')
  const heading = await screen.findByRole('heading', { name: '암호 변경' })
  const form = within(heading.closest('form')!)
  const current = form.getByLabelText<HTMLInputElement>('현재 암호')
  const newField = form.getByLabelText('새 암호', { exact: true })
  const confirmField = form.getByLabelText('새 암호 확인')
  await input.type(newField, 'abcd1234')
  await input.type(confirmField, 'abcd1234')
  const button = form.getByRole('button', { name: '암호 변경' })

  const atLimit = '\u{1F600}'.repeat(1024)
  fireEvent.change(current, { target: { value: atLimit } })
  await input.click(button)
  expect(await form.findByText('암호 규칙을 확인하고 이전 암호와 다른 값을 입력하세요.')).toBeVisible()
  expect(newField).toHaveFocus()
  expect(current).not.toHaveAttribute('aria-invalid')
  expect(current).toHaveValue(atLimit)
  expect(bodies).toEqual([{ newPassword: 'abcd1234', currentPassword: atLimit }])

  const overLimit = '\u{1F600}'.repeat(1025)
  fireEvent.change(current, { target: { value: overLimit } })
  await input.click(button)
  const error = await form.findByText('암호는 1,024자까지 입력할 수 있습니다.')
  expect(error).toHaveAttribute('role', 'alert')
  expect(current).toHaveAttribute('aria-invalid', 'true')
  expect(current).toHaveAttribute('aria-describedby', error.id)
  expect(current).toHaveAccessibleDescription('암호는 1,024자까지 입력할 수 있습니다.')
  expect(current).toHaveFocus()
  expect(current).toHaveValue(overLimit)
  expect(current.hasAttribute('maxlength')).toBe(false)
  expect(bodies).toHaveLength(2)
  expect(bodies[1]).toEqual({ newPassword: 'abcd1234', currentPassword: overLimit })
})

test('암호 변경을 같은 순간 두 번 제출하면 한 번만 보내고 성공 뒤 /me를 다시 읽지 않는다', async () => {
  const held = holdResponse()
  const bodies: unknown[] = []
  let changes = 0
  let meCalls = 0
  let rejectReload = false
  accountFixtures()
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      return rejectReload
        ? HttpResponse.json<ContractError>({ code: 'UNAVAILABLE', reason: 'offline', retryable: true }, { status: 503 })
        : HttpResponse.json(fullAdmin)
    }),
    http.put(endpoint('/me/password'), async ({ request }) => {
      changes += 1
      bodies.push(await request.json())
      await held.pending
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const input = showRoute('/account')
  const heading = await screen.findByRole('heading', { name: '암호 변경' })
  const form = within(heading.closest('form')!)
  await input.type(form.getByLabelText('현재 암호'), 'old-pass1')
  await input.type(form.getByLabelText('새 암호', { exact: true }), 'abcd1234')
  await input.type(form.getByLabelText('새 암호 확인'), 'abcd1234')
  const button = form.getByRole('button', { name: '암호 변경' })
  button.focus()
  await act(async () => {
    fireEvent.click(button)
    fireEvent.click(button)
    fireEvent.submit(form.getByLabelText('새 암호 확인').closest('form')!)
    await Promise.resolve()
  })
  await waitFor(() => expect(changes).toBe(1))
  expect(button).toHaveFocus()
  expect(button).toHaveAttribute('aria-disabled', 'true')
  expect(button).not.toHaveAttribute('disabled')

  const meCallsBefore = meCalls
  rejectReload = true
  held.release()
  await waitFor(() => expect(button).toHaveAttribute('aria-disabled', 'false'))
  expect(screen.getByText('암호를 바꿨습니다.')).toHaveAttribute('role', 'status')
  expect(button).toHaveFocus()
  expect(meCalls).toBe(meCallsBefore)
  await act(async () => {
    await Promise.resolve()
  })
  expect(meCalls).toBe(meCallsBefore)
  expect(screen.getByRole('heading', { name: '암호 변경' })).toBeVisible()
  expect(screen.getByLabelText('현재 암호')).toHaveValue('')
  expect(screen.getByLabelText('새 암호', { exact: true })).toHaveValue('')
  expect(screen.getByLabelText('새 암호 확인')).toHaveValue('')
  expect(changes).toBe(1)
  expect(bodies).toEqual([{ newPassword: 'abcd1234', currentPassword: 'old-pass1' }])
})

test('로그인 INVALID_PAYLOAD는 1,024자를 넘는 암호에만 길이 안내를 보이고 암호에 초점을 둔다', async () => {
  const bodies: unknown[] = []
  server.use(
    http.get(endpoint('/me'), () => expiredSession()),
    http.post(endpoint('/login'), async ({ request }) => {
      bodies.push(await request.json())
      return HttpResponse.json<ContractError>(
        { code: 'INVALID_PAYLOAD', reason: 'payload', retryable: false },
        { status: 422 },
      )
    }),
  )
  const input = showRoute('/')
  const email = await screen.findByLabelText('이메일')
  const password = screen.getByLabelText<HTMLInputElement>('암호', { exact: true })
  await input.type(email, fullAdmin.email)
  const atLimit = '\u{1F600}'.repeat(1024)
  fireEvent.change(password, { target: { value: atLimit } })
  await input.click(screen.getByRole('button', { name: '로그인' }))
  expect(await screen.findByText('로그인하지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')).toBeVisible()
  expect(screen.queryByText('암호는 1,024자까지 입력할 수 있습니다.')).toBeNull()
  expect(password).toHaveFocus()
  expect(password).toHaveValue('')
  expect(email).toHaveValue(fullAdmin.email)

  const overLimit = '\u{1F600}'.repeat(1025)
  fireEvent.change(password, { target: { value: overLimit } })
  await input.click(screen.getByRole('button', { name: '로그인' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('암호는 1,024자까지 입력할 수 있습니다.')
  expect(password).toHaveFocus()
  expect(password).toHaveValue('')
  expect(email).toHaveValue(fullAdmin.email)
  expect(bodies).toEqual([
    { email: fullAdmin.email, password: atLimit },
    { email: fullAdmin.email, password: overLimit },
  ])
})

test('작성 키 결과 창을 닫고 다시 들어와도 원문이 문서와 저장소와 캐시에 없다', async () => {
  const issued: Issued = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
    secret: 'qwa_' + 'Z'.repeat(44),
  }
  let current: KeyStatus | null = null
  const keyPath = endpoint('/me/author-key')
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(keyPath, () => HttpResponse.json(current)),
    http.post(keyPath, () => {
      current = { keyId: issued.keyId, issuedAt: issued.issuedAt }
      return HttpResponse.json(issued, { status: 201 })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
  const dialog = within(await screen.findByRole('dialog', { name: '작성 키를 발급했습니다' }))
  expect(dialog.getByText(issued.secret)).toBeVisible()
  await input.click(dialog.getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(document.body.innerHTML).not.toContain(issued.secret)
  expect(window.location.href).not.toContain(issued.secret)
  expect(JSON.stringify({ ...sessionStorage })).not.toContain(issued.secret)
  expect(JSON.stringify({ ...localStorage })).not.toContain(issued.secret)
  expect(
    JSON.stringify(
      client
        .getQueryCache()
        .getAll()
        .map((query) => query.state.data ?? null),
    ),
  ).not.toContain(issued.secret)

  await act(async () => {
    await client.invalidateQueries({ queryKey: ['author-key-status', adminId] })
  })
  expect(screen.queryByText(issued.secret)).toBeNull()
  expect(document.body.innerHTML).not.toContain(issued.secret)

  await input.click(screen.getByRole('link', { name: '홈' }))
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '계정 설정' }))
  expect(await screen.findByRole('region', { name: '작성 Agent 키' })).toBeVisible()
  expect(screen.queryByText(issued.secret)).toBeNull()
  expect(document.body.innerHTML).not.toContain(issued.secret)
})

test('작성 키 교체 요청 중에는 두 번 눌러도 한 번만 보내고 창을 닫지 않는다', async () => {
  const held = holdResponse()
  const existing: KeyStatus = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
  }
  const rotated: Issued = {
    keyId: '22222222-2222-4222-8222-222222222222',
    issuedAt: new Date(2026, 11, 15, 15, 5, 0).toISOString(),
    secret: 'qwa_' + 'B'.repeat(44),
  }
  const bodies: unknown[] = []
  let puts = 0
  const keyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(keyPath, () => HttpResponse.json(existing)),
    http.put(keyPath, async ({ request }) => {
      puts += 1
      bodies.push(await request.json())
      await held.pending
      return HttpResponse.json(rotated)
    }),
  )
  const input = showRoute('/account')
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '교체' }))
  const dialog = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  expect(dialog.getByText('이 키로 연결한 작성 Agent는 키를 교체하면 사용할 수 없습니다.')).toBeVisible()
  const submit = dialog.getByRole('button', { name: '교체' })
  submit.focus()
  clickTwiceBeforeRender(submit)
  await waitFor(() => expect(puts).toBe(1))
  expect(submit).toHaveFocus()
  expect(submit).toHaveAttribute('aria-disabled', 'true')
  expect(submit).not.toHaveAttribute('disabled')
  const cancel = dialog.getByRole('button', { name: '취소' })
  expect(cancel).toHaveAttribute('aria-disabled', 'true')
  await input.click(cancel)
  await input.keyboard('{Escape}')
  expect(screen.getByRole('dialog', { name: '작성 키를 교체할까요?' })).toBeVisible()
  expect(puts).toBe(1)
  held.release()
  expect(await screen.findByRole('dialog', { name: '작성 키를 교체했습니다' })).toBeVisible()
  expect(puts).toBe(1)
  expect(bodies).toEqual([{ keyId: existing.keyId }])
})

test('작성 키 교체 경합과 폐기 실패는 창을 닫고 지금 문구를 보인다', async () => {
  const existing: KeyStatus = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
  }
  const keyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(keyPath, () => HttpResponse.json(existing)),
    http.put(keyPath, () =>
      HttpResponse.json<ContractError>({ code: 'STALE_REVISION', reason: 'stale', retryable: false }, { status: 409 }),
    ),
    http.delete(keyPath, () =>
      HttpResponse.json<ContractError>({ code: 'FORBIDDEN', reason: 'forbidden', retryable: false }, { status: 403 }),
    ),
  )
  const input = showRoute('/account')
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  const rotateButton = await within(panel).findByRole('button', { name: '교체' })
  await input.click(rotateButton)
  const rotate = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  await input.click(rotate.getByRole('button', { name: '교체' }))
  expect(await within(panel).findByText('작성 키 상태를 다시 확인하세요.')).toHaveAttribute('role', 'alert')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await waitFor(() => expect(rotateButton).toHaveFocus())

  await input.click(within(panel).getByRole('button', { name: '폐기' }))
  const revoke = within(await screen.findByRole('dialog', { name: '작성 키를 폐기할까요?' }))
  await input.click(revoke.getByRole('button', { name: '폐기' }))
  expect(await within(panel).findByText('이 탭에서 다시 로그인한 뒤 시도하세요.')).toHaveAttribute('role', 'alert')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(within(panel).getByRole('button', { name: '폐기' })).toHaveFocus()
})

test('작성 키 교체 중 세션이 만료되면 로그인 화면으로 돌아간다', async () => {
  const existing: KeyStatus = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
  }
  let expired = false
  const keyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(endpoint('/me'), () => (expired ? expiredSession() : HttpResponse.json(fullAdmin))),
    http.get(keyPath, () => HttpResponse.json(existing)),
    http.put(keyPath, () => {
      expired = true
      return expiredSession()
    }),
  )
  const input = showRoute('/account')
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '교체' }))
  const rotate = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  await input.click(rotate.getByRole('button', { name: '교체' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('작성 키 결과의 복사 실패와 늦게 끝난 복사는 다음 창에 남지 않는다', async () => {
  const first: Issued = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
    secret: 'qwa_' + 'C'.repeat(44),
  }
  const second: Issued = {
    keyId: '22222222-2222-4222-8222-222222222222',
    issuedAt: new Date(2026, 11, 15, 15, 5, 0).toISOString(),
    secret: 'qwa_' + 'D'.repeat(44),
  }
  let current: KeyStatus | null = null
  let rejectLate!: (reason?: unknown) => void
  const late = new Promise<void>((_, reject) => {
    rejectLate = reject
  })
  const keyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(keyPath, () => HttpResponse.json(current)),
    http.post(keyPath, () => {
      current = { keyId: first.keyId, issuedAt: first.issuedAt }
      return HttpResponse.json(first, { status: 201 })
    }),
    http.put(keyPath, () => {
      current = { keyId: second.keyId, issuedAt: second.issuedAt }
      return HttpResponse.json(second)
    }),
  )
  const input = showRoute('/account')
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  const writeText = vi.spyOn(navigator.clipboard, 'writeText')
  await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
  const firstDialog = within(await screen.findByRole('dialog', { name: '작성 키를 발급했습니다' }))
  writeText.mockImplementationOnce(() => Promise.reject(new Error('copy failed')))
  await input.click(firstDialog.getByRole('button', { name: '작성 키 복사' }))
  expect(await firstDialog.findByText('작성 키를 선택해 직접 복사하세요.')).toBeVisible()
  writeText.mockImplementationOnce(() => late)
  await input.click(firstDialog.getByRole('button', { name: '작성 키 복사' }))
  await waitFor(() => expect(writeText).toHaveBeenCalledTimes(2))
  await input.click(firstDialog.getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

  await input.click(await within(panel).findByRole('button', { name: '교체' }))
  const confirm = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  await input.click(confirm.getByRole('button', { name: '교체' }))
  const secondDialog = within(await screen.findByRole('dialog', { name: '작성 키를 교체했습니다' }))
  expect(secondDialog.getByText(second.secret)).toBeVisible()
  expect(secondDialog.queryByText('작성 키를 선택해 직접 복사하세요.')).toBeNull()
  expect(secondDialog.queryByText('작성 키를 복사했습니다.')).toBeNull()
  await act(async () => {
    rejectLate(new Error('late copy failed'))
    await Promise.resolve()
  })
  expect(secondDialog.queryByText('작성 키를 선택해 직접 복사하세요.')).toBeNull()
  expect(secondDialog.queryByText('작성 키를 복사했습니다.')).toBeNull()
  writeText.mockRestore()
})

function delayedIssueSetup() {
  const issued: Issued = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
    secret: 'qwa_' + 'E'.repeat(44),
  }
  const keyPath = endpoint('/me/author-key')
  const refetch = holdResponse()
  let current: KeyStatus | null = null
  let gets = 0
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      gets += 1
      if (gets === 1) return HttpResponse.json<KeyStatus | null>(null)
      await refetch.pending
      return HttpResponse.json(current)
    }),
    http.post(keyPath, () => {
      current = { keyId: issued.keyId, issuedAt: issued.issuedAt }
      return HttpResponse.json(issued, { status: 201 })
    }),
  )
  return { issued, refetch, gets: () => gets }
}

async function openDelayedIssue() {
  const setup = delayedIssueSetup()
  const input = showRoute('/account')
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
  const dialogElement = await screen.findByRole('dialog', { name: '작성 키를 발급했습니다' })
  const dialog = within(dialogElement)
  await waitFor(() => expect(setup.gets()).toBe(2))
  await waitFor(() => expect(dialog.getByRole('button', { name: '작성 키 복사' })).toHaveFocus())
  return { ...setup, input, panel, dialog, dialogElement }
}

test('작성 키 발급 결과 창은 바깥을 눌러서는 닫히지 않고, 재조회가 끝나지 않아도 Esc로 닫아 원문을 버린다', async () => {
  const { issued, refetch, input, panel, dialogElement } = await openDelayedIssue()
  await input.click(document.querySelector<HTMLElement>('[data-slot="dialog-overlay"]')!)
  expect(dialogElement).toBeVisible()
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(document.body.innerHTML).not.toContain(issued.secret)
  expect(within(panel).getByRole('heading', { name: '작성 Agent 키' })).toHaveFocus()
  await act(async () => {
    refetch.release()
    await Promise.resolve()
  })
  expect(await within(panel).findByText(/키 ID/)).toBeVisible()
  expect(document.body.innerHTML).not.toContain(issued.secret)
})

test('작성 키 교체 결과 창은 재조회가 실패해도 원문을 유지하고 닫을 수 있다', async () => {
  const existing: KeyStatus = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
  }
  const rotated: Issued = {
    keyId: '22222222-2222-4222-8222-222222222222',
    issuedAt: new Date(2026, 11, 15, 15, 5, 0).toISOString(),
    secret: 'qwa_' + 'F'.repeat(44),
  }
  const refetch = holdResponse()
  let gets = 0
  const keyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      gets += 1
      if (gets === 1) return HttpResponse.json(existing)
      await refetch.pending
      return HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
        { status: 503 },
      )
    }),
    http.put(keyPath, () => HttpResponse.json(rotated)),
  )
  const input = showRoute('/account')
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '교체' }))
  const confirm = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  await input.click(confirm.getByRole('button', { name: '교체' }))
  const dialogElement = await screen.findByRole('dialog', { name: '작성 키를 교체했습니다' })
  const dialog = within(dialogElement)
  await waitFor(() => expect(gets).toBe(2))
  await act(async () => {
    refetch.release()
    await Promise.resolve()
  })
  expect(await within(panel).findByText('작성 키 상태를 불러오지 못했습니다.')).toBeVisible()
  expect(dialog.getByText(rotated.secret)).toBeVisible()
  await input.click(dialog.getByRole('button', { name: '결과 창 닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(document.body.innerHTML).not.toContain(rotated.secret)
  expect(within(panel).getByRole('heading', { name: '작성 Agent 키' })).toHaveFocus()
})

test('작성 키 교체·폐기 실패는 누른 버튼으로 초점을 돌리고 재조회 중에도 버튼을 켜 둔다', async () => {
  const existing: KeyStatus = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
  }
  const rotateRefetch = holdResponse()
  const revokeRefetch = holdResponse()
  let gets = 0
  let puts = 0
  let deletes = 0
  const keyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      gets += 1
      if (gets === 1) return HttpResponse.json(existing)
      if (gets === 2) {
        await rotateRefetch.pending
        return HttpResponse.json(existing)
      }
      await revokeRefetch.pending
      return HttpResponse.json(existing)
    }),
    http.put(keyPath, () => {
      puts += 1
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'stale', retryable: false },
        { status: 409 },
      )
    }),
    http.delete(keyPath, () => {
      deletes += 1
      return HttpResponse.json<ContractError>(
        { code: 'FORBIDDEN', reason: 'forbidden', retryable: false },
        { status: 403 },
      )
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  const rotateButton = await within(panel).findByRole('button', { name: '교체' })
  await input.click(rotateButton)
  const rotate = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  await input.click(rotate.getByRole('button', { name: '교체' }))
  expect(await within(panel).findByText('작성 키 상태를 다시 확인하세요.')).toHaveAttribute('role', 'alert')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await waitFor(() => expect(gets).toBe(2))
  expect(rotateButton).toHaveFocus()
  expect(rotateButton).toHaveAttribute('aria-disabled', 'false')
  expect(puts).toBe(1)
  await act(async () => {
    rotateRefetch.release()
    await Promise.resolve()
  })

  const revokeButton = within(panel).getByRole('button', { name: '폐기' })
  await input.click(revokeButton)
  const revoke = within(await screen.findByRole('dialog', { name: '작성 키를 폐기할까요?' }))
  await input.click(revoke.getByRole('button', { name: '폐기' }))
  expect(await within(panel).findByText('이 탭에서 다시 로그인한 뒤 시도하세요.')).toHaveAttribute('role', 'alert')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await waitFor(() => expect(gets).toBe(3))
  expect(revokeButton).toHaveFocus()
  expect(revokeButton).toHaveAttribute('aria-disabled', 'false')
  expect(deletes).toBe(1)
  await act(async () => {
    revokeRefetch.release()
    await Promise.resolve()
  })

  // 다른 계정의 탭이 되면 버튼을 잠그고 확인 창을 열지 않는다.
  sessionStorage.setItem('qarness-web:tab-user', memberId)
  act(() => {
    client.setQueryData(['author-key-status', adminId], { ...existing, issuedAt: '2026-12-18T01:00:00Z' })
  })
  for (const button of [rotateButton, revokeButton]) {
    await waitFor(() => expect(button).toHaveAttribute('aria-disabled', 'true'))
    await input.click(button)
    expect(screen.queryByRole('dialog')).toBeNull()
  }
})

test('작성 키 발급 실패는 보내는 동안만 잠그고 재조회 중에도 버튼과 초점을 남긴다', async () => {
  const postHeld = holdResponse()
  const refetchHeld = holdResponse()
  let gets = 0
  let posts = 0
  const keyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      gets += 1
      if (gets === 1) return HttpResponse.json<KeyStatus | null>(null)
      await refetchHeld.pending
      return HttpResponse.json<KeyStatus | null>(null)
    }),
    http.post(keyPath, async () => {
      posts += 1
      await postHeld.pending
      return HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
        { status: 503 },
      )
    }),
  )
  const input = showRoute('/account')
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  const issueButton = await within(panel).findByRole('button', { name: '작성 키 발급' })
  await input.click(issueButton)
  await waitFor(() => expect(posts).toBe(1))
  expect(issueButton).toHaveFocus()
  expect(issueButton).toHaveAttribute('aria-disabled', 'true')
  expect(issueButton).not.toHaveAttribute('disabled')
  await input.click(issueButton)
  expect(posts).toBe(1)
  postHeld.release()
  expect(
    await within(panel).findByText('작성 키 요청을 완료하지 못했습니다. 상태를 확인한 뒤 다시 시도하세요.'),
  ).toHaveAttribute('role', 'alert')
  await waitFor(() => expect(gets).toBe(2))
  expect(issueButton).toHaveFocus()
  expect(issueButton).toHaveAttribute('aria-disabled', 'false')
  await act(async () => {
    refetchHeld.release()
    await Promise.resolve()
  })
  expect(issueButton).toHaveFocus()
})

test('작성 키 확인 창은 백그라운드 상태 조회가 진행 중이어도 같은 사용자면 요청을 보낸다', async () => {
  const existing: KeyStatus = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
  }
  const rotated: Issued = {
    keyId: '22222222-2222-4222-8222-222222222222',
    issuedAt: new Date(2026, 11, 15, 15, 5, 0).toISOString(),
    secret: 'qwa_' + 'G'.repeat(44),
  }
  const statusHeld = holdResponse()
  let gets = 0
  let puts = 0
  let current: KeyStatus = existing
  const keyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      gets += 1
      if (gets === 1) return HttpResponse.json(current)
      await statusHeld.pending
      return HttpResponse.json(current)
    }),
    http.put(keyPath, async ({ request }) => {
      puts += 1
      expect(await request.json()).toEqual({ keyId: existing.keyId })
      current = { keyId: rotated.keyId, issuedAt: rotated.issuedAt }
      return HttpResponse.json(rotated)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '교체' }))
  const dialog = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  await act(async () => {
    void client.invalidateQueries({ queryKey: ['author-key-status', adminId] })
    await Promise.resolve()
  })
  await waitFor(() => expect(gets).toBe(2))
  const submit = dialog.getByRole('button', { name: '교체' })
  expect(submit).toHaveAttribute('aria-disabled', 'false')
  await input.click(submit)
  expect(await screen.findByRole('dialog', { name: '작성 키를 교체했습니다' })).toBeVisible()
  expect(puts).toBe(1)
  await act(async () => {
    statusHeld.release()
    await Promise.resolve()
  })
})

test('작성 키 확인 창은 상태 조회가 실패한 뒤에도 같은 사용자면 요청을 보낸다', async () => {
  const existing: KeyStatus = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
  }
  const rotated: Issued = {
    keyId: '22222222-2222-4222-8222-222222222222',
    issuedAt: new Date(2026, 11, 15, 15, 5, 0).toISOString(),
    secret: 'qwa_' + 'H'.repeat(44),
  }
  let gets = 0
  let puts = 0
  const keyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(keyPath, () => {
      gets += 1
      if (gets === 1) return HttpResponse.json(existing)
      return HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
        { status: 503 },
      )
    }),
    http.put(keyPath, () => {
      puts += 1
      return HttpResponse.json(rotated)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '교체' }))
  const dialog = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  await act(async () => {
    await client.invalidateQueries({ queryKey: ['author-key-status', adminId] })
  })
  expect(await within(panel).findByText('작성 키 상태를 불러오지 못했습니다.')).toBeVisible()
  expect(screen.getByRole('dialog', { name: '작성 키를 교체할까요?' })).toBeVisible()
  const submit = dialog.getByRole('button', { name: '교체' })
  expect(submit).toHaveAttribute('aria-disabled', 'false')
  await input.click(submit)
  expect(await screen.findByRole('dialog', { name: '작성 키를 교체했습니다' })).toBeVisible()
  expect(puts).toBe(1)
})

test('작성 키 확인 창을 연 뒤 이 탭 사용자가 달라지면 창을 닫고 다시 로그인 안내를 보인다', async () => {
  const existing: KeyStatus = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
  }
  let puts = 0
  const keyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(keyPath, () => HttpResponse.json(existing)),
    http.put(keyPath, () => {
      puts += 1
      return HttpResponse.json(existing)
    }),
  )
  const input = showRoute('/account')
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '교체' }))
  const dialog = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  sessionStorage.setItem('qarness-web:tab-user', memberId)
  await input.click(dialog.getByRole('button', { name: '교체' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(await within(panel).findByText('이 탭에서 다시 로그인한 뒤 시도하세요.')).toHaveAttribute('role', 'alert')
  expect(puts).toBe(0)
})

const refusedStatusScreens = [
  { code: 'SESSION_EXPIRED', status: 401, shows: () => screen.findByRole('heading', { name: '로그인' }) },
  {
    code: 'PASSWORD_CHANGE_REQUIRED',
    status: 403,
    shows: () => screen.findByText('작성 키 상태를 불러오지 못했습니다.'),
  },
] as const

for (const { code, status, shows } of refusedStatusScreens) {
  test(`작성 키 상태 조회가 ${code}를 알리면 결과 창과 원문을 버리고 /me만 다시 읽는다`, async () => {
    const issued: Issued = {
      keyId: '11111111-1111-4111-8111-111111111111',
      issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
      secret: 'qwa_status_session_expired_secret',
    }
    const keyPath = endpoint('/me/author-key')
    const errorGate = holdResponse()
    let getCalls = 0
    let meCalls = 0
    accountFixtures()
    server.use(
      http.get(endpoint('/me'), () => {
        meCalls += 1
        return HttpResponse.json(fullAdmin)
      }),
      http.get(keyPath, async () => {
        getCalls += 1
        if (getCalls === 1) return HttpResponse.json<KeyStatus | ContractError | null>(null)
        await errorGate.pending
        return HttpResponse.json<KeyStatus | ContractError | null>({ code, reason: code, retryable: false }, { status })
      }),
      http.post(keyPath, () => HttpResponse.json(issued, { status: 201 })),
    )
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const input = showRoute('/account', client)
    const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
    await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
    const dialog = within(await screen.findByRole('dialog', { name: '작성 키를 발급했습니다' }))
    expect(dialog.getByText(issued.secret)).toBeVisible()
    await waitFor(() => expect(getCalls).toBe(2))
    const meCallsBefore = meCalls
    errorGate.release()
    expect(await shows()).toBeVisible()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.body.innerHTML).not.toContain(issued.secret)
    expect(
      JSON.stringify(
        client
          .getQueryCache()
          .getAll()
          .map((query) => query.state.data ?? null),
      ),
    ).not.toContain(issued.secret)
    await waitFor(() => expect(meCalls).toBe(meCallsBefore + 1))
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    expect(getCalls).toBe(2)
    expect(meCalls).toBe(meCallsBefore + 1)
    expect(await shows()).toBeVisible()
  })
}

test('작성 키 쓰기 성공은 재조회를 기다리지 않고 상태 캐시를 바꾸며 원문을 캐시에 넣지 않는다', async () => {
  const issued: Issued = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
    secret: 'qwa_optimistic_issue_secret',
  }
  const rotated: Issued = {
    keyId: '22222222-2222-4222-8222-222222222222',
    issuedAt: new Date(2026, 11, 15, 14, 25, 0).toISOString(),
    secret: 'qwa_optimistic_rotate_secret',
  }
  const keyPath = endpoint('/me/author-key')
  const issueGate = holdResponse()
  const rotateGate = holdResponse()
  const revokeGate = holdResponse()
  let current: KeyStatus | null = null
  let gets = 0
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      gets += 1
      if (gets === 1) return HttpResponse.json<KeyStatus | null>(null)
      if (gets === 2) {
        await issueGate.pending
        return HttpResponse.json(current)
      }
      if (gets === 3) {
        await rotateGate.pending
        return HttpResponse.json<ContractError>(
          { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
          { status: 503 },
        )
      }
      if (gets === 4) return HttpResponse.json(current)
      await revokeGate.pending
      return HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
        { status: 503 },
      )
    }),
    http.post(keyPath, () => {
      current = { keyId: issued.keyId, issuedAt: issued.issuedAt }
      return HttpResponse.json(issued, { status: 201 })
    }),
    http.put(keyPath, () => {
      current = { keyId: rotated.keyId, issuedAt: rotated.issuedAt }
      return HttpResponse.json(rotated)
    }),
    http.delete(keyPath, () => {
      current = null
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })

  await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
  const issueDialog = within(await screen.findByRole('dialog', { name: '작성 키를 발급했습니다' }))
  await waitFor(() => expect(gets).toBe(2))
  expect(client.getQueryData(['author-key-status', adminId])).toEqual({
    keyId: issued.keyId,
    issuedAt: issued.issuedAt,
  })
  expect(
    JSON.stringify(
      client
        .getQueryCache()
        .getAll()
        .map((query) => query.state.data ?? null),
    ),
  ).not.toContain(issued.secret)
  expect(within(panel).getByText(/키 ID/)).toHaveTextContent(issued.keyId)
  expect(within(panel).queryByText('발급한 작성 키가 없습니다.')).toBeNull()
  issueGate.release()
  await waitFor(() => expect(client.getQueryState(['author-key-status', adminId])?.fetchStatus).toBe('idle'))
  await input.click(issueDialog.getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

  const rotateButton = await within(panel).findByRole('button', { name: '교체' })
  await waitFor(() => expect(rotateButton).toHaveAttribute('aria-disabled', 'false'))
  await input.click(rotateButton)
  const rotateConfirm = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  await input.click(rotateConfirm.getByRole('button', { name: '교체' }))
  const rotateDialog = within(await screen.findByRole('dialog', { name: '작성 키를 교체했습니다' }))
  await waitFor(() => expect(gets).toBe(3))
  expect(client.getQueryData(['author-key-status', adminId])).toEqual({
    keyId: rotated.keyId,
    issuedAt: rotated.issuedAt,
  })
  expect(
    JSON.stringify(
      client
        .getQueryCache()
        .getAll()
        .map((query) => query.state.data ?? null),
    ),
  ).not.toContain(rotated.secret)
  const rotatedLine = within(panel).getByText(/키 ID/)
  expect(rotatedLine).toHaveTextContent(rotated.keyId)
  expect(rotatedLine).not.toHaveTextContent(issued.keyId)
  rotateGate.release()
  expect(await within(panel).findByText('작성 키 상태를 불러오지 못했습니다.')).toBeVisible()
  expect(client.getQueryData(['author-key-status', adminId])).toEqual({
    keyId: rotated.keyId,
    issuedAt: rotated.issuedAt,
  })
  await input.click(rotateDialog.getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await input.click(await within(panel).findByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(gets).toBe(4))
  const revokeButton = await within(panel).findByRole('button', { name: '폐기' })
  await waitFor(() => expect(revokeButton).toHaveAttribute('aria-disabled', 'false'))
  await input.click(revokeButton)
  const revokeConfirm = within(await screen.findByRole('dialog', { name: '작성 키를 폐기할까요?' }))
  await input.click(revokeConfirm.getByRole('button', { name: '폐기' }))
  await waitFor(() => expect(gets).toBe(5))
  expect(await within(panel).findByText('발급한 작성 키가 없습니다.')).toBeVisible()
  expect(client.getQueryData(['author-key-status', adminId])).toBeNull()
  revokeGate.release()
  expect(await within(panel).findByText('작성 키 상태를 불러오지 못했습니다.')).toBeVisible()
  expect(
    JSON.stringify(
      client
        .getQueryCache()
        .getAll()
        .map((query) => query.state.data ?? null),
    ),
  ).not.toContain(issued.secret)
  expect(
    JSON.stringify(
      client
        .getQueryCache()
        .getAll()
        .map((query) => query.state.data ?? null),
    ),
  ).not.toContain(rotated.secret)
})

test('진행 중이던 상태 조회가 늦게 와도 쓰기 성공 응답의 상태를 덮지 않는다', async () => {
  const issued: Issued = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
    secret: 'qwa_cancel_old_status_secret',
  }
  const keyPath = endpoint('/me/author-key')
  const postGate = holdResponse()
  const oldGate = holdResponse()
  const newGate = holdResponse()
  let current: KeyStatus | null = null
  let gets = 0
  let posts = 0
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      gets += 1
      if (gets === 1) return HttpResponse.json<KeyStatus | null>(null)
      if (gets === 2) {
        await oldGate.pending
        return HttpResponse.json<KeyStatus | null>(null)
      }
      await newGate.pending
      return HttpResponse.json(current)
    }),
    http.post(keyPath, async () => {
      posts += 1
      await postGate.pending
      current = { keyId: issued.keyId, issuedAt: issued.issuedAt }
      return HttpResponse.json(issued, { status: 201 })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
  await waitFor(() => expect(posts).toBe(1))
  await act(async () => {
    void client.invalidateQueries({ queryKey: ['author-key-status', adminId] })
    await Promise.resolve()
  })
  await waitFor(() => expect(gets).toBe(2))
  postGate.release()
  const dialog = within(await screen.findByRole('dialog', { name: '작성 키를 발급했습니다' }))
  await waitFor(() => expect(gets).toBeGreaterThanOrEqual(3))
  expect(client.getQueryData(['author-key-status', adminId])).toEqual({
    keyId: issued.keyId,
    issuedAt: issued.issuedAt,
  })
  await act(async () => {
    oldGate.release()
    await Promise.resolve()
    await Promise.resolve()
  })
  expect(client.getQueryData(['author-key-status', adminId])).toEqual({
    keyId: issued.keyId,
    issuedAt: issued.issuedAt,
  })
  expect(within(panel).getByText(/키 ID/)).toHaveTextContent(issued.keyId)
  newGate.release()
  await waitFor(() => expect(client.getQueryState(['author-key-status', adminId])?.fetchStatus).toBe('idle'))
  expect(client.getQueryData(['author-key-status', adminId])).toEqual({
    keyId: issued.keyId,
    issuedAt: issued.issuedAt,
  })
  expect(dialog.getByText(issued.secret)).toBeVisible()
})

test('작성 키 요청 중 화면을 떠나면 성공을 원문 없는 토스트로 알리고 다시 들어올 때 이전 상태를 보이지 않는다', async () => {
  const issued: Issued = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
    secret: 'qwa_left_screen_secret',
  }
  const keyPath = endpoint('/me/author-key')
  const postGate = holdResponse()
  const refetchGate = holdResponse()
  let current: KeyStatus | null = null
  let posts = 0
  let holdGet = false
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      if (holdGet) await refetchGate.pending
      return HttpResponse.json<KeyStatus | null>(current)
    }),
    http.post(keyPath, async () => {
      posts += 1
      await postGate.pending
      current = { keyId: issued.keyId, issuedAt: issued.issuedAt }
      return HttpResponse.json(issued, { status: 201 })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
  await waitFor(() => expect(posts).toBe(1))
  await input.click(screen.getByRole('link', { name: '홈' }))
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  postGate.release()
  const toastItem = await screen.findByText('작성 키 원문을 표시하지 못했습니다. 키를 교체해 새 원문을 받으세요.')
  expect(toastItem.closest('[data-sonner-toast]')).toHaveTextContent(
    '작성 키 원문을 표시하지 못했습니다. 키를 교체해 새 원문을 받으세요.',
  )
  expect(toastItem.closest('[data-sonner-toast]')?.textContent).not.toContain(issued.secret)
  expect(document.body.innerHTML).not.toContain(issued.secret)
  expect(client.getQueryState(['author-key-status', adminId])).toBeUndefined()
  expect(
    JSON.stringify(
      client
        .getQueryCache()
        .getAll()
        .map((query) => query.state.data ?? null),
    ),
  ).not.toContain(issued.secret)
  expect(screen.queryByRole('dialog')).toBeNull()

  holdGet = true
  await input.click(screen.getByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '계정 설정' }))
  const returnedPanel = await screen.findByRole('region', { name: '작성 Agent 키' })
  expect(await within(returnedPanel).findByText('작성 키를 불러오는 중')).toBeVisible()
  expect(within(returnedPanel).queryByText('발급한 작성 키가 없습니다.')).toBeNull()
  await act(async () => {
    refetchGate.release()
    await Promise.resolve()
  })
  expect(await within(returnedPanel).findByText(/키 ID/)).toHaveTextContent(issued.keyId)
})

test('작성 키 폐기 요청 중 화면을 떠나면 폐기 토스트를 띄우고 다시 들어올 때 이전 키를 보이지 않는다', async () => {
  const existing: KeyStatus = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
  }
  const keyPath = endpoint('/me/author-key')
  const deleteGate = holdResponse()
  const refetchGate = holdResponse()
  let serverKey: KeyStatus | null = existing
  let deletes = 0
  let holdGet = false
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      if (holdGet) await refetchGate.pending
      return HttpResponse.json<KeyStatus | null>(serverKey)
    }),
    http.delete(keyPath, async () => {
      deletes += 1
      await deleteGate.pending
      serverKey = null
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '폐기' }))
  const confirm = within(await screen.findByRole('dialog', { name: '작성 키를 폐기할까요?' }))
  await input.click(confirm.getByRole('button', { name: '폐기' }))
  await waitFor(() => expect(deletes).toBe(1))
  fireEvent.click(screen.getByRole('link', { name: '홈', hidden: true }))
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  deleteGate.release()
  const toastItem = await screen.findByText('작성 Agent 키를 폐기했습니다.')
  expect(toastItem.closest('[data-sonner-toast]')).toHaveTextContent('작성 Agent 키를 폐기했습니다.')
  expect(client.getQueryState(['author-key-status', adminId])).toBeUndefined()
  expect(screen.queryByRole('dialog')).toBeNull()

  holdGet = true
  await input.click(screen.getByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '계정 설정' }))
  const returnedPanel = await screen.findByRole('region', { name: '작성 Agent 키' })
  expect(await within(returnedPanel).findByText('작성 키를 불러오는 중')).toBeVisible()
  expect(returnedPanel.textContent).not.toContain(existing.keyId)
  await act(async () => {
    refetchGate.release()
    await Promise.resolve()
  })
  expect(await within(returnedPanel).findByText('발급한 작성 키가 없습니다.')).toBeVisible()
})

test('작성 키 교체 요청 중 화면을 떠나면 안내 토스트를 띄우고 다시 들어올 때 이전 키를 보이지 않는다', async () => {
  const existing: KeyStatus = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
  }
  const rotated: Issued = {
    keyId: '22222222-2222-4222-8222-222222222222',
    issuedAt: new Date(2026, 11, 15, 15, 5, 0).toISOString(),
    secret: 'qwa_' + 'R'.repeat(44),
  }
  const keyPath = endpoint('/me/author-key')
  const putGate = holdResponse()
  const refetchGate = holdResponse()
  let serverKey: KeyStatus | null = existing
  let puts = 0
  let holdGet = false
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      if (holdGet) await refetchGate.pending
      return HttpResponse.json<KeyStatus | null>(serverKey)
    }),
    http.put(keyPath, async () => {
      puts += 1
      await putGate.pending
      serverKey = { keyId: rotated.keyId, issuedAt: rotated.issuedAt }
      return HttpResponse.json(rotated)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '교체' }))
  const confirm = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
  await input.click(confirm.getByRole('button', { name: '교체' }))
  await waitFor(() => expect(puts).toBe(1))
  fireEvent.click(screen.getByRole('link', { name: '홈', hidden: true }))
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  putGate.release()
  const toastItem = await screen.findByText('작성 키 원문을 표시하지 못했습니다. 키를 교체해 새 원문을 받으세요.')
  expect(toastItem.closest('[data-sonner-toast]')?.textContent).not.toContain(rotated.secret)
  expect(client.getQueryState(['author-key-status', adminId])).toBeUndefined()
  expect(screen.queryByRole('dialog')).toBeNull()

  holdGet = true
  await input.click(screen.getByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '계정 설정' }))
  const returnedPanel = await screen.findByRole('region', { name: '작성 Agent 키' })
  expect(await within(returnedPanel).findByText('작성 키를 불러오는 중')).toBeVisible()
  expect(returnedPanel.textContent).not.toContain(existing.keyId)
  await act(async () => {
    refetchGate.release()
    await Promise.resolve()
  })
  expect(await within(returnedPanel).findByText(/키 ID/)).toHaveTextContent(rotated.keyId)
})

test('작성 키 요청 중 화면을 떠난 뒤 실패하면 화면과 같은 실패 문구를 토스트로 알린다', async () => {
  const keyPath = endpoint('/me/author-key')
  const postGate = holdResponse()
  let posts = 0
  accountFixtures()
  server.use(
    http.post(keyPath, async () => {
      posts += 1
      await postGate.pending
      return HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
        { status: 503 },
      )
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
  await waitFor(() => expect(posts).toBe(1))
  await input.click(screen.getByRole('link', { name: '홈' }))
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  postGate.release()
  const toastItem = await screen.findByText('작성 키 요청을 완료하지 못했습니다. 상태를 확인한 뒤 다시 시도하세요.')
  expect(toastItem.closest('[data-sonner-toast]')?.textContent).not.toContain('qwa_')
  expect(
    JSON.stringify(
      client
        .getQueryCache()
        .getAll()
        .map((query) => query.state.data ?? null),
    ),
  ).not.toContain('qwa_')
})

test('A의 요청 중 세션이 B로 바뀌면 늦은 발급 성공은 토스트·캐시·재조회를 하지 않는다', async () => {
  const issued: Issued = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
    secret: 'qwa_other_session_secret',
  }
  const keyPath = endpoint('/me/author-key')
  const postGate = holdResponse()
  let signedIn: CurrentUser = fullAdmin
  let posts = 0
  let gets = 0
  accountFixtures()
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(signedIn)),
    http.get(keyPath, () => {
      gets += 1
      return HttpResponse.json<KeyStatus | null>(null)
    }),
    http.post(keyPath, async () => {
      posts += 1
      await postGate.pending
      return HttpResponse.json(issued, { status: 201 })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panelA = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panelA).findByRole('button', { name: '작성 키 발급' }))
  await waitFor(() => expect(posts).toBe(1))
  signedIn = { ...fullAdmin, id: memberId, email: 'other@example.org' }
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    await Promise.resolve()
  })
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(tabUser()).toBe(adminId)
  const getsBefore = gets
  postGate.release()
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 80))
  })
  expect(gets).toBe(getsBefore)
  expect(screen.queryByText('작성 키 원문을 표시하지 못했습니다. 키를 교체해 새 원문을 받으세요.')).toBeNull()
  expect(client.getQueryData(['author-key-status', adminId])).toBeUndefined()
  expect(document.body.innerHTML).not.toContain(issued.secret)
})

test.each([
  ['SESSION_EXPIRED', 401],
  ['FORBIDDEN', 403],
] as const)('A의 요청 중 세션이 B로 바뀌면 늦은 %s 응답은 로그인 화면을 건드리지 않는다', async (code, status) => {
  const keyPath = endpoint('/me/author-key')
  const postGate = holdResponse()
  let signedIn: CurrentUser = fullAdmin
  let posts = 0
  let meCalls = 0
  accountFixtures()
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      return HttpResponse.json(signedIn)
    }),
    http.get(keyPath, () => HttpResponse.json<KeyStatus | null>(null)),
    http.post(keyPath, async () => {
      posts += 1
      if (posts === 1) {
        await postGate.pending
        return refusal(code, status)
      }
      return HttpResponse.json<ContractError | Issued>(
        {
          keyId: '22222222-2222-4222-8222-222222222222',
          issuedAt: new Date(2026, 11, 15, 15, 5, 0).toISOString(),
          secret: 'qwa_b_session_secret',
        },
        { status: 201 },
      )
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  const panelA = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panelA).findByRole('button', { name: '작성 키 발급' }))
  await waitFor(() => expect(posts).toBe(1))
  signedIn = { ...fullAdmin, id: memberId, email: 'other@example.org' }
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    await Promise.resolve()
  })
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  const meBefore = meCalls
  postGate.release()
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 80))
  })
  expect(screen.getByRole('heading', { name: '로그인' })).toBeVisible()
  expect(meCalls).toBe(meBefore)
  expect(screen.queryByText('작성 키 원문을 표시하지 못했습니다. 키를 교체해 새 원문을 받으세요.')).toBeNull()
  expect(screen.queryByText('작성 키 요청을 완료하지 못했습니다. 상태를 확인한 뒤 다시 시도하세요.')).toBeNull()
  expect(client.getQueryData(['author-key-status', adminId])).toBeUndefined()
})

test('떠난 뒤 늦게 온 발급 성공이 이미 폐기한 상태를 덮지 않는다', async () => {
  const issued: Issued = {
    keyId: '11111111-1111-4111-8111-111111111111',
    issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
    secret: 'qwa_late_issue_secret',
  }
  const keyPath = endpoint('/me/author-key')
  const postGate = holdResponse()
  let serverKey: KeyStatus | null = null
  let posts = 0
  let deletes = 0
  accountFixtures()
  server.use(
    http.get(keyPath, () => HttpResponse.json(serverKey)),
    http.post(keyPath, async () => {
      posts += 1
      serverKey = { keyId: issued.keyId, issuedAt: issued.issuedAt }
      await postGate.pending
      return HttpResponse.json(issued, { status: 201 })
    }),
    http.delete(keyPath, () => {
      deletes += 1
      serverKey = null
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const input = showRoute('/account', client)
  let panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  await input.click(await within(panel).findByRole('button', { name: '작성 키 발급' }))
  await waitFor(() => expect(posts).toBe(1))
  await input.click(screen.getByRole('link', { name: '홈' }))
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '계정 설정' }))
  panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  const revokeButton = await within(panel).findByRole('button', { name: '폐기' })
  await waitFor(() => expect(revokeButton).toHaveAttribute('aria-disabled', 'false'))
  await input.click(revokeButton)
  const confirm = within(await screen.findByRole('dialog', { name: '작성 키를 폐기할까요?' }))
  await input.click(confirm.getByRole('button', { name: '폐기' }))
  await waitFor(() => expect(deletes).toBe(1))
  expect(await within(panel).findByText('발급한 작성 키가 없습니다.')).toBeVisible()
  expect(client.getQueryData(['author-key-status', adminId])).toBeNull()
  postGate.release()
  expect(await screen.findByText('작성 키 원문을 표시하지 못했습니다. 키를 교체해 새 원문을 받으세요.')).toBeVisible()
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 80))
  })
  expect(within(panel).getByText('발급한 작성 키가 없습니다.')).toBeVisible()
  expect(client.getQueryData(['author-key-status', adminId])).toBeNull()
  expect(document.body.innerHTML).not.toContain(issued.secret)
})

test('쓰기 뒤 상태 조회가 버튼을 없애면 초점이 있던 버튼 대신 카드 제목으로 옮긴다', async () => {
  for (const mode of ['failure', 'empty'] as const) {
    cleanup()
    toast.dismiss()
    server.resetHandlers()
    sessionStorage.clear()
    const existing: KeyStatus = {
      keyId: '11111111-1111-4111-8111-111111111111',
      issuedAt: new Date(2026, 11, 15, 14, 20, 0).toISOString(),
    }
    const keyPath = endpoint('/me/author-key')
    const refetchGate = holdResponse()
    let gets = 0
    accountFixtures()
    server.use(
      http.get(keyPath, async () => {
        gets += 1
        if (gets === 1) return HttpResponse.json(existing)
        await refetchGate.pending
        if (mode === 'failure') {
          return HttpResponse.json<ContractError>(
            { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
            { status: 503 },
          )
        }
        return HttpResponse.json<KeyStatus | null>(null)
      }),
      http.put(keyPath, () =>
        HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'stale', retryable: false },
          { status: 409 },
        ),
      ),
    )
    const input = showRoute('/account')
    const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
    const rotateButton = await within(panel).findByRole('button', { name: '교체' })
    await input.click(rotateButton)
    const confirm = within(await screen.findByRole('dialog', { name: '작성 키를 교체할까요?' }))
    await input.click(confirm.getByRole('button', { name: '교체' }))
    expect(await within(panel).findByText('작성 키 상태를 다시 확인하세요.')).toHaveAttribute('role', 'alert')
    await waitFor(() => expect(gets).toBe(2))
    expect(rotateButton).toHaveFocus()
    await act(async () => {
      refetchGate.release()
      await Promise.resolve()
    })
    if (mode === 'failure') {
      expect(await within(panel).findByText('작성 키 상태를 불러오지 못했습니다.')).toBeVisible()
    } else {
      expect(await within(panel).findByText('발급한 작성 키가 없습니다.')).toBeVisible()
    }
    await waitFor(() => expect(within(panel).getByRole('heading', { name: '작성 Agent 키' })).toHaveFocus())
  }

  cleanup()
  toast.dismiss()
  server.resetHandlers()
  sessionStorage.clear()
  const retryGate = holdResponse()
  let retryGets = 0
  const retryKeyPath = endpoint('/me/author-key')
  accountFixtures()
  server.use(
    http.get(retryKeyPath, async () => {
      retryGets += 1
      if (retryGets === 1) {
        return HttpResponse.json<KeyStatus | ContractError | null>(
          { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
          { status: 503 },
        )
      }
      await retryGate.pending
      return HttpResponse.json<KeyStatus | null>(null)
    }),
  )
  const retryInput = showRoute('/account')
  const retryPanel = await screen.findByRole('region', { name: '작성 Agent 키' })
  const retryButton = await within(retryPanel).findByRole('button', { name: '다시 시도' })
  expect(await within(retryPanel).findByText('작성 키 상태를 불러오지 못했습니다.')).toBeVisible()
  await retryInput.click(retryButton)
  await waitFor(() => expect(retryGets).toBe(2))
  expect(await within(retryPanel).findByText('작성 키를 불러오는 중')).toBeVisible()
  await waitFor(() => expect(within(retryPanel).getByRole('heading', { name: '작성 Agent 키' })).toHaveFocus())
  await act(async () => {
    retryGate.release()
    await Promise.resolve()
  })
  expect(await within(retryPanel).findByText('발급한 작성 키가 없습니다.')).toBeVisible()
  expect(within(retryPanel).getByRole('heading', { name: '작성 Agent 키' })).toHaveFocus()
})

test('쓰기 뒤 상태 조회가 실패해도 사용자가 초점을 옮겼으면 그대로 둔다', async () => {
  const keyPath = endpoint('/me/author-key')
  const refetchGate = holdResponse()
  let gets = 0
  accountFixtures()
  server.use(
    http.get(keyPath, async () => {
      gets += 1
      if (gets === 1) return HttpResponse.json<KeyStatus | ContractError | null>(null)
      await refetchGate.pending
      return HttpResponse.json<KeyStatus | ContractError | null>(
        { code: 'UNAVAILABLE', reason: 'offline', retryable: true },
        { status: 503 },
      )
    }),
    http.post(keyPath, () =>
      HttpResponse.json<ContractError>({ code: 'UNAVAILABLE', reason: 'offline', retryable: true }, { status: 503 }),
    ),
  )
  const input = showRoute('/account')
  const panel = await screen.findByRole('region', { name: '작성 Agent 키' })
  const issueButton = await within(panel).findByRole('button', { name: '작성 키 발급' })
  await input.click(issueButton)
  expect(
    await within(panel).findByText('작성 키 요청을 완료하지 못했습니다. 상태를 확인한 뒤 다시 시도하세요.'),
  ).toHaveAttribute('role', 'alert')
  await waitFor(() => expect(gets).toBe(2))
  expect(issueButton).toHaveFocus()
  const currentField = screen.getByLabelText('현재 암호')
  currentField.focus()
  expect(currentField).toHaveFocus()
  await act(async () => {
    refetchGate.release()
    await Promise.resolve()
  })
  expect(await within(panel).findByText('작성 키 상태를 불러오지 못했습니다.')).toBeVisible()
  await waitFor(() => expect(within(panel).getByRole('heading', { name: '작성 Agent 키' })).not.toHaveFocus())
  expect(currentField).toHaveFocus()
})

test.each(sessions)('사용자 만들기가 거절되면 세션을 확인하고 재전송하지 않는다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, fullAdmin, session)
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
    http.get(endpoint('/users'), () => HttpResponse.json(roster)),
    http.post(endpoint('/users'), deny),
  )
  const input = showRoute('/admin/users')
  await input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
  const form = within(screen.getByRole('dialog'))
  await input.type(form.getByLabelText('이메일'), 'new@example.org')
  await input.click(form.getByRole('button', { name: '만들기' }))
  await check('이 사용자에 대해 작업할 권한이 없습니다.', '요청을 완료하지 못했습니다. 다시 시도하세요.')
})

test.each(sessions)('작성 키 발급이 거절되면 세션을 확인한다 · %s', async (session) => {
  accountFixtures()
  const { deny, check } = forbidWrite(server, fullAdmin, session)
  server.use(http.post(endpoint('/me/author-key'), deny))
  const input = showRoute('/account')
  await input.click(await screen.findByRole('button', { name: '작성 키 발급' }))
  await check(
    '이 탭에서 다시 로그인한 뒤 시도하세요.',
    '작성 키 요청을 완료하지 못했습니다. 상태를 확인한 뒤 다시 시도하세요.',
  )
})

test.each(sessions)('암호 변경이 거절되면 세션을 확인한다 · %s', async (session) => {
  accountFixtures()
  const { deny, check } = forbidWrite(server, fullAdmin, session)
  server.use(http.put(endpoint('/me/password'), deny))
  const input = showRoute('/account')
  await input.type(await screen.findByLabelText('현재 암호'), 'old-pass1')
  await input.type(screen.getByLabelText('새 암호'), 'abcd1234')
  await input.type(screen.getByLabelText('새 암호 확인'), 'abcd1234')
  await input.click(screen.getByRole('button', { name: '암호 변경' }))
  await check('암호를 바꾸지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')
})

test.each(sessions)('로그아웃이 거절되면 세션을 확인한다 · %s', async (session) => {
  accountFixtures()
  const { deny, check } = forbidWrite(server, fullAdmin, session)
  server.use(http.delete(endpoint('/session'), deny))
  const input = showRoute('/account')
  await input.click(await screen.findByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '로그아웃' }))
  await check('로그아웃하지 못했습니다. 다시 시도하세요.')
})

test.each(['FORBIDDEN', 'PASSWORD_CHANGE_REQUIRED'] as const)(
  '사용자 만들기 뒤 암호 변경 전용 화면에서 저장을 거절당하면 실패를 알린다 · %s',
  async (code) => {
    let checks = 0
    const { deny } = forbidWrite(server, fullAdmin, '암호 변경 전용')
    server.use(
      http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
      http.get(endpoint('/users'), () => HttpResponse.json(roster)),
      http.post(endpoint('/users'), deny),
      http.put(endpoint('/me/password'), () => {
        server.use(
          http.get(endpoint('/me'), () => {
            checks++
            return refusal('PASSWORD_CHANGE_REQUIRED', 403)
          }),
        )
        return refusal(code, 403)
      }),
    )
    const input = showRoute('/admin/users')
    await input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
    const form = within(screen.getByRole('dialog'))
    await input.type(form.getByLabelText('이메일'), 'new@example.org')
    await input.click(form.getByRole('button', { name: '만들기' }))
    await input.type(await screen.findByLabelText('새 암호'), 'abcd1234')
    await input.type(screen.getByLabelText('새 암호 확인'), 'abcd1234')
    await input.click(screen.getByRole('button', { name: '저장' }))
    expect(await screen.findByText('암호를 바꾸지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.')).toBeVisible()
    expect(checks).toBe(code === 'FORBIDDEN' ? 1 : 0)
  },
)
