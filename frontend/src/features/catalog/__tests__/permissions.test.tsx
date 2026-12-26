import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { accessList, projectList } from '@/api/catalog'
import type { ContractError, CurrentUser, ProjectAssignments, ProjectView, UserAccess } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { clickTwiceBeforeRender } from '@/test/click-twice-before-render'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { forbidWrite, sessions } from '@/test/forbidden-write'
import { holdResponse } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'

const endpoint = (path: string) => `*/api/v1/console${path}`
const consolePath = (path: string) => `/api/v1/console${path}`
const accountIdFrom = (url: string) => new URL(url).pathname.split('/').at(-2) ?? ''

const adminId = 'a3cfa240-84e3-4990-83e6-e9fb4f89d528'
const secondId = '8cb48973-03fd-46ba-a072-37c76f67d5cb'
const thirdId = '5b58ff36-65d0-4ae2-98b1-a74f3e5d2e22'
const fourthId = '6f47fd18-4b27-4aa8-a4a4-93e2a8f9d111'
const projectAId = '11111111-1111-4111-8111-111111111111'
const projectBId = '22222222-2222-4222-8222-222222222222'
const projectCId = '33333333-3333-4333-8333-333333333333'
const removedProjectId = '99999999-9999-4999-8999-999999999999'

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
  inboxHandler,
  workloadHandler,
  environmentHandler,
  http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),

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
  expect(dialog.getByRole('button', { name: '역할 저장' })).toHaveAttribute('aria-disabled', 'true')
  expect(dialog.getByText('관리자 · 모든 프로젝트에 접근할 수 있습니다.')).toBeVisible()
  expect(dialog.queryByText('접근할 프로젝트')).toBeNull()
  expect(dialog.queryByRole('button', { name: '접근 범위 저장' })).toBeNull()
  expect(dialog.getByRole('button', { name: '닫기' })).toBeVisible()
})

test('사용자 대상 창은 변경이 없으면 접근 범위를 저장하지 않는다', async () => {
  const writeAccess = vi.fn(() => new HttpResponse(null, { status: 204 }))
  server.use(
    http.put(endpoint(`/users/${secondId}/projects`), writeAccess),
    http.get(endpoint('/permissions'), () =>
      HttpResponse.json<UserAccess[]>([selfAccess, { ...secondAccess, projectIds: [] }]),
    ),
    http.get(endpoint('/projects'), () => HttpResponse.json<ProjectView[]>([])),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  expect(dialog.getByText(secondAccess.email)).toBeVisible()
  expect(dialog.getByRole('combobox', { name: '역할' })).toHaveTextContent('사용자')
  expect(dialog.getByRole('group', { name: '접근할 프로젝트' })).toBeVisible()
  expect(dialog.getByText('프로젝트가 아직 없습니다.')).toBeVisible()
  const save = dialog.getByRole('button', { name: '접근 범위 저장' })
  save.focus()
  await input.keyboard('{Enter}')
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(writeAccess).not.toHaveBeenCalled()
})

test('두 번째 행에서 역할과 접근 범위를 따로 저장하면 그 계정 ID로만 한 번씩 요청한다', async () => {
  let members = [selfAccess, secondAccess]
  const writes: { path: string; body: unknown; tabUser: string | null }[] = []
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>(members)),
    http.put('*/api/v1/console/users/:accountId/role', async ({ request }) => {
      const accountId = accountIdFrom(request.url)
      const body = (await request.json()) as { role: 'admin' | 'user' }
      writes.push({ path: new URL(request.url).pathname, body, tabUser: request.headers.get('X-QA-User') })
      members = members.map((member) => (member.id === accountId ? { ...member, role: body.role } : member))
      return new HttpResponse(null, { status: 204 })
    }),
    http.put('*/api/v1/console/users/:accountId/projects', async ({ request }) => {
      const accountId = accountIdFrom(request.url)
      const body = (await request.json()) as ProjectAssignments
      writes.push({ path: new URL(request.url).pathname, body, tabUser: request.headers.get('X-QA-User') })
      members = members.map((member) => (member.id === accountId ? { ...member, projectIds: body.projectIds } : member))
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
      body: { projectIds: [projectAId, projectBId], expectedProjectIds: [projectAId] },
      tabUser: adminId,
    },
  ])

  await chooseRole(input, '관리자')
  expect(dialog.getByRole('button', { name: '역할 저장' })).toHaveAttribute('aria-disabled', 'false')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  expect(await dialog.findByText('역할을 저장했습니다.')).toBeVisible()
  await waitFor(() => expect(dialog.queryByText('접근할 프로젝트')).toBeNull())
  expect(writes).toEqual([
    {
      path: consolePath(`/users/${secondId}/projects`),
      body: { projectIds: [projectAId, projectBId], expectedProjectIds: [projectAId] },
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

test('역할 저장과 후속 조회에 답이 없어도 실패를 알리고 창을 닫을 수 있다', async ({ onTestFinished }) => {
  const writeStarted = holdResponse()
  const write = holdResponse()
  const readStarted = holdResponse()
  const read = holdResponse()
  const deadline = new AbortController()
  let reread = false
  server.use(
    http.get(endpoint('/permissions'), async () => {
      if (reread) {
        readStarted.release()
        await read.pending
      }
      return HttpResponse.json([selfAccess, secondAccess])
    }),
    http.put(endpoint(`/users/${secondId}/role`), async () => {
      reread = true
      writeStarted.release()
      await write.pending
      return contractError('UNAVAILABLE', 503)
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await chooseRole(input, '관리자')
  const timeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(deadline.signal)
  onTestFinished(() => {
    timeout.mockRestore()
    write.release()
    read.release()
  })
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  await writeStarted.pending
  deadline.abort(new DOMException('', 'TimeoutError'))
  await readStarted.pending

  expect(await dialog.findByRole('alert')).toBeVisible()
  expect(dialog.getByRole('button', { name: '닫기' })).toBeEnabled()
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '권한 설정' })).not.toBeInTheDocument())
})

test('늦게 읽은 접근 범위가 보낸 값과 같으면 새 선택과 초점을 지키며 저장 성공으로 바꾼다', async () => {
  const read = holdResponse()
  let member = { ...secondAccess, projectIds: [projectBId] }
  let reread = false
  server.use(
    http.get(endpoint('/permissions'), async () => {
      if (reread) await read.pending
      return HttpResponse.json([selfAccess, member])
    }),
    http.put(endpoint(`/users/${secondId}/projects`), async ({ request }) => {
      const { projectIds } = (await request.json()) as ProjectAssignments
      member = { ...member, projectIds: [...projectIds].reverse() }
      reread = true
      return contractError('UNAVAILABLE', 503)
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  const projectA = dialog.getByRole('checkbox', { name: '프로젝트 A' })
  await input.click(projectA)
  const save = dialog.getByRole('button', { name: '접근 범위 저장' })
  try {
    await input.click(save)
    expect(await dialog.findByRole('alert')).toBeVisible()
    expect(save).toHaveFocus()
    // 처음 보낸 값과 달리 체크를 다시 뺀다. 목록을 읽기 전 화면의 기준과 같은 값이다.
    await input.click(projectA)
    expect(projectA).not.toBeChecked()
  } finally {
    read.release()
  }
  expect(await dialog.findByRole('status')).toHaveTextContent('프로젝트 접근 범위를 저장했습니다.')
  expect(dialog.queryByRole('alert')).not.toBeInTheDocument()
  expect(projectA).not.toBeChecked()
  expect(projectA).toHaveFocus()
  expect(save).toHaveAttribute('aria-disabled', 'false')
})

test('저장 실패를 확인한 뒤 되돌린 체크는 다른 관리자가 뺀 프로젝트를 복구하지 않는다', async () => {
  let member = secondAccess
  const writes: ProjectAssignments[] = []
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json([selfAccess, member])),
    http.put(endpoint(`/users/${secondId}/projects`), async ({ request }) => {
      writes.push((await request.json()) as ProjectAssignments)
      if (writes.length === 1) return contractError('UNAVAILABLE', 503)
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input, client } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  const projectA = dialog.getByRole('checkbox', { name: '프로젝트 A' })
  const save = dialog.getByRole('button', { name: '접근 범위 저장' })
  await input.click(projectA)
  await input.click(save)
  expect(await dialog.findByRole('alert')).toBeVisible()
  const queryKey = accessList(adminId).queryKey
  await waitFor(() => expect(client.isFetching({ queryKey })).toBe(0))
  await input.click(projectA)

  member = { ...member, projectIds: [] }
  await act(() => client.refetchQueries({ queryKey }))
  await waitFor(() => expect(projectA).not.toBeChecked())
  expect(dialog.queryByRole('status')).toBeNull()
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 C' }))
  await input.click(save)
  expect(await dialog.findByRole('status')).toBeVisible()
  expect(writes).toEqual([
    { projectIds: [], expectedProjectIds: [projectAId] },
    { projectIds: [projectCId], expectedProjectIds: [] },
  ])
})

test('늦게 반영된 역할과 접근 범위는 실패 안내만 지우고 다른 관리자가 되돌린 값을 덮지 않는다', async () => {
  let member = secondAccess
  const writes: unknown[] = []
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json([selfAccess, member])),
    http.put(endpoint(`/users/${secondId}/:field`), async ({ request }) => {
      writes.push(await request.json())
      return contractError('UNAVAILABLE', 503)
    }),
  )
  const { input, client } = show()
  const dialog = await openMemberDialog(input, member.email)
  const role = dialog.getByRole('combobox', { name: '역할' })
  const saveRole = dialog.getByRole('button', { name: '역할 저장' })
  const saveAccess = dialog.getByRole('button', { name: '접근 범위 저장' })
  const queryKey = accessList(adminId).queryKey
  await chooseRole(input, '관리자')
  await input.click(saveRole)
  expect(await dialog.findByRole('alert')).toBeVisible()
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 A' }))
  await input.click(saveAccess)
  await waitFor(() => expect(dialog.getAllByRole('alert')).toHaveLength(2))
  await waitFor(() => expect(client.isFetching({ queryKey })).toBe(0))

  member = { ...member, projectIds: [] }
  await act(() => client.refetchQueries({ queryKey }))
  await waitFor(() => expect(saveAccess).toHaveAttribute('aria-disabled', 'true'))
  expect(dialog.getAllByRole('alert')).toHaveLength(1)
  expect(dialog.queryByRole('status')).toBeNull()

  member = { ...member, role: 'admin' }
  await act(() => client.refetchQueries({ queryKey }))
  expect(await dialog.findByText('관리자 · 모든 프로젝트에 접근할 수 있습니다.')).toBeVisible()
  expect(dialog.queryByRole('alert')).toBeNull()
  expect(dialog.queryByRole('status')).toBeNull()

  member = secondAccess
  await act(() => client.refetchQueries({ queryKey }))
  expect(await dialog.findByRole('checkbox', { name: '프로젝트 A' })).toBeChecked()
  expect(role).toHaveTextContent('사용자')
  expect(saveRole).toHaveAttribute('aria-disabled', 'true')
  const restoredSave = dialog.getByRole('button', { name: '접근 범위 저장' })
  expect(restoredSave).toHaveAttribute('aria-disabled', 'true')
  await input.click(saveRole)
  await input.click(restoredSave)
  expect(writes).toEqual([{ role: 'admin' }, { projectIds: [], expectedProjectIds: [projectAId] }])
})

test('접근 범위를 저장해도 앞선 역할 저장을 확인하고 사라진 버튼의 초점을 역할 저장으로 옮긴다', async () => {
  let roleSent = false
  let accessSaved = false
  server.use(
    http.get(endpoint('/permissions'), (): HttpResponse<ContractError | UserAccess[]> => {
      if (!roleSent) return HttpResponse.json([selfAccess, secondAccess])
      if (!accessSaved) return contractError('UNAVAILABLE', 503)
      return HttpResponse.json<UserAccess[]>([selfAccess, { ...secondAccess, role: 'admin', projectIds: [] }])
    }),
    http.put(endpoint(`/users/${secondId}/role`), () => {
      roleSent = true
      return contractError('UNAVAILABLE', 503)
    }),
    http.put(endpoint(`/users/${secondId}/projects`), () => {
      accessSaved = true
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await chooseRole(input, '관리자')
  const saveRole = dialog.getByRole('button', { name: '역할 저장' })
  await input.click(saveRole)
  expect(await dialog.findByRole('alert')).toBeVisible()
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 A' }))
  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  expect(await dialog.findByText('관리자 · 모든 프로젝트에 접근할 수 있습니다.')).toBeVisible()
  expect(dialog.getByText('역할을 저장했습니다.')).toBeVisible()
  expect(dialog.queryByRole('alert')).toBeNull()
  expect(saveRole).toHaveFocus()
})

test('역할 저장이 성공한 뒤 목록 재조회가 실패해도 표와 창에 새 역할이 보이고 역할 선택이 풀려 있다', async () => {
  let members = [selfAccess, secondAccess]
  let listCalls = 0
  let roleWrites = 0
  server.use(
    http.get(endpoint('/permissions'), (): HttpResponse<ContractError | UserAccess[]> => {
      listCalls += 1
      return listCalls === 1 ? HttpResponse.json<UserAccess[]>(members) : contractError('UNAVAILABLE', 503)
    }),
    http.put('*/api/v1/console/users/:accountId/role', async ({ request }) => {
      const accountId = accountIdFrom(request.url)
      const body = (await request.json()) as { role: 'admin' | 'user' }
      roleWrites += 1
      members = members.map((member) => (member.id === accountId ? { ...member, role: body.role } : member))
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  const main = await loadedMain()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await chooseRole(input, '관리자')
  const save = dialog.getByRole('button', { name: '역할 저장' })
  clickTwiceBeforeRender(save)
  expect(await dialog.findByText('역할을 저장했습니다.')).toBeVisible()
  expect(roleWrites).toBe(1)
  await waitFor(() => expect(listCalls).toBe(2))
  expect(await main.findByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()
  const roleSelect = dialog.getByRole('combobox', { name: '역할' })
  expect(roleSelect).toBeEnabled()
  expect(roleSelect).toHaveTextContent('관리자')
  expect(dialog.getByRole('button', { name: '역할 저장' })).toHaveAttribute('aria-disabled', 'true')
  const row = within(main.getByRole('table', { name: '권한', hidden: true }))
    .getByRole('rowheader', { name: secondAccess.email, hidden: true })
    .closest('tr')
  expect(row).not.toBeNull()
  expect(within(row!).getAllByRole('cell', { hidden: true })[0]).toHaveTextContent('관리자')
})

test('창을 연 채 재조회로 접근 범위가 바뀌면 최신 목록에 내 변경을 얹어 저장한다', async () => {
  let members = [
    selfAccess,
    access({
      id: secondId,
      email: 'second@example.org',
      projectIds: [projectAId],
    }),
  ]
  const writes: unknown[] = []
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>(members)),
    http.put('*/api/v1/console/users/:accountId/projects', async ({ request }) => {
      const accountId = accountIdFrom(request.url)
      const body = (await request.json()) as ProjectAssignments
      writes.push({ path: new URL(request.url).pathname, body })
      members = members.map((member) => (member.id === accountId ? { ...member, projectIds: body.projectIds } : member))
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input, client } = show()
  await loadedMain()
  const dialog = await openMemberDialog(input, secondAccess.email)
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).toBeChecked()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).not.toBeChecked()

  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 C' }))
  members = [
    selfAccess,
    access({
      id: secondId,
      email: 'second@example.org',
      projectIds: [projectBId],
    }),
  ]
  void client.invalidateQueries({ queryKey: accessList(adminId).queryKey })
  await waitFor(() => expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).toBeChecked())
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).not.toBeChecked()

  await input.click(dialog.getByText('프로젝트 B'))
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).not.toBeChecked()
  await input.click(dialog.getByText('프로젝트 B'))
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).toBeChecked()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 C' })).toBeChecked()
  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
  expect(writes).toEqual([
    {
      path: consolePath(`/users/${secondId}/projects`),
      body: { projectIds: [projectBId, projectCId], expectedProjectIds: [projectBId] },
    },
  ])
})

test('접근 범위 저장을 붙잡아 둔 동안 역할, 두 저장 버튼, 닫기, Esc가 잠기고 실패하면 오류가 보인다', async () => {
  const members = [selfAccess, secondAccess]
  const gate = holdResponse()
  let started!: () => void
  const requestStarted = new Promise<void>((resolve) => {
    started = resolve
  })
  let writes = 0
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>(members)),
    http.put('*/api/v1/console/users/:accountId/projects', async ({ request }) => {
      writes += 1
      await request.json()
      started()
      await gate.pending
      return contractError('UNAVAILABLE', 503)
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await chooseRole(input, '관리자')
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  const saveRole = dialog.getByRole('button', { name: '역할 저장' })
  const saveAccess = dialog.getByRole('button', { name: '접근 범위 저장' })
  const close = dialog.getByRole('button', { name: '닫기' })
  expect(saveRole).toHaveAttribute('aria-disabled', 'false')
  expect(saveAccess).toHaveAttribute('aria-disabled', 'false')

  clickTwiceBeforeRender(saveAccess)
  await requestStarted
  expect(writes).toBe(1)
  expect(dialog.getByRole('combobox', { name: '역할' })).toBeDisabled()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).toBeDisabled()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).toBeDisabled()
  expect(saveRole).toHaveAttribute('aria-disabled', 'true')
  expect(saveAccess).toHaveAttribute('aria-disabled', 'true')
  expect(close).toBeDisabled()
  await input.keyboard('{Escape}')
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()

  gate.release()
  expect(await dialog.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()
  expect(dialog.getByRole('combobox', { name: '역할' })).toBeEnabled()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 A' })).toBeEnabled()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).toBeEnabled()
  expect(saveRole).toHaveAttribute('aria-disabled', 'false')
  expect(saveAccess).toHaveAttribute('aria-disabled', 'false')
  expect(close).toBeEnabled()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).toBeChecked()
})

test('역할 저장이 실패해도 고른 값과 창을 남기고 다시 저장할 수 있다', async () => {
  let member = secondAccess
  const bodies: unknown[] = []
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>([selfAccess, member])),
    http.put('*/api/v1/console/users/:accountId/role', async ({ request }) => {
      const accountId = accountIdFrom(request.url)
      const body = (await request.json()) as { role: 'admin' | 'user' }
      bodies.push({ accountId, body })
      if (bodies.length === 1) return contractError('UNAVAILABLE', 503)
      member = member.id === accountId ? { ...member, role: body.role } : member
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
  expect(dialog.getByRole('button', { name: '역할 저장' })).toHaveAttribute('aria-disabled', 'false')

  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  expect(await dialog.findByText('역할을 저장했습니다.')).toBeVisible()
  expect(bodies).toEqual([
    { accountId: secondId, body: { role: 'admin' } },
    { accountId: secondId, body: { role: 'admin' } },
  ])
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()
})

test.each([
  { title: '저장 결과가 반영되지 않았을 때', latest: [projectAId], retry: [projectBId] },
  { title: '다른 권한도 함께 생겼을 때', latest: [projectBId, projectCId], retry: [projectBId, projectCId] },
])('접근 범위 저장이 실패한 뒤 $title 창을 남기고 다시 저장할 수 있다', async ({ latest, retry }) => {
  let member = secondAccess
  const bodies: unknown[] = []
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>([selfAccess, member])),
    http.put('*/api/v1/console/users/:accountId/projects', async ({ request }) => {
      const accountId = accountIdFrom(request.url)
      const body = (await request.json()) as ProjectAssignments
      bodies.push({ accountId, body })
      if (bodies.length === 1) {
        member = { ...member, projectIds: latest }
        return contractError('UNAVAILABLE', 503)
      }
      member = member.id === accountId ? { ...member, projectIds: body.projectIds } : member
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
  expect(dialog.getByRole('button', { name: '접근 범위 저장' })).toHaveAttribute('aria-disabled', 'false')

  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
  expect(bodies).toEqual([
    { accountId: secondId, body: { projectIds: [projectBId], expectedProjectIds: [projectAId] } },
    { accountId: secondId, body: { projectIds: retry, expectedProjectIds: latest } },
  ])
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()
})

test('값을 바꾸면 그 구역의 앞선 성공·오류 문구만 사라지고 다른 구역 문구는 남는다', async () => {
  let member = secondAccess
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>([selfAccess, member])),
    http.put('*/api/v1/console/users/:accountId/projects', async ({ request }) => {
      const accountId = accountIdFrom(request.url)
      const body = (await request.json()) as ProjectAssignments
      if (member.id === accountId) member = { ...member, projectIds: body.projectIds }
      return new HttpResponse(null, { status: 204 })
    }),
    http.put('*/api/v1/console/users/:accountId/role', () => contractError('LAST_ADMIN_REQUIRED', 409)),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()

  await chooseRole(input, '관리자')
  expect(dialog.getByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
  expect(dialog.queryByRole('alert')).toBeNull()
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  expect(await dialog.findByRole('alert')).toHaveTextContent('활성 관리자가 한 명 이상 있어야 합니다.')
  expect(dialog.getByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()

  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 A' }))
  expect(dialog.queryByText('프로젝트 접근 범위를 저장했습니다.')).toBeNull()
  expect(dialog.getByRole('alert')).toHaveTextContent('활성 관리자가 한 명 이상 있어야 합니다.')
  await chooseRole(input, '사용자')
  expect(dialog.queryByRole('alert')).toBeNull()
})

test('창을 닫았다 다시 열거나 다른 계정을 열면 저장된 값에서 시작한다', async () => {
  const thirdAccess = access({ id: thirdId, email: 'third@example.org', projectIds: [projectBId] })
  let members = [selfAccess, secondAccess, thirdAccess]
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>(members)),
    http.put('*/api/v1/console/users/:accountId/projects', async ({ request }) => {
      const accountId = accountIdFrom(request.url)
      const body = (await request.json()) as ProjectAssignments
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

test('표가 남은 채 다시 시도를 누르면 끝날 때까지 잠기고 요청은 한 번만 늘어난다', async () => {
  let phase: 'initial' | 'fail' | 'hold' | 'success' = 'initial'
  let permissionCalls = 0
  const gate = holdResponse()
  let started!: () => void
  const requestStarted = new Promise<void>((resolve) => {
    started = resolve
  })
  server.use(
    http.get(endpoint('/permissions'), async (): Promise<HttpResponse<ContractError | UserAccess[]>> => {
      permissionCalls += 1
      if (phase === 'initial') return HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])
      if (phase === 'fail') return contractError('UNAVAILABLE', 503)
      if (phase === 'hold') {
        started()
        await gate.pending
        return contractError('UNAVAILABLE', 503)
      }
      return HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])
    }),
  )
  const { input, client } = show()
  const main = await loadedMain()
  expect(await main.findByRole('rowheader', { name: secondAccess.email })).toBeVisible()
  phase = 'fail'
  void client.invalidateQueries({ queryKey: accessList(adminId).queryKey })
  expect(await main.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  const retry = main.getByRole('button', { name: '다시 시도' })
  expect(permissionCalls).toBe(2)

  phase = 'hold'
  retry.focus()
  await input.click(retry)
  await requestStarted
  expect(retry).toHaveFocus()
  expect(retry).toHaveAttribute('aria-disabled', 'true')
  await input.click(retry)
  expect(permissionCalls).toBe(3)
  expect(main.getByRole('rowheader', { name: secondAccess.email })).toBeVisible()
  expect(main.getByRole('table', { name: '권한' })).toBeVisible()

  act(() => {
    gate.release()
  })
  expect(await main.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  phase = 'success'
  await input.click(main.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(main.queryByRole('alert')).toBeNull())
  expect(permissionCalls).toBe(4)
  expect(main.getByRole('table', { name: '권한' })).toBeVisible()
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

test('저장이 FORBIDDEN이면 오류를 보이고 계정 목록을 다시 읽는다', async () => {
  let listCalls = 0
  server.use(
    http.get(endpoint('/permissions'), () => {
      listCalls += 1
      return HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])
    }),
    http.put('*/api/v1/console/users/:accountId/role', () => contractError('FORBIDDEN', 403)),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await chooseRole(input, '관리자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  expect(await dialog.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  await waitFor(() => expect(listCalls).toBe(2))
  expect(screen.getByRole('dialog', { name: '권한 설정' })).toBeVisible()
  expect(dialog.getByRole('combobox', { name: '역할' })).toBeEnabled()
})

test('저장이 FORBIDDEN이고 계정 목록도 거절되면 권한 안내로 바뀐다', async () => {
  let listCalls = 0
  server.use(
    http.get(endpoint('/permissions'), (): HttpResponse<ContractError | UserAccess[]> => {
      listCalls += 1
      return listCalls === 1
        ? HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])
        : contractError('FORBIDDEN', 403)
    }),
    http.put('*/api/v1/console/users/:accountId/projects', () => contractError('FORBIDDEN', 403)),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  expect(await screen.findByText('접근 권한이 없습니다.')).toBeVisible()
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '권한 설정' })).toBeNull())
  expect(screen.queryByRole('table')).toBeNull()
  expect(listCalls).toBe(2)
})

test('저장이 SESSION_EXPIRED면 로그인 화면으로 돌아간다', async () => {
  let expired = false
  server.use(
    http.get(endpoint('/me'), () => (expired ? contractError('SESSION_EXPIRED', 401) : HttpResponse.json(fullAdmin))),
    http.put('*/api/v1/console/users/:accountId/role', () => {
      expired = true
      return contractError('SESSION_EXPIRED', 401)
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await chooseRole(input, '관리자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).toBeNull()
  expect(screen.queryByRole('table')).toBeNull()
})

test('저장이 LAST_ADMIN_REQUIRED로 거절된 뒤 역할을 되돌리면 오류가 사라진다', async () => {
  server.use(http.put('*/api/v1/console/users/:accountId/role', () => contractError('LAST_ADMIN_REQUIRED', 409)))
  const { input } = show()
  const dialog = await openMemberDialog(input, selfAccess.email)
  await chooseRole(input, '사용자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  expect(await dialog.findByRole('alert')).toHaveTextContent('활성 관리자가 한 명 이상 있어야 합니다.')
  await chooseRole(input, '관리자')
  expect(dialog.queryByRole('alert')).toBeNull()
  expect(dialog.getByRole('combobox', { name: '역할' })).toHaveTextContent('관리자')
  expect(dialog.getByRole('button', { name: '역할 저장' })).toHaveAttribute('aria-disabled', 'true')
})

test('저장 중과 저장 뒤에도 누른 저장 버튼에 초점이 남는다', async () => {
  let member = secondAccess
  const gate = holdResponse()
  let started!: () => void
  const requestStarted = new Promise<void>((resolve) => {
    started = resolve
  })
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json<UserAccess[]>([selfAccess, member])),
    http.put('*/api/v1/console/users/:accountId/projects', async ({ request }) => {
      const accountId = accountIdFrom(request.url)
      const body = (await request.json()) as ProjectAssignments
      started()
      await gate.pending
      if (member.id === accountId) member = { ...member, projectIds: body.projectIds }
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  const save = dialog.getByRole('button', { name: '접근 범위 저장' })
  await input.click(save)
  await requestStarted
  const dialogElement = screen.getByRole('dialog', { name: '권한 설정' })
  expect(save).toHaveFocus()
  expect(dialogElement).toContainElement(document.activeElement as HTMLElement)
  expect(save).toHaveAttribute('aria-disabled', 'true')
  act(() => {
    gate.release()
  })
  expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
  expect(save).toHaveFocus()
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(dialogElement).toContainElement(document.activeElement as HTMLElement)
})

test('관리자가 아닌 사용자가 권한 주소로 직접 들어오면 권한 안내만 보이고 계정 목록을 요청하지 않으며 전환기에 현재 프로젝트를 보여 준다', async () => {
  const projectA = projects[0]
  if (!projectA) throw new Error('프로젝트를 찾지 못했습니다.')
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
      return HttpResponse.json<ProjectView[]>([projectA])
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
  expect(projectCalls).toBe(1)
  expect(await screen.findByRole('button', { name: `${projectA.name} · 프로젝트 선택` })).toBeVisible()
})

test.each(['성공', '응답 유실'])('자기 역할을 낮추면 세션과 메뉴를 갱신한다 · %s', async (result) => {
  const initialProject = projects[0]
  const remainingProject = projects[1]
  if (!initialProject || !remainingProject) throw new Error('프로젝트를 찾지 못했습니다.')
  let current: CurrentUser = fullAdmin
  let members = [selfAccess, secondAccess]
  let visibleProjects = projects
  let meCalls = 0
  let projectCalls = 0
  const writes: { path: string; body: unknown }[] = []
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      return HttpResponse.json(current)
    }),
    http.get(endpoint('/permissions'), (): HttpResponse<ContractError | UserAccess[]> =>
      current.isAdmin ? HttpResponse.json<UserAccess[]>(members) : contractError('FORBIDDEN', 403),
    ),
    http.get(endpoint('/projects'), () => {
      projectCalls += 1
      return HttpResponse.json<ProjectView[]>(visibleProjects)
    }),
    http.put('*/api/v1/console/users/:accountId/role', async ({ request }) => {
      const accountId = accountIdFrom(request.url)
      const body = (await request.json()) as { role: 'admin' | 'user' }
      writes.push({ path: new URL(request.url).pathname, body })
      members = members.map((member) => (member.id === accountId ? { ...member, role: body.role } : member))
      if (accountId === adminId && body.role === 'user') {
        current = {
          ...fullAdmin,
          role: 'user',
          isAdmin: false,
          allProjectsAccess: false,
          adminCounts: null,
        }
        visibleProjects = [remainingProject]
      }
      if (result === '응답 유실') return contractError('UNAVAILABLE', 503)
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  const initialHeading = await screen.findByRole('heading', { name: '권한', level: 1 })
  expect(await screen.findByRole('button', { name: `${initialProject.name} · 프로젝트 선택` })).toBeVisible()
  const projectCallsBefore = projectCalls
  const sidebar = within(screen.getByRole('navigation', { name: '사이드바' }))
  expect(sidebar.getByRole('link', { name: '권한' })).toBeVisible()
  const dialog = await openMemberDialog(input, selfAccess.email)
  const initialMeCalls = meCalls
  await chooseRole(input, '사용자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  await waitFor(() => expect(sidebar.queryByRole('link', { name: '권한' })).toBeNull())
  const alert = await screen.findByRole('alert')
  expect(within(alert).getByText('접근 권한이 없습니다.')).toBeVisible()
  const heading = screen.getByRole('heading', { name: '권한', level: 1 })
  expect(heading).toBe(initialHeading)
  expect(heading).toBeVisible()
  await waitFor(() => expect(heading).toHaveFocus())
  expect(screen.queryByRole('table')).toBeNull()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).toBeNull()
  expect(meCalls).toBeGreaterThan(initialMeCalls)
  await waitFor(() => expect(projectCalls).toBeGreaterThan(projectCallsBefore))
  expect(await screen.findByRole('button', { name: `${remainingProject.name} · 프로젝트 선택` })).toBeVisible()
  expect(screen.queryByRole('button', { name: `${initialProject.name} · 프로젝트 선택` })).toBeNull()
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

test('기본 QueryClient에서 첫 FORBIDDEN 응답 뒤 바로 권한 안내가 보이고 요청은 한 번이다', async () => {
  let permissionCalls = 0
  server.use(
    http.get(endpoint('/permissions'), () => {
      permissionCalls += 1
      return contractError('FORBIDDEN', 403)
    }),
  )
  show('/admin/permissions', { client: new QueryClient() })
  const main = await loadedMain()
  await waitFor(() => expect(main.getByRole('alert')).toHaveTextContent('접근 권한이 없습니다.'), { timeout: 500 })
  expect(permissionCalls).toBe(1)
  expect(main.queryByRole('table')).toBeNull()
})

test.each([
  { label: '계정 목록', path: '/permissions', queryKey: accessList(adminId).queryKey },
  { label: '프로젝트 목록', path: '/projects', queryKey: projectList(adminId).queryKey },
])('$label 조회가 403 뒤 503이어도 표와 열린 창을 숨기고 성공하면 표를 다시 보여 준다', async ({ path, queryKey }) => {
  let phase: 'initial' | 'denied' | 'unavailable' | 'restored' = 'initial'
  server.use(
    http.get(endpoint(path), () => {
      if (phase === 'denied') return contractError('FORBIDDEN', 403)
      if (phase === 'unavailable') return contractError('UNAVAILABLE', 503)
      return HttpResponse.json(path === '/permissions' ? [selfAccess, secondAccess] : projects)
    }),
  )
  const { input, client } = show()
  const main = await loadedMain()
  expect(await screen.findByRole('table')).toBeVisible()
  const dialog = await openMemberDialog(input, secondAccess.email)
  expect(await dialog.findByText(secondAccess.email)).toBeVisible()

  phase = 'denied'
  void client.invalidateQueries({ queryKey })
  await waitFor(() => expect(main.getByRole('alert')).toHaveTextContent('접근 권한이 없습니다.'))
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).not.toBeInTheDocument()

  phase = 'unavailable'
  void client.invalidateQueries({ queryKey })
  await waitFor(() => expect(main.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.'))
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).not.toBeInTheDocument()

  phase = 'restored'
  await input.click(main.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('table')).toBeVisible()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).not.toBeInTheDocument()
})

test('권한 역할 저장 중 403으로 숨겨진 뒤 저장이 성공하고 다음 조회가 503이어도 표와 창을 보이지 않는다', async () => {
  const putStarted = holdResponse()
  const putHeld = holdResponse()
  const nextStarted = holdResponse()
  const nextHeld = holdResponse()
  let phase: 'initial' | 'denied' | 'unavailable' | 'restored' = 'initial'
  server.use(
    http.get(endpoint('/permissions'), async (): Promise<HttpResponse<ContractError | UserAccess[]>> => {
      if (phase === 'initial') return HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])
      if (phase === 'denied') return contractError('FORBIDDEN', 403)
      if (phase === 'unavailable') {
        nextStarted.release()
        await nextHeld.pending
        return contractError('UNAVAILABLE', 503)
      }
      return HttpResponse.json<UserAccess[]>([selfAccess, { ...secondAccess, role: 'admin' }])
    }),
    http.put(endpoint(`/users/${secondId}/role`), async () => {
      putStarted.release()
      await putHeld.pending
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input, client } = show()
  const main = await loadedMain()
  expect(await screen.findByRole('table')).toBeVisible()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await chooseRole(input, '관리자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  await putStarted.pending
  phase = 'denied'
  void client.invalidateQueries({ queryKey: accessList(adminId).queryKey })
  expect(await main.findByRole('alert')).toHaveTextContent('접근 권한이 없습니다.')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).not.toBeInTheDocument()

  phase = 'unavailable'
  putHeld.release()
  await nextStarted.pending
  expect(await screen.findByRole('status')).toHaveTextContent('권한을 불러오는 중')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).not.toBeInTheDocument()

  nextHeld.release()
  await waitFor(() => expect(main.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.'))
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog', { name: '권한 설정' })).not.toBeInTheDocument()

  phase = 'restored'
  await input.click(main.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('table')).toBeVisible()
})

test('권한 역할 저장 중 403 뒤 저장 성공과 같은 데이터 조회 성공으로 거절이 풀리면 표를 보여 준다', async () => {
  const putStarted = holdResponse()
  const putHeld = holdResponse()
  const nextStarted = holdResponse()
  const nextHeld = holdResponse()
  let phase: 'initial' | 'denied' | 'sameSuccess' = 'initial'
  const savedList = [selfAccess, { ...secondAccess, role: 'admin' as const }]
  server.use(
    http.get(endpoint('/permissions'), async (): Promise<HttpResponse<ContractError | UserAccess[]>> => {
      if (phase === 'initial') return HttpResponse.json<UserAccess[]>([selfAccess, secondAccess])
      if (phase === 'denied') return contractError('FORBIDDEN', 403)
      nextStarted.release()
      await nextHeld.pending
      return HttpResponse.json<UserAccess[]>(savedList)
    }),
    http.put(endpoint(`/users/${secondId}/role`), async () => {
      putStarted.release()
      await putHeld.pending
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input, client } = show()
  const main = await loadedMain()
  expect(await screen.findByRole('table')).toBeVisible()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await chooseRole(input, '관리자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  await putStarted.pending
  phase = 'denied'
  void client.invalidateQueries({ queryKey: accessList(adminId).queryKey })
  expect(await main.findByRole('alert')).toHaveTextContent('접근 권한이 없습니다.')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()

  phase = 'sameSuccess'
  putHeld.release()
  await nextStarted.pending
  expect(await screen.findByRole('status')).toHaveTextContent('권한을 불러오는 중')
  expect(
    client.getQueryData<UserAccess[]>(accessList(adminId).queryKey)?.find((item) => item.id === secondId)?.role,
  ).toBe('admin')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  nextHeld.release()
  expect(await screen.findByRole('table')).toBeVisible()
  expect(screen.queryByRole('status')).not.toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('대체 담당자가 필요하면 변경한 선택만 유지하고 앞선 저장 확인 전에 되돌린 체크는 버린다', async () => {
  let member = secondAccess
  let attempts = 0
  server.use(
    http.get(endpoint('/permissions'), (): HttpResponse<ContractError | UserAccess[]> =>
      attempts === 1 ? contractError('UNAVAILABLE', 503) : HttpResponse.json([selfAccess, member]),
    ),
    http.put(endpoint(`/users/${secondId}/projects`), () => {
      attempts += 1
      return attempts === 1 ? contractError('UNAVAILABLE', 503) : contractError('ROUND_ASSIGNEE_REQUIRED', 409)
    }),
  )
  const { input, client } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  const projectA = dialog.getByRole('checkbox', { name: '프로젝트 A' })
  const projectB = dialog.getByRole('checkbox', { name: '프로젝트 B' })
  const save = dialog.getByRole('button', { name: '접근 범위 저장' })
  await input.click(projectA)
  await input.click(save)
  expect(await dialog.findByRole('alert')).toBeVisible()
  await input.click(projectA)
  await input.click(projectB)
  await input.click(save)
  expect(await dialog.findByRole('alert')).toHaveTextContent(/대체 담당자를 먼저 지정/)
  expect(projectB).toBeChecked()

  member = { ...member, projectIds: [] }
  await act(() => client.refetchQueries({ queryKey: accessList(adminId).queryKey }))
  await waitFor(() => expect(projectA).not.toBeChecked())
  expect(projectB).toBeChecked()
})

test.each([
  {
    change: '부여',
    initial: [projectAId],
    latest: [projectAId, projectBId],
    saved: [projectAId, projectBId, projectCId],
  },
  { change: '회수', initial: [projectAId, projectBId], latest: [projectAId], saved: [projectAId, projectCId] },
  {
    change: '동일하게 변경',
    initial: [projectAId],
    latest: [projectAId, projectCId],
    saved: [projectAId, projectCId],
  },
])(
  '다른 관리자의 접근 $change 뒤 409를 받으면 최신 목록에 내 변경을 얹고 다시 눌러야 저장한다',
  async ({ initial, latest, saved }) => {
    let member = { ...secondAccess, projectIds: initial }
    const writes: ProjectAssignments[] = []
    server.use(
      http.get(endpoint('/permissions'), () => HttpResponse.json([selfAccess, member])),
      http.put(endpoint(`/users/${secondId}/projects`), async ({ request }) => {
        expect(request.headers.get('X-QA-User')).toBe(adminId)
        const body = (await request.json()) as ProjectAssignments
        writes.push(body)
        if (writes.length === 1) return contractError('STALE_REVISION', 409)
        member = { ...member, projectIds: body.projectIds }
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { input } = show()
    const dialog = await openMemberDialog(input, secondAccess.email)
    const other = dialog.getByRole('checkbox', { name: '프로젝트 B' })
    const mine = dialog.getByRole('checkbox', { name: '프로젝트 C' })
    const save = dialog.getByRole('button', { name: '접근 범위 저장' })
    await input.click(mine)
    member = { ...member, projectIds: latest }
    await input.click(save)

    expect(await dialog.findByRole('alert')).toHaveTextContent(
      '다른 관리자가 먼저 바꿔서 저장하지 않았습니다. 체크를 확인하고 다시 저장하세요.',
    )
    await waitFor(() => expect(save).toHaveAttribute('aria-disabled', 'false'))
    expect(other).toHaveAttribute('aria-checked', String(latest.includes(projectBId)))
    expect(mine).toBeChecked()
    expect(writes).toEqual([{ expectedProjectIds: initial, projectIds: [...initial, projectCId] }])

    await input.click(save)
    expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
    expect(writes).toHaveLength(2)
    expect(writes[1]).toEqual({ expectedProjectIds: latest, projectIds: saved })
    expect(member.projectIds).toEqual(saved)
  },
)

test.each(['409', '권한 목록만 갱신'] as const)(
  '%s 뒤 새 프로젝트 권한이 체크 목록에 보인 다음 다시 눌러야 저장한다',
  async (source) => {
    const newProject: ProjectView = { id: removedProjectId, key: 'PN', name: '새 프로젝트 N', tcCount: 0 }
    let member = secondAccess
    let available = projects
    const writes: ProjectAssignments[] = []
    const projectReadStarted = holdResponse()
    const projectRead = holdResponse()
    server.use(
      http.get(endpoint('/permissions'), () => HttpResponse.json([selfAccess, member])),
      http.get(endpoint('/projects'), async () => {
        if (available.includes(newProject)) {
          projectReadStarted.release()
          await projectRead.pending
        }
        return HttpResponse.json(available)
      }),
      http.put(endpoint(`/users/${secondId}/projects`), async ({ request }) => {
        expect(request.headers.get('X-QA-User')).toBe(adminId)
        const body = (await request.json()) as ProjectAssignments
        writes.push(body)
        if (!body.expectedProjectIds.includes(newProject.id)) return contractError('STALE_REVISION', 409)
        member = { ...member, projectIds: body.projectIds }
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { input, client } = show()
    const dialog = await openMemberDialog(input, secondAccess.email)
    const mine = dialog.getByRole('checkbox', { name: '프로젝트 C' })
    const save = dialog.getByRole('button', { name: '접근 범위 저장' })
    await input.click(mine)

    available = [...projects, newProject]
    member = { ...member, projectIds: [projectAId, newProject.id] }
    if (source !== '409') {
      await act(() => client.refetchQueries({ queryKey: accessList(adminId).queryKey }))
    }
    try {
      await input.click(save)
      await projectReadStarted.pending
      expect(save).toHaveAttribute('aria-disabled', 'true')
      expect(dialog.queryByRole('checkbox', { name: newProject.name })).not.toBeInTheDocument()
      expect(writes).toEqual(
        source === '409' ? [{ expectedProjectIds: [projectAId], projectIds: [projectAId, projectCId] }] : [],
      )
    } finally {
      projectRead.release()
    }

    expect(await dialog.findByRole('checkbox', { name: newProject.name })).toBeChecked()
    expect(dialog.getByRole('alert')).toBeVisible()
    expect(mine).toBeChecked()
    await waitFor(() => expect(save).toHaveAttribute('aria-disabled', 'false'))
    await input.click(save)
    expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
    expect(writes).toHaveLength(source === '409' ? 2 : 1)
    expect(writes.at(-1)).toEqual({
      expectedProjectIds: [projectAId, newProject.id],
      projectIds: [projectAId, projectCId, newProject.id],
    })
  },
)

test('두 목록을 다시 읽어도 알 수 없는 할당은 보존하고 역할은 별도로 저장한다', async () => {
  const member = { ...secondAccess, projectIds: [projectAId, removedProjectId] }
  const writeAccess = vi.fn(() => new HttpResponse(null, { status: 204 }))
  const writeRole = vi.fn(() => new HttpResponse(null, { status: 204 }))
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json([selfAccess, member])),
    http.put(endpoint(`/users/${secondId}/projects`), writeAccess),
    http.put(endpoint(`/users/${secondId}/role`), writeRole),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 C' }))
  const save = dialog.getByRole('button', { name: '접근 범위 저장' })
  await input.click(save)
  expect(await dialog.findByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).toBeVisible()
  await input.click(dialog.getByRole('button', { name: '다시 시도' }))
  await waitFor(() =>
    expect(dialog.getByRole('button', { name: '다시 시도' })).toHaveAttribute('aria-disabled', 'false'),
  )
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(writeAccess).not.toHaveBeenCalled()
  await chooseRole(input, '관리자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  expect(await dialog.findByText('역할을 저장했습니다.')).toBeVisible()
  expect(writeRole).toHaveBeenCalledOnce()
  expect(writeAccess).not.toHaveBeenCalled()
})

test('권한 충돌 뒤 프로젝트 읽기가 실패하면 다시 시도로 두 목록을 갱신한 뒤에만 저장한다', async () => {
  let member = secondAccess
  let failProjectRead = false
  const writes: ProjectAssignments[] = []
  server.use(
    http.get(endpoint('/permissions'), () => HttpResponse.json([selfAccess, member])),
    http.get(endpoint('/projects'), () =>
      failProjectRead ? contractError('UNAVAILABLE', 503) : HttpResponse.json(projects),
    ),
    http.put(endpoint(`/users/${secondId}/projects`), async ({ request }) => {
      const body = (await request.json()) as ProjectAssignments
      writes.push(body)
      if (writes.length === 1) return contractError('STALE_REVISION', 409)
      member = { ...member, projectIds: body.projectIds }
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  const save = dialog.getByRole('button', { name: '접근 범위 저장' })
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 C' }))
  member = { ...member, projectIds: [projectAId, projectBId] }
  failProjectRead = true
  await input.click(save)
  const retry = await dialog.findByRole('button', { name: '다시 시도' })
  expect(dialog.getByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(save).toHaveAttribute('aria-disabled', 'true')
  failProjectRead = false
  await input.click(retry)
  await waitFor(() => expect(save).toHaveAttribute('aria-disabled', 'false'))
  expect(save).toHaveFocus()
  expect(writes).toHaveLength(1)
  expect(dialog.getByRole('checkbox', { name: '프로젝트 B' })).toBeChecked()
  expect(dialog.getByRole('checkbox', { name: '프로젝트 C' })).toBeChecked()
  await input.click(save)
  expect(await dialog.findByText('프로젝트 접근 범위를 저장했습니다.')).toBeVisible()
  expect(writes[1]).toEqual({
    expectedProjectIds: [projectAId, projectBId],
    projectIds: [projectAId, projectBId, projectCId],
  })
})

test.each(sessions)('권한 저장이 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, fullAdmin, session)
  server.use(http.put(endpoint('/users/' + secondId + '/role'), deny))
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await chooseRole(input, '관리자')
  await input.click(dialog.getByRole('button', { name: '역할 저장' }))
  await check('이 화면에 접근할 권한이 없습니다.', '요청을 완료하지 못했습니다. 다시 시도하세요.')
})

test.each(sessions)('프로젝트 접근 범위 저장이 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, fullAdmin, session)
  server.use(http.put(endpoint('/users/' + secondId + '/projects'), deny))
  const { input } = show()
  const dialog = await openMemberDialog(input, secondAccess.email)
  await input.click(dialog.getByRole('checkbox', { name: '프로젝트 B' }))
  await input.click(dialog.getByRole('button', { name: '접근 범위 저장' }))
  await check('이 화면에 접근할 권한이 없습니다.', '요청을 완료하지 못했습니다. 다시 시도하세요.')
})
