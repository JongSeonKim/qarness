import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { accessList } from '@/api/catalog'
import type { ContractError, CurrentUser, ProjectView, UserAccess } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { holdResponse } from '@/test/hold-response'

const endpoint = (path: string) => `*/api/v1/console${path}`
const consolePath = (path: string) => `/api/v1/console${path}`

const adminId = 'a3cfa240-84e3-4990-83e6-e9fb4f89d528'
const secondId = '8cb48973-03fd-46ba-a072-37c76f67d5cb'
const thirdId = '5b58ff36-65d0-4ae2-98b1-a74f3e5d2e22'
const fourthId = '6f47fd18-4b27-4aa8-a4a4-93e2a8f9d111'
const projectAId = '11111111-1111-4111-8111-111111111111'
const projectBId = '22222222-2222-4222-8222-222222222222'
const projectCId = '33333333-3333-4333-8333-333333333333'

const fullAdmin: CurrentUser = {
  id: adminId,
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 2 },
}
const memberUser: CurrentUser = {
  ...fullAdmin,
  id: secondId,
  email: 'writer@example.org',
  role: 'user',
  isAdmin: false,
  allProjectsAccess: false,
  adminCounts: null,
}
const projects: ProjectView[] = [
  { id: projectAId, key: 'PA', name: '프로젝트 A', tcCount: 1 },
  { id: projectBId, key: 'PB', name: '프로젝트 B', tcCount: 1 },
  { id: projectCId, key: 'PC', name: '프로젝트 C', tcCount: 1 },
]

const access = (overrides: Partial<UserAccess> & Pick<UserAccess, 'id' | 'email'>): UserAccess => ({
  role: 'user',
  projectIds: [],
  ...overrides,
})

const selfAccess = access({ id: adminId, email: fullAdmin.email, role: 'admin' })
const secondAccess = access({ id: secondId, email: 'second@example.org', projectIds: [projectAId] })
const contractError = (code: string, status: number) =>
  HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status })

const server = setupServer(
  http.get(endpoint('/me'), () => HttpResponse.json(fullAdmin)),
  http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])),
  http.get(endpoint('/projects'), () => HttpResponse.json<ProjectView[]>(projects)),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  server.resetHandlers()
  sessionStorage.clear()
  localStorage.clear()
})
afterAll(() => {
  server.close()
  vi.unstubAllGlobals()
})

async function loadedMain() {
  await screen.findByRole('navigation', { name: '사이드바' })
  return within(screen.getByRole('main'))
}

function show(path = '/admin/permissions', options: { client?: QueryClient; userId?: string } = {}) {
  if (options.userId) sessionStorage.setItem('qarness-web:tab-user', options.userId)
  else sessionStorage.setItem('qarness-web:tab-user', adminId)
  const client = options.client ?? new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { input: userEvent.setup(), client, router }
}

async function openMemberDialog(input: ReturnType<typeof userEvent.setup>, email: string) {
  await input.click(await screen.findByRole('button', { name: `${email} 권한 설정` }))
  return within(await screen.findByRole('dialog', { name: '권한 설정' }))
}

async function chooseRole(input: ReturnType<typeof userEvent.setup>, option: string) {
  await input.click(screen.getByRole('combobox', { name: '역할' }))
  const listbox = await screen.findByRole('listbox', { name: '역할' })
  await input.click(within(listbox).getByRole('option', { name: option }))
}

test('권한 목록은 본인 표시, 프로젝트 목록 순서의 접근 프로젝트, 없음 낭독과 권한 설정 버튼을 보여 준다', async () => {
  const assigned = access({
    id: thirdId,
    email: 'assigned@example.org',
    projectIds: [projectCId, projectAId],
  })
  const unassigned = access({ id: fourthId, email: 'unassigned@example.org' })
  const backup = access({
    id: '44444444-4444-4444-8444-444444444444',
    email: 'backup-admin@example.org',
    role: 'admin',
  })
  server.use(
    http.get(endpoint('/permissions'), () =>
      HttpResponse.json<UserAccess[]>([selfAccess, backup, assigned, unassigned]),
    ),
  )
  const { input } = show()
  const main = await loadedMain()
  expect(await main.findByRole('heading', { name: '권한', level: 1 })).toBeVisible()
  const table = within(await main.findByRole('table', { name: '권한' }))
  expect(table.getAllByRole('columnheader').map((header) => header.textContent)).toEqual([
    '이메일',
    '역할',
    '접근 프로젝트',
    '동작',
  ])

  const selfRow = table.getByRole('rowheader', { name: `${fullAdmin.email} 나` }).closest('tr')
  expect(selfRow).not.toBeNull()
  const selfCells = within(selfRow!).getAllByRole('cell')
  expect(selfCells[0]).toHaveTextContent('관리자')
  expect(selfCells[1]).toHaveTextContent('모든 프로젝트')
  const selfButton = within(selfRow!).getByRole('button', { name: `${fullAdmin.email} 권한 설정` })
  expect(selfButton).toHaveTextContent('권한 설정')
  expect(selfButton).toBeVisible()

  const backupRow = table.getByRole('rowheader', { name: backup.email }).closest('tr')
  expect(backupRow).not.toBeNull()
  expect(within(backupRow!).getAllByRole('cell')[1]).toHaveTextContent('모든 프로젝트')
  expect(within(backupRow!).getByRole('button', { name: `${backup.email} 권한 설정` })).toBeVisible()

  const assignedRow = table.getByRole('rowheader', { name: assigned.email }).closest('tr')
  expect(assignedRow).not.toBeNull()
  expect(within(assignedRow!).getAllByRole('cell')[0]).toHaveTextContent('사용자')
  expect(within(assignedRow!).getByText('프로젝트 A, 프로젝트 C')).toBeVisible()
  expect(within(assignedRow!).queryByText('프로젝트 B')).toBeNull()

  const unassignedRow = table.getByRole('rowheader', { name: unassigned.email }).closest('tr')
  expect(unassignedRow).not.toBeNull()
  const unassignedCell = within(unassignedRow!).getAllByRole('cell')[1]
  if (!unassignedCell) throw new Error('접근 프로젝트 칸을 찾지 못했습니다.')
  expect(unassignedCell).toHaveAccessibleName('없음')
  expect(within(unassignedCell).getByText('—')).toHaveAttribute('aria-hidden', 'true')

  await input.click(selfButton)
  const dialog = within(await screen.findByRole('dialog', { name: '권한 설정' }))
  expect(dialog.getByText(fullAdmin.email)).toBeVisible()
  expect(dialog.getByRole('combobox', { name: '역할' })).toHaveTextContent('관리자')
  expect(dialog.getByRole('button', { name: '역할 저장' })).toBeDisabled()
  expect(dialog.getByText('관리자 · 모든 프로젝트에 접근할 수 있습니다.')).toBeVisible()
  expect(dialog.queryByText('접근할 프로젝트')).toBeNull()
  expect(dialog.queryByRole('button', { name: '접근 범위 저장' })).toBeNull()
  expect(dialog.getByRole('button', { name: '닫기' })).toBeVisible()
})

test('사용자 대상 창은 프로젝트가 없으면 안내 문구를 보이고 저장 동작을 노출한다', async () => {
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])),
    http.get(endpoint('/projects'), () => HttpResponse.json<ProjectView[]>([])),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  expect(dialog.getByText(secondAccess.email)).toBeVisible()
  expect(dialog.getByRole('combobox', { name: '역할' })).toHaveTextContent('사용자')
  expect(dialog.getByRole('group', { name: '접근할 프로젝트' })).toBeVisible()
  expect(dialog.getByText('프로젝트가 아직 없습니다.')).toBeVisible()
  expect(dialog.getByRole('button', { name: '접근 범위 저장' })).toBeEnabled()
})

test('두 번째 행에서 역할과 접근 범위를 따로 저장하면 그 계정 ID로만 한 번씩 요청한다', async () => {
  let members = [selfAccess, secondAccess]
  const writes: { path: string; body: unknown; tabUser: string | null }[] = []
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>(members)),
    http.put('*/api/v1/console/users/:accountId/role', async ({ request }) => {
      const body = (await request.json()) as { role: 'admin' | 'user' }
      writes.push({ path: new URL(request.url).pathname, body, tabUser: request.headers.get('X-QA-User') })
      members = members.map((member) => (member.id === secondId ? { ...member, role: body.role } : member))
      return new HttpResponse(null, { status: 204 })
    }),
    http.put('*/api/v1/console/users/:accountId/projects', async ({ request }) => {
      const body = (await request.json()) as { projectIds: string[] }
      writes.push({ path: new URL(request.url).pathname, body, tabUser: request.headers.get('X-QA-User') })
      members = members.map((member) => (member.id === secondId ? { ...member, projectIds: body.projectIds } : member))
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).toBeChecked()
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
  expect(writes).toEqual([
    {
      path: consolePath(`/users/${secondId}/projects`),
      body: { projectIds: [projectAId, projectBId] },
      tabUser: adminId,
    },
  ])

  await chooseRole(input, '관리자')
  expect(dialog.getByRole('button', { name: '역할 저장' })).toBeEnabled()
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  expect(await dialog.findByText('역할을 저장했습니다.')).toBeVisible()
  await waitFor(() => expect(dialog.queryByText('접근할 프로젝트')).toBeNull())
  expect(writes).toEqual([
    {
      path: consolePath(`/users/${secondId}/projects`),
      body: { projectIds: [projectAId, projectBId] },
      tabUser: adminId,
    },
    {
      path: consolePath(`/users/${secondId}/role`),
      body: { role: 'admin' },
      tabUser: adminId,
    },
  ])
  expect(writes.filter((write) => write.path.includes(adminId))).toHaveLength(0)
})

test('역할 저장 응답과 목록 갱신을 기다리는 동안 역할 선택과 창 닫기를 잠근다', async () => {
  let member = secondAccess
  let listCalls = 0
  const putGate = holdResponse()
  const refreshGate = holdResponse()
  let putStarted!: () => void
  const started = new Promise<void>((resolve) => {
    putStarted = resolve
  })
  server.use(
    http.get(endpoint('/permissions'), async () => {
      listCalls += 1
      if (listCalls === 1) return HttpResponse.json<UserAccess[]>([selfAccess, member])
      await refreshGate.pending
      return HttpResponse.json<UserAccess[]>([selfAccess, member])
    }),
    http.put('*/api/v1/console/users/:accountId/role', async ({ request }) => {
      const body = (await request.json()) as { role: 'admin' | 'user' }
      member = { ...member, role: body.role }
      putStarted()
      await putGate.pending
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  expect(listCalls).toBe(1)
  await chooseRole(input, '관리자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  await started
  const roleSelect = dialog.getByRole('combobox', { name: '역할' })
  expect(roleSelect).toBeDisabled()
  expect(dialog.getByRole('button', { name: '역할 저장' })).toBeDisabled()
  expect(dialog.getByRole('button', { name: '닫기' })).toBeDisabled()
  await input.keyboard('{Escape}')
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()
  expect(listCalls).toBe(1)

  putGate.release()
  await waitFor(() => expect(listCalls).toBe(2))
  expect(roleSelect).toBeDisabled()
  expect(dialog.getByRole('button', { name: '닫기' })).toBeDisabled()

  refreshGate.release()
  await waitFor(() => expect(roleSelect).toBeEnabled())
  expect(dialog.getByRole('button', { name: '닫기' })).toBeEnabled()
  expect(dialog.getByText('역할을 저장했습니다.')).toBeVisible()
  expect(dialog.getByRole('button', { name: '역할 저장' })).toBeDisabled()
  await waitFor(() => expect(dialog.queryByText('접근할 프로젝트')).toBeNull())
  await input.click(dialog.getByRole('button', { name: '닫기' }))
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).toBeNull()
})

test('역할 저장이 실패해도 고른 값과 창을 남기고 다시 저장할 수 있다', async () => {
  let member = secondAccess
  const bodies: unknown[] = []
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>([selfAccess, member])),
    http.put('*/api/v1/console/users/:accountId/role', async ({ request }) => {
      const body = (await request.json()) as { role: 'admin' | 'user' }
      bodies.push(body)
      if (bodies.length === 1) return contractError('UNAVAILABLE', 503)
      member = { ...member, role: body.role }
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await chooseRole(input, '관리자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  expect(await dialog.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()
  expect(dialog.getByRole('combobox', { name: '역할' })).toHaveTextContent('관리자')
  expect(dialog.getByRole('button', { name: '역할 저장' })).toBeEnabled()

  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  expect(await dialog.findByText('역할을 저장했습니다.')).toBeVisible()
  expect(bodies).toEqual([{ role: 'admin' }, { role: 'admin' }])
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()
})

test('접근 범위 저장이 실패해도 고른 값과 창을 남기고 다시 저장할 수 있다', async () => {
  let member = secondAccess
  const bodies: unknown[] = []
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>([selfAccess, member])),
    http.put('*/api/v1/console/users/:accountId/projects', async ({ request }) => {
      const body = (await request.json()) as { projectIds: string[] }
      bodies.push(body)
      if (bodies.length === 1) return contractError('UNAVAILABLE', 503)
      member = { ...member, projectIds: body.projectIds }
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 A' }))
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  expect(await dialog.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).not.toBeChecked()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).toBeChecked()
  expect(dialog.getByRole('button', { name: '접근 범위 저장' })).toBeEnabled()

  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
  expect(bodies).toEqual([{ projectIds: [projectBId] }, { projectIds: [projectBId] }])
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()
})

test('값을 다시 바꾸면 성공 문구가 사라지고, 창을 닫거나 다른 계정을 열면 저장된 값에서 시작한다', async () => {
  const thirdAccess = access({ id: thirdId, email: 'third@example.org', projectIds: [projectBId] })
  let members = [selfAccess, secondAccess, thirdAccess]
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>(members)),
    http.put('*/api/v1/console/users/:accountId/projects', async ({ request }) => {
      const body = (await request.json()) as { projectIds: string[] }
      const accountId = new URL(request.url).pathname.split('/').at(-2)
      members = members.map((member) => (member.id === accountId ? { ...member, projectIds: body.projectIds } : member))
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  let dialog = await openMemberDialog(input, secondAccess.email)
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).toBeChecked()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).not.toBeChecked()
  await chooseRole(input, '관리자')
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  await input.click(dialog.getByRole('button', { name: '닫기' }))

  dialog = await openMemberDialog(input, thirdAccess.email)
  expect(dialog.getByText(thirdAccess.email)).toBeVisible()
  expect(dialog.getByRole('combobox', { name: '역할' })).toHaveTextContent('사용자')
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).not.toBeChecked()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).toBeChecked()
  expect(dialog.queryByRole('status')).toBeNull()
  expect(dialog.queryByRole('alert')).toBeNull()
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 A' }))
  await input.click(dialog.getByRole('button', { name: '닫기' }))

  dialog = await openMemberDialog(input, secondAccess.email)
  expect(dialog.getByRole('combobox', { name: '역할' })).toHaveTextContent('사용자')
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).toBeChecked()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).not.toBeChecked()
  expect(dialog.queryByRole('status')).toBeNull()
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  expect(dialog.queryByText('프로젝트 접근 범위를 저장했습니다.')).toBeNull()
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
  await input.click(dialog.getByRole('button', { name: '닫기' }))

  dialog = await openMemberDialog(input, thirdAccess.email)
  expect(dialog.queryByRole('status')).toBeNull()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).not.toBeChecked()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).toBeChecked()
  await input.click(dialog.getByRole('button', { name: '닫기' }))

  dialog = await openMemberDialog(input, secondAccess.email)
  expect(dialog.queryByRole('status')).toBeNull()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).toBeChecked()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).toBeChecked()
})

test('불러오는 중에도 제목을 보이고 조회가 끝나면 표를 보여 준다', async () => {
  const held = holdResponse()
  server.use(
    http.get(endpoint('/permissions'), async () => {
      await held.pending
      return HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])
    }),
  )
  show()
  const main = await loadedMain()
  expect(main.getByRole('heading', { name: '권한', level: 1 })).toBeVisible()
  expect(await main.findByRole('status')).toHaveTextContent('권한을 불러오는 중')
  expect(main.queryByRole('table')).toBeNull()
  act(() => {
    held.release()
  })
  expect(await main.findByRole('rowheader', { name: secondAccess.email })).toBeVisible()
})

test('계정 목록 첫 조회 실패는 다시 시도로 그 목록만 다시 읽는다', async () => {
  let permissionCalls = 0
  let projectCalls = 0
  server.use(
    http.get(endpoint('/permissions'), (): HttpResponse<ContractError | UserAccess[]> => {
      permissionCalls += 1
      return permissionCalls === 1
        ? contractError('UNAVAILABLE', 503)
        : HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])
    }),
    http.get(endpoint('/projects'), () => {
      projectCalls += 1
      return HttpResponse.json<ProjectView[]>(projects)
    }),
  )
  const { input } = show()
  const main = await loadedMain()
  const alert = await main.findByRole('alert')
  expect(alert).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(main.getByRole('heading', { name: '권한', level: 1 })).toBeVisible()
  expect(main.queryByRole('table')).toBeNull()
  expect(permissionCalls).toBe(1)
  expect(projectCalls).toBe(1)

  await input.click(main.getByRole('button', { name: '다시 시도' }))
  expect(await main.findByRole('rowheader', { name: secondAccess.email })).toBeVisible()
  expect(permissionCalls).toBe(2)
  expect(projectCalls).toBe(1)
  expect(alert).not.toBeInTheDocument()
})

test('프로젝트 목록 첫 조회 실패는 다시 시도로 그 목록만 다시 읽는다', async () => {
  let permissionCalls = 0
  let projectCalls = 0
  server.use(
    http.get(endpoint('/permissions'), () => {
      permissionCalls += 1
      return HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])
    }),
    http.get(endpoint('/projects'), (): HttpResponse<ContractError | ProjectView[]> => {
      projectCalls += 1
      return projectCalls === 1 ? contractError('UNAVAILABLE', 503) : HttpResponse.json<ProjectView[]>(projects)
    }),
  )
  const { input } = show()
  const main = await loadedMain()
  expect(await main.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(main.getByRole('heading', { name: '권한', level: 1 })).toBeVisible()
  expect(main.queryByRole('table')).toBeNull()
  expect(permissionCalls).toBe(1)
  expect(projectCalls).toBe(1)

  await input.click(main.getByRole('button', { name: '다시 시도' }))
  expect(await main.findByRole('rowheader', { name: secondAccess.email })).toBeVisible()
  expect(permissionCalls).toBe(1)
  expect(projectCalls).toBe(2)
})

test('표를 본 뒤 재조회가 실패하면 표를 남기고 위에 오류와 다시 시도를 보여 준다', async () => {
  let fail = false
  let permissionCalls = 0
  server.use(
    http.get(endpoint('/permissions'), (): HttpResponse<ContractError | UserAccess[]> => {
      permissionCalls += 1
      return fail ? contractError('UNAVAILABLE', 503) : HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])
    }),
  )
  const { input, client } = show()
  const main = await loadedMain()
  expect(await main.findByRole('rowheader', { name: secondAccess.email })).toBeVisible()
  fail = true
  void client.invalidateQueries({ queryKey: accessList(adminId).queryKey })
  const alert = await main.findByRole('alert')
  expect(alert).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  const table = main.getByRole('table', { name: '권한' })
  expect(table).toBeVisible()
  expect(within(table).getByRole('rowheader', { name: secondAccess.email })).toBeVisible()
  expect(alert.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(permissionCalls).toBe(2)

  fail = false
  await input.click(main.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(main.queryByRole('alert')).toBeNull())
  expect(
    within(main.getByRole('table', { name: '권한' })).getByRole('rowheader', { name: secondAccess.email }),
  ).toBeVisible()
})

test('계정 목록 조회가 FORBIDDEN이면 표와 다시 시도 없이 권한 안내만 보여 준다', async () => {
  server.use(http.get(endpoint('/permissions'), () => contractError('FORBIDDEN', 403)))
  show()
  const main = await loadedMain()
  const alert = await main.findByRole('alert')
  expect(main.getByRole('heading', { name: '권한', level: 1 })).toBeVisible()
  expect(within(alert).getByText('접근 권한이 없습니다.')).toBeVisible()
  expect(within(alert).getByText('접근이 필요하면 관리자에게 문의하세요.')).toBeVisible()
  expect(main.queryByRole('table')).toBeNull()
  expect(main.queryByRole('button', { name: '다시 시도' })).toBeNull()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).toBeNull()
})

test('표를 본 뒤 재조회가 FORBIDDEN이면 표와 편집 창을 치우고 권한 안내만 보여 준다', async () => {
  let forbidden = false
  server.use(
    http.get(endpoint('/permissions'), (): HttpResponse<ContractError | UserAccess[]> =>
      forbidden ? contractError('FORBIDDEN', 403) : HttpResponse.json<UserAccess[]>([selfAccess, secondAccess]),
    ),
  )
  const { input, client } = show()
  const main = await loadedMain()
  expect(await main.findByRole('rowheader', { name: secondAccess.email })).toBeVisible()
  await openMemberDialog(input, secondAccess.email)
  forbidden = true
  void client.invalidateQueries({ queryKey: accessList(adminId).queryKey })
  const alert = await main.findByRole('alert')
  expect(within(alert).getByText('접근 권한이 없습니다.')).toBeVisible()
  expect(main.queryByRole('table')).toBeNull()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).toBeNull()
})

test('관리자가 아닌 사용자가 권한 주소로 직접 들어오면 제목과 권한 안내만 보이고 목록을 요청하지 않는다', async () => {
  let permissionCalls = 0
  let projectCalls = 0
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(memberUser)),
    http.get(endpoint('/permissions'), () => {
      permissionCalls += 1
      return HttpResponse.json<UserAccess[]>([])
    }),
    http.get(endpoint('/projects'), () => {
      projectCalls += 1
      return HttpResponse.json<ProjectView[]>([])
    }),
  )
  show('/admin/permissions', { userId: memberUser.id })
  const main = await loadedMain()
  const alert = await main.findByRole('alert')
  expect(main.getByRole('heading', { name: '권한', level: 1 })).toBeVisible()
  expect(within(alert).getByText('접근 권한이 없습니다.')).toBeVisible()
  expect(within(alert).getByText('접근이 필요하면 관리자에게 문의하세요.')).toBeVisible()
  expect(main.queryByRole('table')).toBeNull()
  expect(main.queryByRole('button', { name: '다시 시도' })).toBeNull()
  expect(permissionCalls).toBe(0)
  expect(projectCalls).toBe(0)
})

test('자기 역할을 사용자로 바꾸면 세션을 다시 읽어 권한 안내로 바뀐다', async () => {
  let current: CurrentUser = fullAdmin
  let meCalls = 0
  const writes: { path: string; body: unknown }[] = []
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      return HttpResponse.json(current)
    }),
    http.put('*/api/v1/console/users/:accountId/role', async ({ request }) => {
      const body = (await request.json()) as { role: 'admin' | 'user' }
      writes.push({ path: new URL(request.url).pathname, body })
      current = memberUser
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, selfAccess.email)
  const initialMeCalls = meCalls
  await chooseRole(input, '사용자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  const alert = await screen.findByRole('alert')
  expect(within(alert).getByText('접근 권한이 없습니다.')).toBeVisible()
  expect(screen.getByRole('heading', { name: '권한', level: 1 })).toBeVisible()
  expect(screen.queryByRole('table')).toBeNull()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).toBeNull()
  expect(meCalls).toBeGreaterThan(initialMeCalls)
  expect(writes).toEqual([{ path: consolePath(`/users/${adminId}/role`), body: { role: 'user' } }])
})

test('창을 닫으면 누른 버튼으로 초점이 돌아가고 대상 계정이 사라지면 제목으로 돌아간다', async () => {
  let members = [selfAccess, secondAccess]
  server.use(http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>(members)))
  const { input, client } = show()
  const main = await loadedMain()
  const trigger = await screen.findByRole('button', { name: `${secondAccess.email} 권한 설정` })
  await input.click(trigger)
  const dialog = within(await screen.findByRole('dialog', { name: '권한 설정' }))
  await input.click(dialog.getByRole('button', { name: '닫기' }))
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).toBeNull()
  expect(trigger).toHaveFocus()

  await input.click(trigger)
  await screen.findByRole('dialog', { name: '권한 설정' })
  await input.keyboard('{Escape}')
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).toBeNull()
  expect(trigger).toHaveFocus()

  await input.click(trigger)
  await screen.findByRole('dialog', { name: '권한 설정' })
  members = [selfAccess]
  void client.invalidateQueries({ queryKey: accessList(adminId).queryKey })
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '권한 설정' })).toBeNull())
  expect(main.getByRole('heading', { name: '권한', level: 1 })).toHaveFocus()
})
