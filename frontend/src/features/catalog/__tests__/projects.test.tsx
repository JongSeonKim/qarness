import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { accessList, managedProjects, projectDetail } from '@/api/catalog'
import type {
  ContractError,
  CurrentUser,
  ManagedProject,
  ProjectDetail,
  ProjectView,
  TargetList,
  User,
  UserAccess,
} from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { streams } from '@/test/event-source'
import { forbidWrite, sessions } from '@/test/forbidden-write'
import { holdRequest, holdResponse } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'

const endpoint = (path: string) => `*/api/v1/console${path}`
const admin: CurrentUser = {
  id: '2bfb72c0-e61f-434a-b00a-afc512a1c1c9',
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}
const projectId = '11111111-1111-4111-8111-111111111111'
const secondProjectId = '22222222-2222-4222-8222-222222222222'
const thirdProjectId = '33333333-3333-4333-8333-333333333333'
const createdId = '44444444-4444-4444-8444-444444444444'
const managed = (overrides: Partial<ManagedProject> = {}): ManagedProject => ({
  id: projectId,
  key: 'QA',
  name: '주문 처리 QA',
  tcCount: 2,
  defaultSutUrls: null,
  ...overrides,
})
const detail = (overrides: Partial<ProjectDetail> = {}): ProjectDetail => ({
  id: projectId,
  key: 'QA',
  name: '주문 처리 QA',
  tcCount: 2,
  defaultSutUrls: null,
  sutTargets: { version: 0, targets: [] },
  accounts: [],
  ...overrides,
})
const contractError = (code: string, status: number) =>
  HttpResponse.json({ code, reason: code, retryable: false }, { status })

const adminAccess: UserAccess = { id: admin.id, email: admin.email, role: 'admin', projectIds: [] }
const rosterEntry = ({ id, email, role }: UserAccess, status: User['status'] = 'active'): User => ({
  userId: id,
  email,
  role,
  status,
  mustChangePassword: false,
  expiresAt: null,
  version: 1,
})

const server = setupServer(
  inboxHandler,
  workloadHandler,
  environmentHandler,
  http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),

  http.get(endpoint('/me'), () => HttpResponse.json(admin)),
  http.get(endpoint('/projects'), () => HttpResponse.json<ProjectView[]>([])),
  http.get(endpoint('/permissions'), () => HttpResponse.json([adminAccess])),
  http.get(endpoint('/users'), () => HttpResponse.json([rosterEntry(adminAccess)])),
)

test('접근 조회를 다시 시도하면 활성 관리자와 할당된 활성 사용자만 이메일순으로 보인다', async () => {
  const assigned: UserAccess = {
    id: 'a1000000-0000-4000-8000-000000000001',
    email: 'assigned@example.org',
    role: 'user',
    projectIds: [projectId],
  }
  const disabled: UserAccess = {
    ...adminAccess,
    id: 'a1000000-0000-4000-8000-000000000002',
    email: 'disabled@example.org',
  }
  const unassigned: UserAccess = {
    ...assigned,
    id: 'a1000000-0000-4000-8000-000000000003',
    email: 'unassigned@example.org',
    projectIds: [],
  }
  let permissionReads = 0
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json(detail())),
    http.get(endpoint('/permissions'), () =>
      ++permissionReads === 1
        ? contractError('UNAVAILABLE', 503)
        : HttpResponse.json([adminAccess, unassigned, disabled, assigned]),
    ),
    http.get(endpoint('/users'), () =>
      HttpResponse.json([
        rosterEntry(adminAccess),
        rosterEntry(assigned),
        rosterEntry(disabled, 'disabled'),
        rosterEntry(unassigned),
      ]),
    ),
  )

  const { input } = show(`/admin/projects/${projectId}`)
  const card = within(await screen.findByRole('region', { name: '접근 가능한 사용자' }))
  expect(await card.findByRole('alert')).toHaveTextContent('접근 가능한 사용자를 불러오지 못했습니다.')
  await input.click(card.getByRole('button', { name: '다시 시도' }))

  expect((await card.findAllByRole('listitem')).map((row) => row.textContent)).toEqual([
    'assigned@example.org',
    'owner@example.org · 관리자',
  ])
  expect(card.getByRole('link', { name: '권한에서 변경' })).toHaveAttribute('href', '/admin/permissions')
})

test('접근 목록을 다시 읽다가 오류가 나면 목록과 링크 초점을 유지하고 다시 시도할 수 있다', async () => {
  let unavailable = false
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json(detail())),
    http.get(endpoint('/permissions'), () =>
      unavailable ? new HttpResponse(null, { status: 502 }) : HttpResponse.json([adminAccess]),
    ),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const card = within(await screen.findByRole('region', { name: '접근 가능한 사용자' }))
  const link = await card.findByRole('link', { name: '권한에서 변경' })
  link.focus()

  unavailable = true
  await act(() => queryClient.invalidateQueries({ queryKey: accessList(admin.id).queryKey }))

  expect(await card.findByRole('alert')).toHaveTextContent('접근 가능한 사용자를 불러오지 못했습니다.')
  expect(card.getByRole('listitem')).toHaveTextContent('owner@example.org · 관리자')
  expect(link).toHaveFocus()

  unavailable = false
  await input.click(card.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(card.queryByRole('alert')).not.toBeInTheDocument())
  expect(card.getByRole('listitem')).toHaveTextContent('owner@example.org · 관리자')
})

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

function show(path: string, queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  sessionStorage.setItem('qarness-web:tab-user', admin.id)
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { queryClient, input: userEvent.setup(), router }
}

test('목록은 머리 만들기 버튼과 이름·앞글자·주소·TC 열을 보여 주고 행을 프로젝트 상세로 연결한다', async () => {
  server.use(
    http.get(endpoint('/admin/projects'), () =>
      HttpResponse.json<ManagedProject[]>([
        managed({
          defaultSutUrls: {
            orders: 'https://orders.example.invalid',
            payments: 'https://payments.example.invalid',
          },
          tcCount: 23,
        }),
        managed({
          id: secondProjectId,
          key: 'PAY',
          name: '결제',
          tcCount: 2,
          defaultSutUrls: { orders: 'https://orders.example.invalid' },
        }),
        managed({ id: thirdProjectId, key: 'ETC', name: '기타 프로젝트', tcCount: 0, defaultSutUrls: null }),
      ]),
    ),
  )
  show('/admin/projects')
  const main = await loadedMain()
  expect(await main.findByRole('heading', { name: '프로젝트', level: 1 })).toBeVisible()
  expect(main.getByRole('link', { name: '프로젝트 만들기' })).toHaveAttribute('href', '/admin/projects/new')
  const table = await main.findByRole('table')
  expect(
    within(table)
      .getAllByRole('columnheader')
      .map((cell) => cell.textContent),
  ).toEqual(['이름', 'TC 번호 앞글자', '테스트 대상 주소', 'TC'])
  const twoTargets = within(table).getByRole('rowheader', { name: '주문 처리 QA' }).closest('tr')
  const oneTarget = within(table).getByRole('rowheader', { name: '결제' }).closest('tr')
  const noTargets = within(table).getByRole('rowheader', { name: '기타 프로젝트' }).closest('tr')
  if (!twoTargets || !oneTarget || !noTargets) throw new Error('프로젝트 행을 찾지 못했습니다.')
  expect(within(twoTargets).getByRole('link', { name: '주문 처리 QA' })).toHaveAttribute(
    'href',
    `/admin/projects/${projectId}`,
  )
  expect(twoTargets).toHaveTextContent('QA')
  expect(twoTargets).toHaveTextContent('orders · https://orders.example.invalid')
  expect(twoTargets).toHaveTextContent('payments · https://payments.example.invalid')
  expect(twoTargets).toHaveTextContent('23')
  expect(within(oneTarget).getByRole('link', { name: '결제' })).toHaveAttribute(
    'href',
    `/admin/projects/${secondProjectId}`,
  )
  expect(oneTarget).toHaveTextContent('PAY')
  expect(oneTarget).toHaveTextContent('orders · https://orders.example.invalid')
  expect(oneTarget).toHaveTextContent('2')
  expect(noTargets).toHaveTextContent('ETC')
  const dash = within(noTargets).getByText('—')
  expect(dash).toBeVisible()
  expect(dash).toHaveAttribute('aria-hidden', 'true')
  expect(within(noTargets).getByText('없음')).toBeInTheDocument()
  expect(noTargets).toHaveTextContent('0')
})

test('목록을 읽는 동안 로딩 안내만 보이고 만들기 버튼은 없다', async () => {
  const requested = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint('/admin/projects'), async () => {
      requested.release()
      await held.pending
      return HttpResponse.json<ManagedProject[]>([])
    }),
  )
  show('/admin/projects')
  await requested.pending
  const status = await screen.findByRole('status')
  expect(status).toHaveTextContent('불러오는 중')
  expect(status).toHaveTextContent('목록이 표시될 때까지 잠시 기다려 주세요.')
  expect(screen.getByRole('heading', { name: '불러오는 중', level: 2 })).toBeVisible()
  const main = await loadedMain()
  expect(main.queryByRole('link', { name: '프로젝트 만들기' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
  expect(main.queryByRole('table')).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByRole('heading', { name: '아직 프로젝트가 없습니다.', level: 2 })).toBeVisible()
})

test('빈 목록은 안내와 만들기 버튼 하나만 보여 준다', async () => {
  server.use(http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])))
  show('/admin/projects')
  expect(await screen.findByRole('heading', { name: '아직 프로젝트가 없습니다.', level: 2 })).toBeVisible()
  expect(screen.getByText('프로젝트를 만든 뒤 테스트할 대상을 등록하세요.')).toBeVisible()
  const main = await loadedMain()
  const create = main.getByRole('link', { name: '프로젝트 만들기' })
  expect(create).toHaveAttribute('href', '/admin/projects/new')
  expect(main.getAllByRole('link', { name: '프로젝트 만들기' })).toHaveLength(1)
  expect(main.queryByRole('table')).not.toBeInTheDocument()
})

test('목록 실패는 다시 시도로 요청을 한 번만 늘리고 성공하면 표를 보여 주며 초점을 감싸는 요소에 둔다', async () => {
  let requests = 0
  let phase: 'fail' | 'hold' | 'success' = 'fail'
  let held: ReturnType<typeof holdResponse> | null = null
  server.use(
    http.get(endpoint('/admin/projects'), async () => {
      requests += 1
      if (phase === 'fail') return contractError('UNAVAILABLE', 503)
      if (phase === 'hold') {
        await held?.pending
        return contractError('UNAVAILABLE', 503)
      }
      return HttpResponse.json<ManagedProject[]>([managed()])
    }),
  )
  const { input } = show('/admin/projects')
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(alert).toHaveTextContent('연결 상태를 확인한 뒤 프로젝트 목록을 다시 불러오세요.')
  expect(alert).not.toHaveTextContent('다시 시도')
  expect(requests).toBe(1)
  const main = await loadedMain()
  expect(main.queryByRole('link', { name: '프로젝트 만들기' })).not.toBeInTheDocument()
  expect(main.queryByRole('table')).not.toBeInTheDocument()
  const wrapper = screen.getByRole('main').querySelector('[tabindex="-1"]')
  expect(wrapper).not.toBeNull()

  held = holdResponse()
  phase = 'hold'
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(requests).toBe(2))
  expect(await screen.findByRole('status')).toHaveTextContent('불러오는 중')
  expect(screen.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(requests).toBe(2)

  phase = 'success'
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('rowheader', { name: '주문 처리 QA' })).toBeVisible()
  expect(requests).toBe(3)
  expect(wrapper).toHaveFocus()
})

test('다시 시도를 빠르게 두 번 눌러도 목록 요청은 한 번만 늘고 키보드로도 다시 시도한다', async () => {
  let requests = 0
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      requests += 1
      return contractError('UNAVAILABLE', 503)
    }),
  )
  const { input } = show('/admin/projects')
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  expect(requests).toBe(1)
  await input.dblClick(retry)
  await screen.findByRole('button', { name: '다시 시도' })
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(requests).toBe(2)
  const next = screen.getByRole('button', { name: '다시 시도' })
  next.focus()
  await input.keyboard('{Enter}')
  await waitFor(() => expect(requests).toBe(3))
})

test('FORBIDDEN 응답은 문의 안내만 보여 주고 다시 시도가 없다', async () => {
  server.use(
    http.get(endpoint('/admin/projects'), () =>
      HttpResponse.json<ContractError>({ code: 'FORBIDDEN', reason: 'forbidden', retryable: false }, { status: 403 }),
    ),
  )
  show('/admin/projects')
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('접근 권한이 없습니다.')
  expect(alert).toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  const main = await loadedMain()
  expect(main.queryByRole('table')).not.toBeInTheDocument()
  expect(main.queryByRole('button')).not.toBeInTheDocument()
  expect(main.queryByRole('link', { name: '프로젝트 만들기' })).not.toBeInTheDocument()
})

test('이미 읽은 목록은 뒤에서 다시 읽는 동안 유지하고 조회 실패면 목록을 치운다', async () => {
  let phase: 'list' | 'held-fail' = 'list'
  let held = holdResponse()
  server.use(
    http.get(endpoint('/admin/projects'), async () => {
      if (phase === 'list') return HttpResponse.json<ManagedProject[]>([managed()])
      await held.pending
      return contractError('UNAVAILABLE', 503)
    }),
  )
  const { queryClient } = show('/admin/projects')
  expect(await screen.findByRole('rowheader', { name: '주문 처리 QA' })).toBeVisible()
  const key = managedProjects(admin.id).queryKey

  phase = 'held-fail'
  held = holdResponse()
  void queryClient.invalidateQueries({ queryKey: key })
  await waitFor(() => expect(queryClient.getQueryState(key)?.fetchStatus).toBe('fetching'))
  expect(screen.getByRole('rowheader', { name: '주문 처리 QA' })).toBeVisible()
  expect(screen.queryByRole('status')).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})

test('이미 읽은 목록을 뒤에서 다시 읽다가 거절되면 목록을 치우고 거절 안내를 보여 준다', async () => {
  let phase: 'list' | 'forbidden' = 'list'
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      if (phase === 'list') return HttpResponse.json<ManagedProject[]>([managed()])
      return contractError('FORBIDDEN', 403)
    }),
  )
  const { queryClient } = show('/admin/projects')
  expect(await screen.findByRole('rowheader', { name: '주문 처리 QA' })).toBeVisible()
  phase = 'forbidden'
  void queryClient.invalidateQueries({ queryKey: managedProjects(admin.id).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('접근 권한이 없습니다.')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})

test('새 프로젝트 화면은 되돌아가기와 입력 규칙을 보여 주고 주소가 없으면 프로젝트만 만든다', async () => {
  let createBody: unknown
  let targetRequests = 0
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])),
    http.post(endpoint('/projects'), async ({ request }) => {
      createBody = await request.json()
      return HttpResponse.json<ProjectView>(created, { status: 201 })
    }),
    http.post(endpoint(`/projects/${createdId}/sut-targets`), () => {
      targetRequests += 1
      return HttpResponse.json<TargetList>({ version: 1, targets: [] })
    }),
    http.get(endpoint(`/projects/${createdId}`), () =>
      HttpResponse.json<ProjectDetail>(detail({ id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 })),
    ),
  )
  const { input, router } = show('/admin/projects/new')
  const main = await loadedMain()
  expect(await main.findByRole('heading', { name: '새 프로젝트', level: 1 })).toBeVisible()
  expect(main.getByRole('link', { name: '프로젝트' })).toHaveAttribute('href', '/admin/projects')
  expect(main.getByRole('heading', { name: '프로젝트 정보', level: 2 })).toBeVisible()
  const name = main.getByLabelText('이름')
  const key = main.getByLabelText('TC 번호 앞글자')
  expect(key).toHaveAccessibleDescription('영문 대문자로 시작 · 대문자와 숫자 2~12자 · 생성 후 변경 불가')
  expect(main.getByLabelText('대상 이름')).toHaveValue('default')
  expect(main.getByLabelText('SUT 주소')).toHaveAttribute('placeholder', 'https://test.example.org')
  expect(main.queryByRole('link', { name: '취소' })).not.toBeInTheDocument()
  await input.type(name, '새 품질')
  await input.type(key, 'NEW')
  await input.click(main.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(router.state.location.pathname).toBe(`/admin/projects/${createdId}`))
  expect(createBody).toEqual({ name: '새 품질', key: 'NEW' })
  expect(targetRequests).toBe(0)
})

test('주소를 넣으면 프로젝트와 테스트 대상을 차례로 저장한다', async () => {
  const order: string[] = []
  let targetBody: unknown
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])),
    http.post(endpoint('/projects'), () => {
      order.push('create')
      return HttpResponse.json<ProjectView>(created, { status: 201 })
    }),
    http.post(endpoint(`/projects/${createdId}/sut-targets`), async ({ request }) => {
      order.push('targets')
      targetBody = await request.json()
      return HttpResponse.json<TargetList>({
        version: 1,
        targets: [{ name: 'default', url: 'https://test.example.org', kind: 'none', testAccountRef: null }],
      })
    }),
    http.get(endpoint(`/projects/${createdId}`), () =>
      HttpResponse.json<ProjectDetail>(
        detail({
          id: createdId,
          key: 'NEW',
          name: '새 품질',
          tcCount: 0,
          defaultSutUrls: { default: 'https://test.example.org' },
          sutTargets: {
            version: 1,
            targets: [{ name: 'default', url: 'https://test.example.org', kind: 'none', testAccountRef: null }],
          },
        }),
      ),
    ),
  )
  const { input, router } = show('/admin/projects/new')
  const main = await loadedMain()
  await main.findByRole('heading', { name: '새 프로젝트', level: 1 })
  await input.type(main.getByLabelText('이름'), '새 품질')
  await input.type(main.getByLabelText('TC 번호 앞글자'), 'NEW')
  await input.type(main.getByLabelText('SUT 주소'), 'https://test.example.org')
  await input.click(main.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(router.state.location.pathname).toBe(`/admin/projects/${createdId}`))
  expect(order).toEqual(['create', 'targets'])
  expect(targetBody).toEqual({
    expectedVersion: 0,
    targets: [{ name: 'default', url: 'https://test.example.org', kind: 'none' }],
  })
})

test('프로젝트 생성 응답이 복구 뒤에 와도 첫 테스트 대상은 다시 눌러야 저장한다', async () => {
  const creation = holdRequest()
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  const target = { name: 'shop', url: 'https://test.example.org', kind: 'none', testAccountRef: null } as const
  const creates: unknown[] = []
  const targets: unknown[] = []
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])),
    http.post(endpoint('/projects'), async ({ request }) => {
      creates.push(await request.json())
      await creation.waitForRelease()
      return HttpResponse.json(created, { status: 201 })
    }),
    http.post(endpoint(`/projects/${createdId}/sut-targets`), async ({ request }) => {
      targets.push(await request.json())
      return HttpResponse.json<TargetList>({ version: 1, targets: [target] })
    }),
    http.get(endpoint(`/projects/${createdId}`), () => HttpResponse.json(detail(created))),
  )
  const { input } = show('/admin/projects/new')
  const main = await loadedMain()
  await input.type(await main.findByLabelText('이름'), created.name)
  await input.type(main.getByLabelText('TC 번호 앞글자'), created.key)
  const name = main.getByLabelText('대상 이름')
  const url = main.getByLabelText('SUT 주소')
  await input.clear(name)
  await input.type(name, target.name)
  await input.type(url, target.url)

  try {
    await input.click(main.getByRole('button', { name: '만들기' }))
    await creation.started
    await waitFor(() => expect(streams.current()?.opened).toBe(true))
    streams.autoOpen = false
    act(() => streams.current()?.fail())
    const notice = await screen.findByText(/^서버 연결 끊김/)
    await input.click(screen.getByRole('button', { name: '다시 시도' }))
    await waitFor(() => expect(streams.current()).toBeDefined())
    act(() => streams.current()?.open())
    await waitFor(() => expect(notice).not.toBeInTheDocument())
  } finally {
    creation.release()
  }

  expect(await main.findByRole('alert')).toHaveTextContent(
    '프로젝트를 만들었습니다. 테스트 대상만 다시 저장할 수 있습니다.',
  )
  expect(main.getByRole('link', { name: '프로젝트 열기' })).toHaveAttribute('href', `/admin/projects/${createdId}`)
  expect(name).toHaveValue(target.name)
  expect(url).toHaveValue(target.url)
  expect(targets).toEqual([])

  await input.click(main.getByRole('button', { name: '테스트 대상 저장' }))
  await waitFor(() =>
    expect(targets).toEqual([
      { expectedVersion: 0, targets: [{ name: target.name, url: target.url, kind: target.kind }] },
    ]),
  )
  expect(creates).toEqual([{ name: created.name, key: created.key }])
})

test('대상 저장만 실패하면 프로젝트 입력은 읽기 전용으로 남고 다시 저장해도 프로젝트 생성은 한 번이다', async () => {
  let createCount = 0
  let targetCount = 0
  let targetBody: unknown
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])),
    http.post(endpoint('/projects'), () => {
      createCount += 1
      return HttpResponse.json<ProjectView>(created, { status: 201 })
    }),
    http.post(endpoint(`/projects/${createdId}/sut-targets`), async ({ request }) => {
      targetCount += 1
      targetBody = await request.json()
      if (targetCount === 1) return contractError('UNAVAILABLE', 503)
      return HttpResponse.json<TargetList>({
        version: 1,
        targets: [{ name: 'default', url: 'https://test.example.org', kind: 'none', testAccountRef: null }],
      })
    }),
    http.get(endpoint(`/projects/${createdId}`), () =>
      HttpResponse.json<ProjectDetail>(
        detail({
          id: createdId,
          key: 'NEW',
          name: '새 품질',
          tcCount: 0,
          defaultSutUrls: { default: 'https://test.example.org' },
          sutTargets: {
            version: 1,
            targets: [{ name: 'default', url: 'https://test.example.org', kind: 'none', testAccountRef: null }],
          },
        }),
      ),
    ),
  )
  const { input } = show('/admin/projects/new')
  const main = await loadedMain()
  await main.findByRole('heading', { name: '새 프로젝트', level: 1 })
  const name = main.getByLabelText('이름')
  const key = main.getByLabelText('TC 번호 앞글자')
  const targetName = main.getByLabelText('대상 이름')
  const url = main.getByLabelText('SUT 주소')
  await input.type(name, '새 품질')
  await input.type(key, 'NEW')
  await input.clear(targetName)
  await input.type(targetName, 'shop')
  await input.type(url, 'https://test.example.org')
  await input.click(main.getByRole('button', { name: '만들기' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('프로젝트를 만들었습니다. 테스트 대상만 다시 저장할 수 있습니다.')
  expect(alert).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(name).toHaveValue('새 품질')
  expect(key).toHaveValue('NEW')
  expect(name).toHaveProperty('readOnly', true)
  expect(key).toHaveProperty('readOnly', true)
  expect(targetName).toHaveValue('shop')
  expect(url).toHaveValue('https://test.example.org')
  expect(targetName).toBeEnabled()
  expect(url).toBeEnabled()
  expect(main.getByRole('button', { name: '테스트 대상 저장' })).not.toHaveAttribute('aria-disabled')
  expect(main.getByRole('link', { name: '프로젝트 열기' })).toHaveAttribute('href', `/admin/projects/${createdId}`)
  expect(createCount).toBe(1)

  await input.click(main.getByRole('button', { name: '테스트 대상 저장' }))
  await waitFor(() => expect(targetCount).toBe(2))
  expect(createCount).toBe(1)
  expect(targetBody).toEqual({
    expectedVersion: 0,
    targets: [{ name: 'shop', url: 'https://test.example.org', kind: 'none' }],
  })
  await waitFor(() => expect(screen.getByRole('heading', { name: '새 품질', level: 1 })).toBeVisible())
})

test('프로젝트가 만들어지면 대상 저장이 실패해도 목록을 무효화해 돌아가면 새 프로젝트가 보인다', async () => {
  let listRequests = 0
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      listRequests += 1
      return HttpResponse.json<ManagedProject[]>(listRequests === 1 ? [] : [managed(created)])
    }),
    http.post(endpoint('/projects'), () => HttpResponse.json<ProjectView>(created, { status: 201 })),
    http.post(endpoint(`/projects/${createdId}/sut-targets`), () => contractError('UNAVAILABLE', 503)),
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  const { input } = show('/admin/projects/new', client)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '새 프로젝트', level: 1 })
  await input.type(main.getByLabelText('이름'), '새 품질')
  await input.type(main.getByLabelText('TC 번호 앞글자'), 'NEW')
  await input.type(main.getByLabelText('SUT 주소'), 'https://test.example.org')
  await input.click(main.getByRole('button', { name: '만들기' }))
  await screen.findByRole('alert')
  await input.click(main.getByRole('link', { name: '프로젝트' }))
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  expect(await screen.findByRole('rowheader', { name: '새 품질' })).toBeVisible()
  expect(listRequests).toBe(2)
})

test('이미 쓰인 TC 번호 앞글자는 그 칸에 오류를 연결하고 초점을 옮긴다', async () => {
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])),
    http.post(endpoint('/projects'), async ({ request }) => {
      expect(await request.json()).toEqual({ name: '새 품질', key: 'QA' })
      return HttpResponse.json<ContractError>(
        { code: 'PROJECT_KEY_TAKEN', reason: 'PROJECT_KEY_TAKEN', retryable: false },
        { status: 409 },
      )
    }),
  )
  const { input } = show('/admin/projects/new')
  const main = await loadedMain()
  const key = await main.findByLabelText('TC 번호 앞글자')
  await input.type(main.getByLabelText('이름'), '새 품질')
  await input.type(key, 'QA')
  main.getByRole('button', { name: '만들기' }).focus()
  await input.keyboard('{Enter}')
  expect(await main.findByRole('alert')).toHaveTextContent('이미 사용했거나 사용 중인 TC 번호 앞글자입니다.')
  expect(key).toHaveAccessibleDescription(/이미 사용했거나 사용 중인 TC 번호 앞글자입니다\./)
  expect(key).toHaveFocus()
  await input.type(key, 'B')
  expect(main.queryByRole('alert')).not.toBeInTheDocument()
})

test('마지막 테스트 대상을 키보드로 제거하면 대상 추가로 초점을 옮긴다', async () => {
  const target = { name: 'orders', url: 'https://orders.example.invalid', kind: 'none' as const, testAccountRef: null }
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () =>
      HttpResponse.json<ProjectDetail>(detail({ sutTargets: { version: 1, targets: [target] } })),
    ),
  )
  const { input } = show(`/admin/projects/${projectId}`)
  const remove = await screen.findByRole('button', { name: '테스트 대상 1 제거' })
  remove.focus()
  await input.keyboard('{Enter}')
  expect(remove).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '대상 추가' })).toHaveFocus()
})

test('저장 응답을 기다리는 동안 새 프로젝트 입력을 모두 잠근다', async () => {
  const requested = holdResponse()
  const held = holdResponse()
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])),
    http.post(endpoint('/projects'), async () => {
      requested.release()
      await held.pending
      return HttpResponse.json<ProjectView>(created, { status: 201 })
    }),
    http.get(endpoint(`/projects/${createdId}`), () =>
      HttpResponse.json<ProjectDetail>(detail({ id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 })),
    ),
  )
  const { input } = show('/admin/projects/new')
  const main = await loadedMain()
  await main.findByRole('heading', { name: '새 프로젝트', level: 1 })
  const fields = [
    main.getByLabelText('이름'),
    main.getByLabelText('TC 번호 앞글자'),
    main.getByLabelText('대상 이름'),
    main.getByLabelText('SUT 주소'),
  ]
  await input.type(fields[0]!, '새 품질')
  await input.type(fields[1]!, 'NEW')
  fields[1]!.focus()
  await input.keyboard('{Enter}')
  await requested.pending
  await waitFor(() => {
    for (const field of fields) expect(field).toHaveProperty('readOnly', true)
    expect(fields[1]).toHaveFocus()
  })
  expect(main.getByRole('button', { name: '만들기' })).toHaveAttribute('aria-disabled', 'true')
  held.release()
  await waitFor(() => expect(screen.getByRole('heading', { name: '새 품질', level: 1 })).toBeVisible())
})

test('상세에서 대상 저장 응답을 기다리는 동안 대상 입력과 계정 선택과 버튼을 모두 잠근다', async () => {
  const target = {
    name: 'orders',
    url: 'https://orders.example.invalid',
    kind: 'account' as const,
    testAccountRef: 'secret://QA_ACCOUNT',
  }
  const item = detail({
    defaultSutUrls: { orders: target.url },
    sutTargets: { version: 1, targets: [target] },
  })
  const requested = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(item)),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async () => {
      requested.release()
      await held.pending
      return HttpResponse.json<TargetList>({ version: 2, targets: [target] })
    }),
  )
  const { input } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const name = main.getByLabelText('대상 이름')
  const url = main.getByLabelText('SUT 주소')
  const secret = main.getByLabelText('비밀 참조')
  const account = main.getByRole('combobox', { name: '테스트 계정' })
  const add = main.getByRole('button', { name: '대상 추가' })
  const remove = main.getByRole('button', { name: '테스트 대상 1 제거' })
  const save = main.getByRole('button', { name: '목록 저장' })
  url.focus()
  await input.keyboard('{Enter}')
  await requested.pending
  try {
    await waitFor(() => {
      expect(name).toHaveProperty('readOnly', true)
      expect(url).toHaveProperty('readOnly', true)
      expect(secret).toHaveProperty('readOnly', true)
      expect(account).toBeDisabled()
      expect(add).toBeDisabled()
      expect(remove).toHaveAttribute('aria-disabled', 'true')
      expect(save).toHaveAttribute('aria-disabled', 'true')
      expect(url).toHaveFocus()
    })
  } finally {
    held.release()
  }
  expect(await screen.findByText('테스트 대상 목록을 저장했습니다.')).toBeVisible()
  expect(url).toHaveFocus()
})

test.each([
  { id: projectId, code: 'NOT_FOUND', status: 404 },
  { id: 'zzz', code: 'INVALID_PAYLOAD', status: 422 },
])('프로젝트 상세 조회가 $status이면 되돌아가기와 제목 아래 안내를 보인다', async ({ id, code, status }) => {
  server.use(http.get(endpoint(`/projects/${id}`), () => contractError(code, status)))
  show(`/admin/projects/${id}`)
  const main = await loadedMain()
  expect(await main.findByRole('heading', { name: '프로젝트 상세', level: 1 })).toBeVisible()
  expect(main.getByRole('link', { name: '프로젝트' })).toHaveAttribute('href', '/admin/projects')
  expect(await main.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
  expect(main.queryByRole('button')).not.toBeInTheDocument()
  expect(main.queryByRole('heading', { name: '테스트 대상', level: 2 })).not.toBeInTheDocument()
})

test.each([
  { path: '/admin/projects', title: '프로젝트' },
  { path: '/admin/projects/new', title: '새 프로젝트' },
  { path: `/admin/projects/${projectId}`, title: '프로젝트' },
])('일반 사용자가 $path를 열면 프로젝트 조회 없이 제목과 권한 안내를 보인다', async ({ path, title }) => {
  const readProject = vi.fn(() => HttpResponse.json(detail()))
  const readManaged = vi.fn(() => HttpResponse.json([managed()]))
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json({ ...admin, role: 'user', isAdmin: false })),
    http.get(endpoint('/admin/projects'), readManaged),
    http.get(endpoint(`/projects/${projectId}`), readProject),
  )
  show(path)
  const main = await loadedMain()
  expect(await main.findByRole('heading', { name: title, level: 1 })).toBeVisible()
  const alert = main.getByRole('alert')
  expect(alert).toHaveTextContent('접근 권한이 없습니다.')
  expect(alert).toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  expect(readProject).not.toHaveBeenCalled()
  expect(readManaged).not.toHaveBeenCalled()
})

test('상세의 일반 실패에서도 되돌아가기와 제목을 보여 준다', async () => {
  server.use(http.get(endpoint(`/projects/${projectId}`), () => contractError('UNAVAILABLE', 503)))
  show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  expect(await main.findByRole('heading', { name: '프로젝트 상세', level: 1 })).toBeVisible()
  expect(main.getByRole('link', { name: '프로젝트' })).toHaveAttribute('href', '/admin/projects')
  expect(await main.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(main.queryByText('프로젝트를 찾을 수 없습니다.')).not.toBeInTheDocument()
})

test('테스트 대상이 없는 프로젝트는 없는 프로젝트로 다루지 않고 대상 추가 화면을 보여 준다', async () => {
  const item = detail({ sutTargets: { version: 0, targets: [] }, defaultSutUrls: null })
  server.use(http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(item)))
  show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  expect(await main.findByRole('heading', { name: item.name, level: 1 })).toBeVisible()
  expect(main.getByRole('heading', { name: '테스트 대상', level: 2 })).toBeVisible()
  expect(main.getByRole('button', { name: '대상 추가' })).toBeVisible()
  expect(main.queryByText('프로젝트를 찾을 수 없습니다.')).not.toBeInTheDocument()
})

test('상세에서 대상 주소를 바꿔 저장하고 목록으로 가면 새 주소가 보인다', async () => {
  let currentUrl = 'https://old.example.invalid'
  let savedBody: unknown
  server.use(
    http.get(endpoint('/admin/projects'), () =>
      HttpResponse.json<ManagedProject[]>([managed({ defaultSutUrls: { orders: currentUrl } })]),
    ),
    http.get(endpoint(`/projects/${projectId}`), () =>
      HttpResponse.json<ProjectDetail>(
        detail({
          defaultSutUrls: { orders: currentUrl },
          sutTargets: {
            version: 1,
            targets: [{ name: 'orders', url: currentUrl, kind: 'none', testAccountRef: null }],
          },
        }),
      ),
    ),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async ({ request }) => {
      savedBody = await request.json()
      const body = savedBody as { targets: { name: string; url: string }[] }
      currentUrl = body.targets[0]!.url
      return HttpResponse.json<TargetList>({
        version: 2,
        targets: [{ name: 'orders', url: currentUrl, kind: 'none', testAccountRef: null }],
      })
    }),
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  const { input } = show('/admin/projects', client)
  const main = await loadedMain()
  expect(await main.findByRole('link', { name: '주문 처리 QA' })).toHaveAttribute(
    'href',
    `/admin/projects/${projectId}`,
  )
  expect(main.getByText('orders · https://old.example.invalid')).toBeVisible()
  await input.click(main.getByRole('link', { name: '주문 처리 QA' }))
  expect(await main.findByRole('heading', { name: '주문 처리 QA', level: 1 })).toBeVisible()
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, 'https://new.example.invalid')
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await waitFor(() => expect(savedBody).toBeDefined())
  expect(savedBody).toMatchObject({
    expectedVersion: 1,
    targets: [{ name: 'orders', url: 'https://new.example.invalid', kind: 'none' }],
  })
  await input.click(main.getByRole('link', { name: '프로젝트' }))
  expect(await main.findByText('orders · https://new.example.invalid')).toBeVisible()
  expect(main.queryByText('orders · https://old.example.invalid')).not.toBeInTheDocument()
})

test('권한 확인 중이나 실패해도 새 프로젝트의 되돌아가기와 제목을 보여 준다', async () => {
  const requested = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint('/admin/projects'), async () => {
      requested.release()
      await held.pending
      return contractError('FORBIDDEN', 403)
    }),
  )
  show('/admin/projects/new')
  await requested.pending
  const main = await loadedMain()
  expect(await main.findByRole('heading', { name: '새 프로젝트', level: 1 })).toBeVisible()
  expect(main.getByRole('link', { name: '프로젝트' })).toHaveAttribute('href', '/admin/projects')
  expect(screen.getByRole('status')).toHaveTextContent('프로젝트 관리 권한을 확인하는 중')
  held.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  expect(main.getByRole('heading', { name: '새 프로젝트', level: 1 })).toBeVisible()
  expect(main.getByRole('link', { name: '프로젝트' })).toHaveAttribute('href', '/admin/projects')
})

test('프로젝트를 만든 뒤 목록 재조회가 끝나지 않아도 대상 저장을 바로 보낸다', async () => {
  let projectListCalls = 0
  let createCount = 0
  let targetCount = 0
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  const refetchStarted = holdResponse()
  const heldRefetch = holdResponse()
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])),
    http.get(endpoint('/projects'), async () => {
      projectListCalls += 1
      if (projectListCalls === 1) return HttpResponse.json<ProjectView[]>([])
      refetchStarted.release()
      await heldRefetch.pending
      return HttpResponse.json<ProjectView[]>([created])
    }),
    http.post(endpoint('/projects'), () => {
      createCount += 1
      return HttpResponse.json<ProjectView>(created, { status: 201 })
    }),
    http.post(endpoint(`/projects/${createdId}/sut-targets`), () => {
      targetCount += 1
      return HttpResponse.json<TargetList>({
        version: 1,
        targets: [{ name: 'shop', url: 'https://shop.example.invalid', kind: 'none', testAccountRef: null }],
      })
    }),
    http.get(endpoint(`/projects/${createdId}`), () =>
      HttpResponse.json<ProjectDetail>(
        detail({
          id: createdId,
          key: 'NEW',
          name: '새 품질',
          tcCount: 0,
          defaultSutUrls: { shop: 'https://shop.example.invalid' },
          sutTargets: {
            version: 1,
            targets: [{ name: 'shop', url: 'https://shop.example.invalid', kind: 'none', testAccountRef: null }],
          },
        }),
      ),
    ),
  )
  const { input, router } = show('/admin/projects/new', new QueryClient())
  const main = await loadedMain()
  await main.findByRole('heading', { name: '새 프로젝트', level: 1 })
  await input.type(main.getByLabelText('이름'), '새 품질')
  await input.type(main.getByLabelText('TC 번호 앞글자'), 'NEW')
  await input.type(main.getByLabelText('대상 이름'), 'shop')
  await input.type(main.getByLabelText('SUT 주소'), 'https://shop.example.invalid')
  await input.click(main.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(createCount).toBe(1))
  await refetchStarted.pending
  await waitFor(() => expect(targetCount).toBe(1))
  expect(createCount).toBe(1)
  heldRefetch.release()
  await waitFor(() => expect(router.state.location.pathname).toBe(`/admin/projects/${createdId}`))
})

test('목록 재조회와 대상 저장이 실패해도 폼과 입력을 남기고 다시 저장하면 프로젝트 생성은 한 번뿐이다', async () => {
  let listCalls = 0
  let projectListCalls = 0
  let createCount = 0
  let targetCount = 0
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      listCalls += 1
      return listCalls === 1 ? HttpResponse.json<ManagedProject[]>([]) : contractError('UNAVAILABLE', 503)
    }),
    http.get(endpoint('/projects'), () => {
      projectListCalls += 1
      return projectListCalls === 1 ? HttpResponse.json<ProjectView[]>([]) : contractError('UNAVAILABLE', 503)
    }),
    http.post(endpoint('/projects'), () => {
      createCount += 1
      return HttpResponse.json<ProjectView>(created, { status: 201 })
    }),
    http.post(endpoint(`/projects/${createdId}/sut-targets`), () => {
      targetCount += 1
      if (targetCount === 1) return contractError('UNAVAILABLE', 503)
      return HttpResponse.json<TargetList>({
        version: 1,
        targets: [{ name: 'shop', url: 'https://shop.example.invalid', kind: 'none', testAccountRef: null }],
      })
    }),
    http.get(endpoint(`/projects/${createdId}`), () =>
      HttpResponse.json<ProjectDetail>(
        detail({
          id: createdId,
          key: 'NEW',
          name: '새 품질',
          tcCount: 0,
          defaultSutUrls: { shop: 'https://shop.example.invalid' },
          sutTargets: {
            version: 1,
            targets: [{ name: 'shop', url: 'https://shop.example.invalid', kind: 'none', testAccountRef: null }],
          },
        }),
      ),
    ),
  )
  const { input, router } = show('/admin/projects/new', new QueryClient())
  const main = await loadedMain()
  await main.findByRole('heading', { name: '새 프로젝트', level: 1 })
  const name = main.getByLabelText('이름')
  const key = main.getByLabelText('TC 번호 앞글자')
  const targetName = main.getByLabelText('대상 이름')
  const url = main.getByLabelText('SUT 주소')
  await input.type(name, '새 품질')
  await input.type(key, 'NEW')
  await input.clear(targetName)
  await input.type(targetName, 'shop')
  await input.type(url, 'https://shop.example.invalid')
  await input.click(main.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(screen.getByText(/프로젝트를 만들었습니다/)).toBeInTheDocument())
  expect(screen.getByRole('heading', { name: '프로젝트 정보', level: 2 })).toBeVisible()
  expect(name).toHaveValue('새 품질')
  expect(key).toHaveValue('NEW')
  expect(name).toHaveProperty('readOnly', true)
  expect(key).toHaveProperty('readOnly', true)
  expect(targetName).toHaveValue('shop')
  expect(url).toHaveValue('https://shop.example.invalid')
  expect(createCount).toBe(1)
  expect(targetCount).toBe(1)
  const retry = main.getByRole('button', { name: '테스트 대상 저장' })
  expect(retry).not.toHaveAttribute('aria-disabled')
  await input.click(retry)
  await waitFor(() => expect(targetCount).toBe(2))
  expect(createCount).toBe(1)
  expect(projectListCalls).toBeGreaterThanOrEqual(2)
  await waitFor(() => expect(router.state.location.pathname).toBe(`/admin/projects/${createdId}`))
})

test('주소까지 저장에 성공하면 목록으로 가 새 주소가 보인다', async () => {
  let listCalls = 0
  let savedListCalls = 0
  let targetSaved = false
  const targetReached = holdResponse()
  const targetHeld = holdResponse()
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      listCalls += 1
      if (targetSaved) savedListCalls += 1
      if (listCalls === 1) return HttpResponse.json<ManagedProject[]>([])
      return HttpResponse.json<ManagedProject[]>([
        managed({
          ...created,
          defaultSutUrls: targetSaved ? { shop: 'https://shop.example.invalid' } : null,
        }),
      ])
    }),
    http.post(endpoint('/projects'), () => HttpResponse.json<ProjectView>(created, { status: 201 })),
    http.post(endpoint(`/projects/${createdId}/sut-targets`), async () => {
      targetReached.release()
      await targetHeld.pending
      targetSaved = true
      return HttpResponse.json<TargetList>({
        version: 1,
        targets: [{ name: 'shop', url: 'https://shop.example.invalid', kind: 'none', testAccountRef: null }],
      })
    }),
    http.get(endpoint(`/projects/${createdId}`), () =>
      HttpResponse.json<ProjectDetail>(
        detail({
          id: createdId,
          key: 'NEW',
          name: '새 품질',
          tcCount: 0,
          defaultSutUrls: { shop: 'https://shop.example.invalid' },
          sutTargets: {
            version: 1,
            targets: [{ name: 'shop', url: 'https://shop.example.invalid', kind: 'none', testAccountRef: null }],
          },
        }),
      ),
    ),
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  const { input } = show('/admin/projects/new', client)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '새 프로젝트', level: 1 })
  await input.type(main.getByLabelText('이름'), '새 품질')
  await input.type(main.getByLabelText('TC 번호 앞글자'), 'NEW')
  await input.clear(main.getByLabelText('대상 이름'))
  await input.type(main.getByLabelText('대상 이름'), 'shop')
  await input.type(main.getByLabelText('SUT 주소'), 'https://shop.example.invalid')
  await input.click(main.getByRole('button', { name: '만들기' }))
  await targetReached.pending
  await waitFor(() => expect(listCalls).toBeGreaterThanOrEqual(2))
  await waitFor(() =>
    expect(client.getQueryData(managedProjects(admin.id).queryKey)).toEqual([
      managed({ ...created, defaultSutUrls: null }),
    ]),
  )
  targetHeld.release()
  expect(await main.findByRole('heading', { name: '새 품질', level: 1 })).toBeVisible()
  await input.click(main.getByRole('link', { name: '프로젝트' }))
  expect(await main.findByText('shop · https://shop.example.invalid')).toBeVisible()
  expect(savedListCalls).toBeGreaterThan(0)
})

test('대상 저장을 재시도해 성공한 뒤에도 목록으로 가 새 주소가 보인다', async () => {
  let targetAttempts = 0
  let targetSaved = false
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      if (targetAttempts === 0) return HttpResponse.json<ManagedProject[]>([])
      return HttpResponse.json<ManagedProject[]>([
        managed({
          ...created,
          defaultSutUrls: targetSaved ? { shop: 'https://shop.example.invalid' } : null,
        }),
      ])
    }),
    http.post(endpoint('/projects'), () => HttpResponse.json<ProjectView>(created, { status: 201 })),
    http.post(endpoint(`/projects/${createdId}/sut-targets`), () => {
      targetAttempts += 1
      if (targetAttempts === 1) return contractError('UNAVAILABLE', 503)
      targetSaved = true
      return HttpResponse.json<TargetList>({
        version: 1,
        targets: [{ name: 'shop', url: 'https://shop.example.invalid', kind: 'none', testAccountRef: null }],
      })
    }),
    http.get(endpoint(`/projects/${createdId}`), () =>
      HttpResponse.json<ProjectDetail>(
        detail({
          id: createdId,
          key: 'NEW',
          name: '새 품질',
          tcCount: 0,
          defaultSutUrls: { shop: 'https://shop.example.invalid' },
          sutTargets: {
            version: 1,
            targets: [{ name: 'shop', url: 'https://shop.example.invalid', kind: 'none', testAccountRef: null }],
          },
        }),
      ),
    ),
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  const { input } = show('/admin/projects/new', client)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '새 프로젝트', level: 1 })
  await input.type(main.getByLabelText('이름'), '새 품질')
  await input.type(main.getByLabelText('TC 번호 앞글자'), 'NEW')
  await input.clear(main.getByLabelText('대상 이름'))
  await input.type(main.getByLabelText('대상 이름'), 'shop')
  await input.type(main.getByLabelText('SUT 주소'), 'https://shop.example.invalid')
  await input.click(main.getByRole('button', { name: '만들기' }))
  const retry = await main.findByRole('button', { name: '테스트 대상 저장' })
  await input.click(retry)
  expect(await main.findByRole('heading', { name: '새 품질', level: 1 })).toBeVisible()
  await input.click(main.getByRole('link', { name: '프로젝트' }))
  expect(await main.findByText('shop · https://shop.example.invalid')).toBeVisible()
})

test('상세에서 주소를 고치는 중 재조회가 실패해도 입력이 남고 복구 뒤에도 남으며 FORBIDDEN이면 편집 화면을 치운다', async () => {
  let failure: 'none' | 'unavailable' | 'forbidden' = 'none'
  let detailCalls = 0
  const item = detail({
    defaultSutUrls: { orders: 'https://old.example.invalid' },
    sutTargets: {
      version: 1,
      targets: [{ name: 'orders', url: 'https://old.example.invalid', kind: 'none', testAccountRef: null }],
    },
  })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => {
      detailCalls += 1
      if (failure === 'unavailable') return contractError('UNAVAILABLE', 503)
      if (failure === 'forbidden') return contractError('FORBIDDEN', 403)
      return HttpResponse.json<ProjectDetail>(item)
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, 'https://edited.example.invalid')
  failure = 'unavailable'
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(main.getByRole('heading', { name: item.name, level: 1 })).toBeVisible()
  expect(main.getByLabelText('SUT 주소')).toHaveValue('https://edited.example.invalid')
  expect(main.getByRole('button', { name: '목록 저장' })).toBeVisible()
  failure = 'none'
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
  expect(detailCalls).toBeGreaterThanOrEqual(3)
  expect(main.getByLabelText('SUT 주소')).toHaveValue('https://edited.example.invalid')
  failure = 'forbidden'
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  expect(main.getByRole('heading', { name: '프로젝트 상세', level: 1 })).toBeVisible()
  expect(main.queryByLabelText('SUT 주소')).not.toBeInTheDocument()
  expect(main.queryByRole('heading', { name: '테스트 대상', level: 2 })).not.toBeInTheDocument()
})

test('대상 저장 뒤 재조회가 실패해도 다음 저장은 새 버전을 보낸다', async () => {
  const oldUrl = 'https://old.example.invalid'
  const newUrl = 'https://new.example.invalid'
  let savedUrl = oldUrl
  let version = 1
  let postCount = 0
  const savedBodies: unknown[] = []
  const secondGetStarted = holdResponse()
  const heldSecondGet = holdResponse()
  let heldOnce = false
  const current = () =>
    detail({
      defaultSutUrls: { orders: savedUrl },
      sutTargets: {
        version,
        targets: [{ name: 'orders', url: savedUrl, kind: 'none', testAccountRef: null }],
      },
    })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), async () => {
      if (postCount > 0 && !heldOnce) {
        heldOnce = true
        secondGetStarted.release()
        await heldSecondGet.pending
        return contractError('UNAVAILABLE', 503)
      }
      return HttpResponse.json<ProjectDetail>(current())
    }),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async ({ request }) => {
      postCount += 1
      const body = await request.json()
      savedBodies.push(body)
      savedUrl = (body as { targets: { url: string }[] }).targets[0]!.url
      version = postCount === 1 ? 2 : 3
      return HttpResponse.json<TargetList>({
        version,
        targets: [{ name: 'orders', url: savedUrl, kind: 'none', testAccountRef: null }],
      })
    }),
  )
  const { input } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '주문 처리 QA', level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, newUrl)
  const save = main.getByRole('button', { name: '목록 저장' })
  await input.click(save)
  await secondGetStarted.pending
  await waitFor(() => expect(postCount).toBe(1))
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  heldSecondGet.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(save).not.toHaveAttribute('aria-disabled')
  expect(url).toHaveValue(newUrl)
  await input.click(save)
  await waitFor(() => expect(postCount).toBe(2))
  expect(savedBodies[1]).toMatchObject({
    expectedVersion: 2,
    targets: [{ name: 'orders', url: newUrl, kind: 'none' }],
  })
})

test('만들기를 연달아 두 번 제출해도 프로젝트 생성 요청은 한 번이다', async () => {
  let createCount = 0
  const requested = holdResponse()
  const held = holdResponse()
  const created: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])),
    http.post(endpoint('/projects'), async () => {
      createCount += 1
      requested.release()
      await held.pending
      return HttpResponse.json<ProjectView>(created, { status: 201 })
    }),
    http.get(endpoint(`/projects/${createdId}`), () =>
      HttpResponse.json<ProjectDetail>(detail({ id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 })),
    ),
  )
  const { input } = show('/admin/projects/new')
  const main = await loadedMain()
  await main.findByRole('heading', { name: '새 프로젝트', level: 1 })
  await input.type(main.getByLabelText('이름'), '새 품질')
  await input.type(main.getByLabelText('TC 번호 앞글자'), 'NEW')
  const form = main.getByRole('button', { name: '만들기' }).closest('form')
  if (!form) throw new Error('폼을 찾지 못했습니다.')
  fireEvent.submit(form)
  fireEvent.submit(form)
  await requested.pending
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(createCount).toBe(1)
  held.release()
  await waitFor(() => expect(screen.getByRole('heading', { name: '새 품질', level: 1 })).toBeVisible())
})

test('테스트 대상 저장을 연달아 두 번 제출해도 요청은 한 번이고 실패 뒤 다시 저장할 수 있다', async () => {
  let saveCount = 0
  const requested = holdResponse()
  const held = holdResponse()
  const target = {
    name: 'orders',
    url: 'https://orders.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const item = detail({
    defaultSutUrls: { orders: target.url },
    sutTargets: { version: 1, targets: [target] },
  })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(item)),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async () => {
      saveCount += 1
      if (saveCount === 1) {
        requested.release()
        await held.pending
        return contractError('UNAVAILABLE', 503)
      }
      return HttpResponse.json<TargetList>({ version: 2, targets: [target] })
    }),
  )
  const { input } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const form = main.getByRole('button', { name: '목록 저장' }).closest('form')
  if (!form) throw new Error('폼을 찾지 못했습니다.')
  fireEvent.submit(form)
  fireEvent.submit(form)
  await requested.pending
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(saveCount).toBe(1)
  held.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  const save = main.getByRole('button', { name: '목록 저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  await input.click(save)
  await waitFor(() => expect(saveCount).toBe(2))
})

test('기본 QueryClient에서도 목록 실패·없는 프로젝트·권한 조회 실패가 한 번 요청 뒤 바로 안내된다', async () => {
  let listRequests = 0
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      listRequests += 1
      return contractError('UNAVAILABLE', 503)
    }),
  )
  show('/admin/projects', new QueryClient())
  expect(await screen.findByRole('alert')).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(listRequests).toBe(1)
  cleanup()

  let detailRequests = 0
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => {
      detailRequests += 1
      return contractError('NOT_FOUND', 404)
    }),
  )
  show(`/admin/projects/${projectId}`, new QueryClient())
  expect(await screen.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
  expect(detailRequests).toBe(1)
  cleanup()

  listRequests = 0
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      listRequests += 1
      return contractError('UNAVAILABLE', 503)
    }),
  )
  show('/admin/projects/new', new QueryClient())
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(listRequests).toBe(1)
})

test('상세 첫 조회의 일반 실패는 다시 시도로 다시 읽는다', async () => {
  let requests = 0
  const item = detail()
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => {
      requests += 1
      return requests === 1 ? contractError('UNAVAILABLE', 503) : HttpResponse.json<ProjectDetail>(item)
    }),
  )
  const { input } = show(`/admin/projects/${projectId}`, new QueryClient())
  const main = await loadedMain()
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(requests).toBe(1)
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await main.findByRole('heading', { name: item.name, level: 1 })).toBeVisible()
  expect(requests).toBe(2)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('새 프로젝트 권한 조회의 일반 실패는 다시 시도로 폼을 연다', async () => {
  let requests = 0
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      requests += 1
      return requests === 1 ? contractError('UNAVAILABLE', 503) : HttpResponse.json<ManagedProject[]>([])
    }),
  )
  const { input } = show('/admin/projects/new', new QueryClient())
  const main = await loadedMain()
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(requests).toBe(1)
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await main.findByRole('heading', { name: '프로젝트 정보', level: 2 })).toBeVisible()
  expect(requests).toBe(2)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('새 프로젝트를 만들면 사이드바 프로젝트 목록에도 반영된다', async () => {
  let listCalls = 0
  let created = false
  const createdProject: ProjectView = { id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 }
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])),
    http.get(endpoint('/projects'), () => {
      listCalls += 1
      return HttpResponse.json<ProjectView[]>(created ? [createdProject] : [])
    }),
    http.post(endpoint('/projects'), () => {
      created = true
      return HttpResponse.json<ProjectView>(createdProject, { status: 201 })
    }),
    http.get(endpoint(`/projects/${createdId}`), () =>
      HttpResponse.json<ProjectDetail>(detail({ id: createdId, key: 'NEW', name: '새 품질', tcCount: 0 })),
    ),
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  const { input } = show('/admin/projects/new', client)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '새 프로젝트', level: 1 })
  await input.type(main.getByLabelText('이름'), '새 품질')
  await input.type(main.getByLabelText('TC 번호 앞글자'), 'NEW')
  await input.click(main.getByRole('button', { name: '만들기' }))
  expect(await main.findByRole('heading', { name: '새 품질', level: 1 })).toBeVisible()
  const sidebar = screen.getByRole('navigation', { name: '사이드바' })
  const trigger = await within(sidebar).findByRole('button', { name: '새 품질 · 프로젝트 선택' })
  expect(trigger).toBeVisible()
  await input.click(trigger)
  const menu = await screen.findByRole('menu')
  expect(within(menu).getByRole('menuitemradio', { name: '새 품질' })).toBeVisible()
  expect(listCalls).toBeGreaterThanOrEqual(2)
})

test('프로젝트 이름을 바꾸면 사이드바 프로젝트 목록에도 반영된다', async () => {
  const response = holdResponse()
  const requested = holdResponse()
  let requests = 0
  let listCalls = 0
  let renamed = false
  const original: ProjectView = { id: projectId, key: 'QA', name: '주문 처리 QA', tcCount: 2 }
  const renamedProject: ProjectView = { ...original, name: '바뀐 품질' }
  server.use(
    http.get(endpoint('/projects'), () => {
      listCalls += 1
      return HttpResponse.json<ProjectView[]>(renamed ? [renamedProject] : [original])
    }),
    http.get(endpoint(`/projects/${projectId}`), () =>
      HttpResponse.json<ProjectDetail>(detail({ name: renamed ? '바뀐 품질' : original.name })),
    ),
    http.post(endpoint(`/projects/${projectId}`), async () => {
      requests += 1
      requested.release()
      await response.pending
      renamed = true
      return HttpResponse.json<ProjectDetail>(detail({ name: '바뀐 품질' }))
    }),
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  })
  const { input } = show(`/admin/projects/${projectId}`, client)
  const main = await loadedMain()
  await main.findByRole('heading', { name: original.name, level: 1 })
  expect(document.title).toBe('주문 처리 QA | qarness')
  const sidebar = screen.getByRole('navigation', { name: '사이드바' })
  expect(await within(sidebar).findByRole('button', { name: `${original.name} · 프로젝트 선택` })).toBeVisible()
  await input.clear(main.getByLabelText('프로젝트 이름'))
  await input.type(main.getByLabelText('프로젝트 이름'), '바뀐 품질')
  const save = main.getByRole('button', { name: '프로젝트 이름 저장' })
  save.focus()
  await input.keyboard('{Enter}')
  await requested.pending
  try {
    await waitFor(() => expect(save).toHaveAttribute('aria-disabled', 'true'))
    expect(save).toHaveFocus()
    await input.keyboard('{Enter}')
  } finally {
    response.release()
  }
  expect(await screen.findByText('프로젝트 이름을 저장했습니다.')).toBeVisible()
  expect(save).toHaveFocus()
  expect(requests).toBe(1)
  const trigger = await within(sidebar).findByRole('button', { name: '바뀐 품질 · 프로젝트 선택' })
  expect(document.title).toBe('바뀐 품질 | qarness')
  expect(trigger).toBeVisible()
  await input.click(trigger)
  const menu = await screen.findByRole('menu')
  expect(within(menu).getByRole('menuitemradio', { name: '바뀐 품질' })).toBeVisible()
  expect(listCalls).toBeGreaterThanOrEqual(2)
})

test('테스트 대상을 편집하는 중 새 버전이 반영된 뒤 저장하면 편집을 시작한 버전과 입력을 보낸다', async () => {
  let version = 1
  let savedTargets = [
    { name: 'orders', url: 'https://old.example.invalid', kind: 'none' as const, testAccountRef: null },
  ]
  let savedBody: unknown
  const current = () =>
    detail({
      defaultSutUrls: { orders: savedTargets[0]!.url },
      sutTargets: { version, targets: savedTargets },
    })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(current())),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async ({ request }) => {
      savedBody = await request.json()
      return HttpResponse.json<TargetList>({ version: version + 1, targets: savedTargets })
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '주문 처리 QA', level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, 'https://edited.example.invalid')

  version = 2
  savedTargets = [{ name: 'orders', url: 'https://latest.example.invalid', kind: 'none', testAccountRef: null }]
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  await waitFor(() =>
    expect(
      queryClient.getQueryData<ProjectDetail>(projectDetail(admin.id, projectId).queryKey)?.sutTargets?.version,
    ).toBe(2),
  )
  expect(url).toHaveValue('https://edited.example.invalid')

  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await waitFor(() => expect(savedBody).toBeDefined())
  expect(savedBody).toEqual({
    expectedVersion: 1,
    targets: [{ name: 'orders', url: 'https://edited.example.invalid', kind: 'none', testAccountRef: null }],
  })
})

test('테스트 대상을 편집하지 않았으면 다시 읽은 목록과 버전을 보여 주고 그 버전으로 저장한다', async () => {
  let version = 1
  let savedTargets = [
    { name: 'orders', url: 'https://old.example.invalid', kind: 'none' as const, testAccountRef: null },
  ]
  let savedBody: unknown
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () =>
      HttpResponse.json<ProjectDetail>(
        detail({
          defaultSutUrls: { orders: savedTargets[0]!.url },
          sutTargets: { version, targets: savedTargets },
        }),
      ),
    ),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async ({ request }) => {
      savedBody = await request.json()
      return HttpResponse.json<TargetList>({ version: version + 1, targets: savedTargets })
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '주문 처리 QA', level: 1 })
  expect(main.getByLabelText('SUT 주소')).toHaveValue('https://old.example.invalid')

  version = 2
  savedTargets = [{ name: 'orders', url: 'https://latest.example.invalid', kind: 'none', testAccountRef: null }]
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  await waitFor(() =>
    expect(
      queryClient.getQueryData<ProjectDetail>(projectDetail(admin.id, projectId).queryKey)?.sutTargets?.version,
    ).toBe(2),
  )
  expect(main.getByLabelText('SUT 주소')).toHaveValue('https://latest.example.invalid')

  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await waitFor(() => expect(savedBody).toBeDefined())
  expect(savedBody).toEqual({
    expectedVersion: 2,
    targets: [{ name: 'orders', url: 'https://latest.example.invalid', kind: 'none', testAccountRef: null }],
  })
})

test('테스트 대상 저장이 충돌하면 입력을 유지하고 편집과 저장을 막으며 다시 불러오기 버튼으로 초점을 옮긴다', async () => {
  let postCount = 0
  const item = detail({
    defaultSutUrls: { orders: 'https://orders.example.invalid' },
    sutTargets: {
      version: 1,
      targets: [{ name: 'orders', url: 'https://orders.example.invalid', kind: 'none', testAccountRef: null }],
    },
  })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(item)),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), () => {
      postCount += 1
      return contractError('STALE_REVISION', 409)
    }),
  )
  const { input } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, 'https://edited.example.invalid')
  const save = main.getByRole('button', { name: '목록 저장' })
  await input.click(save)

  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('저장 충돌')
  expect(alert).toHaveTextContent(
    '다른 곳에서 테스트 대상 목록을 바꿨습니다. 최신 목록을 불러오면 이 화면에서 입력한 변경 사항이 모두 사라집니다.',
  )
  const reload = within(alert).getByRole('button', { name: '최신 목록 다시 불러오기' })
  expect(reload).toHaveFocus()
  expect(main.getAllByLabelText('대상 이름')).toHaveLength(1)
  expect(url).toHaveValue('https://edited.example.invalid')
  expect(url).toHaveAttribute('readonly')
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(main.getByRole('button', { name: '대상 추가' })).toHaveAttribute('aria-disabled', 'true')
  expect(main.getByRole('button', { name: '테스트 대상 1 제거' })).toHaveAttribute('aria-disabled', 'true')
  const account = main.getByRole('combobox', { name: '테스트 계정' })
  expect(account).toHaveAttribute('aria-disabled', 'true')
  expect(account).toHaveClass('aria-disabled:opacity-50')
  await input.click(account)
  expect(screen.queryByRole('listbox', { name: '테스트 계정' })).not.toBeInTheDocument()

  await input.type(url, 'x')
  expect(url).toHaveValue('https://edited.example.invalid')
  await input.click(main.getByRole('button', { name: '대상 추가' }))
  expect(main.getAllByLabelText('대상 이름')).toHaveLength(1)
  await input.click(main.getByRole('button', { name: '테스트 대상 1 제거' }))
  expect(main.getAllByLabelText('대상 이름')).toHaveLength(1)
  await input.click(save)
  expect(postCount).toBe(1)
})

test('테스트 대상 저장이 충돌했을 때 사용자가 옮긴 초점은 다시 불러오기 버튼으로 빼앗지 않는다', async () => {
  const requested = holdResponse()
  const held = holdResponse()
  const item = detail({
    defaultSutUrls: { orders: 'https://orders.example.invalid' },
    sutTargets: {
      version: 1,
      targets: [{ name: 'orders', url: 'https://orders.example.invalid', kind: 'none', testAccountRef: null }],
    },
  })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(item)),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async () => {
      requested.release()
      await held.pending
      return contractError('STALE_REVISION', 409)
    }),
  )
  const { input } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, 'https://edited.example.invalid')
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await requested.pending
  const projectName = main.getByLabelText('프로젝트 이름')
  await input.click(projectName)
  held.release()
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('저장 충돌')
  expect(projectName).toHaveFocus()
  expect(within(alert).getByRole('button', { name: '최신 목록 다시 불러오기' })).not.toHaveFocus()
})

test('테스트 대상 충돌에서 최신 목록을 다시 불러오면 목록을 바꾸고 잠금을 풀며 제목으로 초점을 옮긴다', async () => {
  let phase: 'initial' | 'latest' = 'initial'
  let postCount = 0
  const initialTarget = {
    name: 'orders',
    url: 'https://orders.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const latestTarget = {
    name: 'orders',
    url: 'https://latest.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const current = () =>
    detail({
      defaultSutUrls: { orders: phase === 'initial' ? initialTarget.url : latestTarget.url },
      sutTargets:
        phase === 'initial' ? { version: 1, targets: [initialTarget] } : { version: 2, targets: [latestTarget] },
    })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(current())),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), () => {
      postCount += 1
      if (postCount === 1) return contractError('STALE_REVISION', 409)
      return HttpResponse.json<TargetList>({ version: 3, targets: [latestTarget] })
    }),
  )
  const { input } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '주문 처리 QA', level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, 'https://edited.example.invalid')
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  const alert = await screen.findByRole('alert')
  const reload = within(alert).getByRole('button', { name: '최신 목록 다시 불러오기' })
  expect(reload).toHaveFocus()

  phase = 'latest'
  await input.click(reload)
  await waitFor(() => expect(screen.queryByText('저장 충돌')).not.toBeInTheDocument())
  expect(main.getByLabelText('SUT 주소')).toHaveValue('https://latest.example.invalid')
  const heading = main.getByRole('heading', { name: '테스트 대상', level: 2 })
  expect(heading).toHaveFocus()
  expect(main.getByLabelText('SUT 주소')).not.toHaveAttribute('readonly')
  const save = main.getByRole('button', { name: '목록 저장' })
  expect(save).not.toHaveAttribute('aria-disabled')
})

test('테스트 대상 충돌에서 최신 목록 불러오기가 실패하면 오류를 보이고 다시 시도해 성공하면 새 버전으로 저장한다', async () => {
  let phase: 'initial' | 'fail' | 'latest' = 'initial'
  let postCount = 0
  let savedBody: unknown
  const initialTarget = {
    name: 'orders',
    url: 'https://orders.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const latestTarget = {
    name: 'orders',
    url: 'https://latest.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const current = () =>
    detail({
      defaultSutUrls: { orders: phase === 'latest' ? latestTarget.url : initialTarget.url },
      sutTargets:
        phase === 'latest' ? { version: 2, targets: [latestTarget] } : { version: 1, targets: [initialTarget] },
    })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => {
      if (phase === 'fail') return contractError('UNAVAILABLE', 503)
      return HttpResponse.json<ProjectDetail>(current())
    }),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async ({ request }) => {
      postCount += 1
      savedBody = await request.json()
      if (postCount === 1) return contractError('STALE_REVISION', 409)
      return HttpResponse.json<TargetList>({ version: 3, targets: [latestTarget] })
    }),
  )
  const { input } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '주문 처리 QA', level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, 'https://edited.example.invalid')
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  const alert = await screen.findByRole('alert')
  const reload = within(alert).getByRole('button', { name: '최신 목록 다시 불러오기' })

  phase = 'fail'
  await input.click(reload)
  expect(await within(alert).findByText('최신 목록을 불러오지 못했습니다.')).toBeVisible()
  expect(url).toHaveValue('https://edited.example.invalid')
  expect(url).toHaveAttribute('readonly')
  expect(reload).not.toHaveAttribute('aria-disabled')
  expect(main.getByRole('button', { name: '목록 저장' })).toHaveAttribute('aria-disabled', 'true')

  phase = 'latest'
  await input.click(reload)
  await waitFor(() => expect(screen.queryByText('저장 충돌')).not.toBeInTheDocument())
  expect(main.getByLabelText('SUT 주소')).toHaveValue('https://latest.example.invalid')
  expect(main.getByRole('heading', { name: '테스트 대상', level: 2 })).toHaveFocus()
  expect(main.getByLabelText('SUT 주소')).not.toHaveAttribute('readonly')
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await waitFor(() => expect(postCount).toBe(2))
  expect(savedBody).toEqual({
    expectedVersion: 2,
    targets: [{ name: 'orders', url: 'https://latest.example.invalid', kind: 'none', testAccountRef: null }],
  })
})

test('테스트 대상 충돌 뒤 배경에서 최신 목록을 읽어도 다시 불러오기 전에는 입력과 잠금을 유지한다', async () => {
  let phase: 'initial' | 'latest' = 'initial'
  let postCount = 0
  const initialTarget = {
    name: 'orders',
    url: 'https://orders.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const latestTarget = {
    name: 'orders',
    url: 'https://latest.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const current = () =>
    detail({
      defaultSutUrls: { orders: phase === 'initial' ? initialTarget.url : latestTarget.url },
      sutTargets:
        phase === 'initial' ? { version: 1, targets: [initialTarget] } : { version: 2, targets: [latestTarget] },
    })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(current())),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), () => {
      postCount += 1
      if (postCount === 1) {
        phase = 'latest'
        return contractError('STALE_REVISION', 409)
      }
      return HttpResponse.json<TargetList>({ version: 3, targets: [latestTarget] })
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '주문 처리 QA', level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, 'https://edited.example.invalid')
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('저장 충돌')

  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  await waitFor(() =>
    expect(
      queryClient.getQueryData<ProjectDetail>(projectDetail(admin.id, projectId).queryKey)?.sutTargets?.version,
    ).toBe(2),
  )
  expect(url).toHaveValue('https://edited.example.invalid')
  expect(url).toHaveAttribute('readonly')
  expect(main.getByRole('button', { name: '목록 저장' })).toHaveAttribute('aria-disabled', 'true')
  expect(within(alert).getByRole('button', { name: '최신 목록 다시 불러오기' })).toBeVisible()
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  expect(postCount).toBe(1)

  await input.click(within(alert).getByRole('button', { name: '최신 목록 다시 불러오기' }))
  await waitFor(() => expect(screen.queryByText('저장 충돌')).not.toBeInTheDocument())
  expect(main.getByLabelText('SUT 주소')).toHaveValue('https://latest.example.invalid')
})

test.each([
  {
    code: 'FORBIDDEN',
    status: 403,
    message: '이 화면에 접근할 권한이 없습니다.',
  },
  {
    code: 'NOT_FOUND',
    status: 404,
    message: '프로젝트를 찾을 수 없습니다.',
  },
])(
  '상세 다시 읽기가 $code 뒤 503이어도 옛 내용과 폼을 숨기고 다시 성공하면 보여 준다',
  async ({ code, status, message }) => {
    let phase: 'initial' | 'denied' | 'unavailable' | 'restored' = 'initial'
    let requests = 0
    const item = detail({
      defaultSutUrls: { orders: 'https://orders.example.invalid' },
      sutTargets: {
        version: 1,
        targets: [{ name: 'orders', url: 'https://orders.example.invalid', kind: 'none', testAccountRef: null }],
      },
    })
    const restored = detail({
      name: '복구된 품질',
      defaultSutUrls: { orders: 'https://recovered.example.invalid' },
      sutTargets: {
        version: 2,
        targets: [{ name: 'orders', url: 'https://recovered.example.invalid', kind: 'none', testAccountRef: null }],
      },
    })
    server.use(
      http.get(endpoint(`/projects/${projectId}`), () => {
        requests += 1
        if (phase === 'initial') return HttpResponse.json<ProjectDetail>(item)
        if (phase === 'denied') return contractError(code, status)
        if (phase === 'unavailable') return contractError('UNAVAILABLE', 503)
        return HttpResponse.json<ProjectDetail>(restored)
      }),
    )
    const { input, queryClient } = show(`/admin/projects/${projectId}`)
    const main = await loadedMain()
    await main.findByRole('heading', { name: item.name, level: 1 })
    expect(main.getByLabelText('SUT 주소')).toHaveValue('https://orders.example.invalid')

    phase = 'denied'
    void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    expect(main.queryByRole('heading', { name: item.name, level: 1 })).not.toBeInTheDocument()
    expect(main.queryByLabelText('SUT 주소')).not.toBeInTheDocument()

    phase = 'unavailable'
    void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.'),
    )
    expect(requests).toBe(3)
    expect(main.queryByRole('heading', { name: item.name, level: 1 })).not.toBeInTheDocument()
    expect(main.queryByLabelText('SUT 주소')).not.toBeInTheDocument()
    expect(main.getByRole('button', { name: '다시 시도' })).toBeVisible()

    phase = 'restored'
    await input.click(main.getByRole('button', { name: '다시 시도' }))
    expect(await main.findByRole('heading', { name: restored.name, level: 1 })).toBeVisible()
    expect(main.getByLabelText('SUT 주소')).toHaveValue('https://recovered.example.invalid')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  },
)

test('상세에서 접근 거절 뒤 다른 화면에 갔다 돌아와 다시 읽기가 503이어도 옛 내용을 보이지 않는다', async () => {
  let phase: 'initial' | 'denied' | 'unavailable' = 'initial'
  let detailRequests = 0
  const item = detail({
    defaultSutUrls: { orders: 'https://orders.example.invalid' },
    sutTargets: {
      version: 1,
      targets: [{ name: 'orders', url: 'https://orders.example.invalid', kind: 'none', testAccountRef: null }],
    },
  })
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([managed({ name: item.name })])),
    http.get(endpoint(`/projects/${projectId}`), () => {
      detailRequests += 1
      if (phase === 'initial') return HttpResponse.json<ProjectDetail>(item)
      if (phase === 'denied') return contractError('FORBIDDEN', 403)
      return contractError('UNAVAILABLE', 503)
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  phase = 'denied'
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  expect(main.queryByLabelText('SUT 주소')).not.toBeInTheDocument()

  await input.click(main.getByRole('link', { name: '프로젝트' }))
  expect(await main.findByRole('rowheader', { name: item.name })).toBeVisible()
  phase = 'unavailable'
  await input.click(main.getByRole('link', { name: item.name }))
  await waitFor(() => expect(detailRequests).toBeGreaterThanOrEqual(3))
  await waitFor(() =>
    expect(queryClient.getQueryState(projectDetail(admin.id, projectId).queryKey)?.fetchStatus).toBe('idle'),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(main.queryByRole('heading', { name: item.name, level: 1 })).not.toBeInTheDocument()
  expect(main.queryByLabelText('SUT 주소')).not.toBeInTheDocument()
})

test('거절 없이 상세 다시 읽기만 503이어도 편집 중 입력과 내용을 유지한다', async () => {
  let phase: 'initial' | 'unavailable' = 'initial'
  const item = detail({
    defaultSutUrls: { orders: 'https://orders.example.invalid' },
    sutTargets: {
      version: 1,
      targets: [{ name: 'orders', url: 'https://orders.example.invalid', kind: 'none', testAccountRef: null }],
    },
  })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () =>
      phase === 'initial' ? HttpResponse.json<ProjectDetail>(item) : contractError('UNAVAILABLE', 503),
    ),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, 'https://edited.example.invalid')
  phase = 'unavailable'
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(main.getByRole('heading', { name: item.name, level: 1 })).toBeVisible()
  expect(main.getByLabelText('SUT 주소')).toHaveValue('https://edited.example.invalid')
  expect(main.getByRole('button', { name: '목록 저장' })).toBeVisible()
})

test('테스트 대상 저장 중 화면을 떠나도 성공하면 상세와 목록 캐시를 갱신한다', async () => {
  const requested = holdResponse()
  const held = holdResponse()
  let listRequests = 0
  const oldTarget = { name: 'orders', url: 'https://old.example.invalid', kind: 'none' as const, testAccountRef: null }
  const newTarget = { name: 'orders', url: 'https://new.example.invalid', kind: 'none' as const, testAccountRef: null }
  const item = detail({
    defaultSutUrls: { orders: oldTarget.url },
    sutTargets: { version: 1, targets: [oldTarget] },
  })
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      listRequests += 1
      return HttpResponse.json<ManagedProject[]>([managed({ defaultSutUrls: { orders: newTarget.url } })])
    }),
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(item)),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async () => {
      requested.release()
      await held.pending
      return HttpResponse.json<TargetList>({ version: 2, targets: [newTarget] })
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, newTarget.url)
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await requested.pending
  await input.click(main.getByRole('link', { name: '프로젝트' }))
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  expect(await main.findByRole('rowheader', { name: item.name })).toBeVisible()
  const requestsBefore = listRequests
  held.release()
  await waitFor(() =>
    expect(
      queryClient.getQueryData<ProjectDetail>(projectDetail(admin.id, projectId).queryKey)?.sutTargets?.version,
    ).toBe(2),
  )
  await waitFor(() => expect(listRequests).toBeGreaterThan(requestsBefore))
})

test('테스트 대상 저장이 충돌한 뒤 화면을 떠나 있어도 상세 조회를 무효화한다', async () => {
  const requested = holdResponse()
  const held = holdResponse()
  const item = detail({
    defaultSutUrls: { orders: 'https://orders.example.invalid' },
    sutTargets: {
      version: 1,
      targets: [{ name: 'orders', url: 'https://orders.example.invalid', kind: 'none', testAccountRef: null }],
    },
  })
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([managed({ name: item.name })])),
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(item)),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async () => {
      requested.release()
      await held.pending
      return contractError('STALE_REVISION', 409)
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await requested.pending
  await input.click(main.getByRole('link', { name: '프로젝트' }))
  expect(await main.findByRole('rowheader', { name: item.name })).toBeVisible()
  const key = projectDetail(admin.id, projectId).queryKey
  expect(queryClient.getQueryState(key)?.isInvalidated).toBe(false)
  held.release()
  await waitFor(() => expect(queryClient.getQueryState(key)?.isInvalidated).toBe(true))
})

test('최신 목록 다시 불러오기 중 다른 입력으로 옮긴 초점은 성공해도 빼앗지 않는다', async () => {
  let phase: 'initial' | 'reloading' = 'initial'
  const requested = holdResponse()
  const held = holdResponse()
  const item = detail({
    defaultSutUrls: { orders: 'https://orders.example.invalid' },
    sutTargets: {
      version: 1,
      targets: [{ name: 'orders', url: 'https://orders.example.invalid', kind: 'none', testAccountRef: null }],
    },
  })
  const latestTarget = {
    name: 'orders',
    url: 'https://latest.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  server.use(
    http.get(endpoint(`/projects/${projectId}`), async () => {
      if (phase === 'initial') return HttpResponse.json<ProjectDetail>(item)
      requested.release()
      await held.pending
      return HttpResponse.json<ProjectDetail>(
        detail({
          defaultSutUrls: { orders: latestTarget.url },
          sutTargets: { version: 2, targets: [latestTarget] },
        }),
      )
    }),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), () => contractError('STALE_REVISION', 409)),
  )
  const { input } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  const alert = await screen.findByRole('alert')
  const reload = within(alert).getByRole('button', { name: '최신 목록 다시 불러오기' })
  phase = 'reloading'
  await input.click(reload)
  await requested.pending
  const projectName = main.getByLabelText('프로젝트 이름')
  await input.click(projectName)
  held.release()
  await waitFor(() => expect(main.getByLabelText('SUT 주소')).toHaveValue('https://latest.example.invalid'))
  expect(projectName).toHaveFocus()
  expect(main.getByRole('heading', { name: '테스트 대상', level: 2 })).not.toHaveFocus()
})

test('새 프로젝트 화면은 권한 조회가 403 뒤 503이어도 폼을 숨기고 성공하면 연다', async () => {
  let phase: 'initial' | 'denied' | 'unavailable' | 'restored' = 'initial'
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      if (phase === 'initial' || phase === 'restored') return HttpResponse.json<ManagedProject[]>([])
      if (phase === 'denied') return contractError('FORBIDDEN', 403)
      return contractError('UNAVAILABLE', 503)
    }),
  )
  const { input, queryClient } = show('/admin/projects/new')
  const main = await loadedMain()
  expect(await main.findByRole('heading', { name: '프로젝트 정보', level: 2 })).toBeVisible()
  expect(main.getByLabelText('이름')).toBeVisible()
  phase = 'denied'
  void queryClient.invalidateQueries({ queryKey: managedProjects(admin.id).queryKey })
  expect(await main.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  expect(main.queryByRole('heading', { name: '프로젝트 정보', level: 2 })).not.toBeInTheDocument()
  expect(main.queryByLabelText('이름')).not.toBeInTheDocument()
  phase = 'unavailable'
  void queryClient.invalidateQueries({ queryKey: managedProjects(admin.id).queryKey })
  await waitFor(() => expect(main.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.'))
  expect(main.queryByRole('heading', { name: '프로젝트 정보', level: 2 })).not.toBeInTheDocument()
  expect(main.queryByLabelText('이름')).not.toBeInTheDocument()
  phase = 'restored'
  await input.click(main.getByRole('button', { name: '다시 시도' }))
  expect(await main.findByRole('heading', { name: '프로젝트 정보', level: 2 })).toBeVisible()
  expect(main.queryByRole('alert')).not.toBeInTheDocument()
})

test('프로젝트 상세에서 다른 프로젝트로 바로 바뀌면 테스트 대상 초안을 새 프로젝트로 저장하지 않는다', async () => {
  const aTarget = { name: 'orders', url: 'https://a.example.invalid', kind: 'none' as const, testAccountRef: null }
  const bTarget = { name: 'billing', url: 'https://b.example.invalid', kind: 'none' as const, testAccountRef: null }
  const itemA = detail({
    id: projectId,
    name: '주문 처리 QA',
    defaultSutUrls: { orders: aTarget.url },
    sutTargets: { version: 1, targets: [aTarget] },
  })
  const itemB = detail({
    id: secondProjectId,
    key: 'PAY',
    name: '결제 QA',
    defaultSutUrls: { billing: bTarget.url },
    sutTargets: { version: 4, targets: [bTarget] },
  })
  let savedId = ''
  let savedBody: unknown
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(itemA)),
    http.get(endpoint(`/projects/${secondProjectId}`), () => HttpResponse.json<ProjectDetail>(itemB)),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async ({ request }) => {
      savedId = projectId
      savedBody = await request.json()
      return HttpResponse.json<TargetList>({ version: 2, targets: [aTarget] })
    }),
    http.post(endpoint(`/projects/${secondProjectId}/sut-targets`), async ({ request }) => {
      savedId = secondProjectId
      savedBody = await request.json()
      return HttpResponse.json<TargetList>({ version: 5, targets: [bTarget] })
    }),
  )
  const { input, router } = show(`/admin/projects/${secondProjectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: itemB.name, level: 1 })
  act(() => {
    void router.navigate({ to: '/admin/projects/$projectId', params: { projectId } })
  })
  await main.findByRole('heading', { name: itemA.name, level: 1 })
  const url = main.getByLabelText('SUT 주소')
  await input.clear(url)
  await input.type(url, 'https://a-edited.example.invalid')
  act(() => {
    void router.navigate({ to: '/admin/projects/$projectId', params: { projectId: secondProjectId } })
  })
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await main.findByRole('heading', { name: itemB.name, level: 1 })
  expect(main.getByLabelText('SUT 주소')).toHaveValue(bTarget.url)
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await waitFor(() => expect(savedBody).toBeDefined())
  expect(savedId).toBe(secondProjectId)
  expect(savedBody).toEqual({ expectedVersion: 4, targets: [bTarget] })
})

test('프로젝트 상세에서 다른 프로젝트로 바로 바뀌면 이름 저장 안내를 남기지 않는다', async () => {
  const itemA = detail({ id: projectId, name: '주문 처리 QA' })
  const itemB = detail({ id: secondProjectId, key: 'PAY', name: '결제 QA' })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(itemA)),
    http.get(endpoint(`/projects/${secondProjectId}`), () => HttpResponse.json<ProjectDetail>(itemB)),
    http.post(endpoint(`/projects/${projectId}`), () => contractError('UNAVAILABLE', 503)),
  )
  const { input, router } = show(`/admin/projects/${secondProjectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: itemB.name, level: 1 })
  act(() => {
    void router.navigate({ to: '/admin/projects/$projectId', params: { projectId } })
  })
  await main.findByRole('heading', { name: itemA.name, level: 1 })
  const name = main.getByLabelText('프로젝트 이름')
  await input.clear(name)
  await input.type(name, '바뀐 품질')
  await input.click(main.getByRole('button', { name: '프로젝트 이름 저장' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  act(() => {
    void router.navigate({ to: '/admin/projects/$projectId', params: { projectId: secondProjectId } })
  })
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await main.findByRole('heading', { name: itemB.name, level: 1 })
  expect(main.queryByRole('alert')).not.toBeInTheDocument()
  expect(main.getByLabelText('프로젝트 이름')).toHaveValue(itemB.name)
})

test('프로젝트 이름 저장 중 403으로 숨겨진 뒤 저장이 성공하고 다음 조회가 503이어도 옛 내용을 보이지 않는다', async () => {
  const renameStarted = holdResponse()
  const renameHeld = holdResponse()
  const nextStarted = holdResponse()
  const nextHeld = holdResponse()
  let phase: 'initial' | 'denied' | 'unavailable' | 'restored' = 'initial'
  const item = detail({
    defaultSutUrls: { orders: 'https://orders.example.invalid' },
    sutTargets: {
      version: 1,
      targets: [{ name: 'orders', url: 'https://orders.example.invalid', kind: 'none', testAccountRef: null }],
    },
  })
  const renamed = detail({ ...item, name: '바뀐 품질' })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), async () => {
      if (phase === 'initial') return HttpResponse.json<ProjectDetail>(item)
      if (phase === 'denied') return contractError('FORBIDDEN', 403)
      if (phase === 'unavailable') {
        nextStarted.release()
        await nextHeld.pending
        return contractError('UNAVAILABLE', 503)
      }
      return HttpResponse.json<ProjectDetail>(renamed)
    }),
    http.post(endpoint(`/projects/${projectId}`), async () => {
      renameStarted.release()
      await renameHeld.pending
      return HttpResponse.json<ProjectDetail>(renamed)
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const name = main.getByLabelText('프로젝트 이름')
  await input.clear(name)
  await input.type(name, '바뀐 품질')
  await input.click(main.getByRole('button', { name: '프로젝트 이름 저장' }))
  await renameStarted.pending
  phase = 'denied'
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  expect(main.queryByRole('heading', { name: item.name, level: 1 })).not.toBeInTheDocument()
  expect(main.queryByLabelText('프로젝트 이름')).not.toBeInTheDocument()

  phase = 'unavailable'
  renameHeld.release()
  expect(await screen.findByRole('status')).toHaveTextContent('프로젝트를 불러오는 중')
  expect(main.queryByRole('heading', { name: item.name, level: 1 })).not.toBeInTheDocument()
  expect(main.queryByRole('heading', { name: renamed.name, level: 1 })).not.toBeInTheDocument()
  expect(main.queryByLabelText('프로젝트 이름')).not.toBeInTheDocument()

  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  await nextStarted.pending
  nextHeld.release()
  await waitFor(() =>
    expect(screen.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.'),
  )
  expect(main.queryByRole('heading', { name: renamed.name, level: 1 })).not.toBeInTheDocument()
  expect(main.queryByLabelText('프로젝트 이름')).not.toBeInTheDocument()

  phase = 'restored'
  await input.click(main.getByRole('button', { name: '다시 시도' }))
  expect(await main.findByRole('heading', { name: renamed.name, level: 1 })).toBeVisible()
  expect(main.getByLabelText('프로젝트 이름')).toHaveValue(renamed.name)
})

test('테스트 대상 저장 중 403으로 숨겨진 뒤 저장이 성공하고 다음 조회가 503이어도 옛 내용을 보이지 않는다', async () => {
  const saveStarted = holdResponse()
  const saveHeld = holdResponse()
  const nextStarted = holdResponse()
  const nextHeld = holdResponse()
  let phase: 'initial' | 'denied' | 'unavailable' | 'restored' = 'initial'
  const oldTarget = {
    name: 'orders',
    url: 'https://orders.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const savedTarget = {
    name: 'orders',
    url: 'https://saved.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const item = detail({
    defaultSutUrls: { orders: oldTarget.url },
    sutTargets: { version: 1, targets: [oldTarget] },
  })
  const saved = detail({
    defaultSutUrls: { orders: savedTarget.url },
    sutTargets: { version: 2, targets: [savedTarget] },
  })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), async () => {
      if (phase === 'initial') return HttpResponse.json<ProjectDetail>(item)
      if (phase === 'denied') return contractError('FORBIDDEN', 403)
      if (phase === 'unavailable') {
        nextStarted.release()
        await nextHeld.pending
        return contractError('UNAVAILABLE', 503)
      }
      return HttpResponse.json<ProjectDetail>(saved)
    }),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async () => {
      saveStarted.release()
      await saveHeld.pending
      return HttpResponse.json<TargetList>({ version: 2, targets: [savedTarget] })
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await saveStarted.pending
  phase = 'denied'
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  expect(main.queryByLabelText('SUT 주소')).not.toBeInTheDocument()

  phase = 'unavailable'
  saveHeld.release()
  await nextStarted.pending
  expect(await screen.findByRole('status')).toHaveTextContent('프로젝트를 불러오는 중')
  expect(main.queryByRole('heading', { name: item.name, level: 1 })).not.toBeInTheDocument()
  expect(main.queryByLabelText('SUT 주소')).not.toBeInTheDocument()

  nextHeld.release()
  await waitFor(() =>
    expect(screen.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.'),
  )
  expect(main.queryByLabelText('SUT 주소')).not.toBeInTheDocument()

  phase = 'restored'
  await input.click(main.getByRole('button', { name: '다시 시도' }))
  expect(await main.findByRole('heading', { name: saved.name, level: 1 })).toBeVisible()
  expect(main.getByLabelText('SUT 주소')).toHaveValue(savedTarget.url)
})

test('목록 화면에서 관리 프로젝트 조회가 403과 503으로 실패한 뒤 새 프로젝트 화면으로 가도 폼을 보이지 않는다', async () => {
  let phase: 'initial' | 'denied' | 'unavailable' = 'initial'
  server.use(
    http.get(endpoint('/admin/projects'), () => {
      if (phase === 'initial') return HttpResponse.json<ManagedProject[]>([])
      if (phase === 'denied') return contractError('FORBIDDEN', 403)
      return contractError('UNAVAILABLE', 503)
    }),
  )
  const { queryClient, router } = show('/admin/projects')
  const main = await loadedMain()
  expect(await screen.findByRole('heading', { name: '아직 프로젝트가 없습니다.', level: 2 })).toBeVisible()
  phase = 'denied'
  void queryClient.invalidateQueries({ queryKey: managedProjects(admin.id).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('접근 권한이 없습니다.')
  phase = 'unavailable'
  void queryClient.invalidateQueries({ queryKey: managedProjects(admin.id).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('목록을 불러오지 못했습니다.')
  act(() => {
    void router.navigate({ to: '/admin/projects/new' })
  })
  expect(await main.findByRole('heading', { name: '새 프로젝트', level: 1 })).toBeVisible()
  await waitFor(() => expect(main.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.'))
  expect(main.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(main.queryByRole('heading', { name: '프로젝트 정보', level: 2 })).not.toBeInTheDocument()
  expect(main.queryByLabelText('이름')).not.toBeInTheDocument()
})

test('테스트 대상 저장 응답보다 캐시의 버전이 새로우면 늦은 응답으로 캐시를 되돌리지 않고 무효화한다', async () => {
  const saveStarted = holdResponse()
  const saveHeld = holdResponse()
  const afterStarted = holdResponse()
  const afterHeld = holdResponse()
  let phase: 'initial' | 'background' | 'afterSave' = 'initial'
  const oldTarget = {
    name: 'orders',
    url: 'https://orders.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const responseTarget = {
    name: 'orders',
    url: 'https://response.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const newerTarget = {
    name: 'orders',
    url: 'https://newer.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const current = (version: number, target: typeof oldTarget) =>
    detail({
      defaultSutUrls: { orders: target.url },
      sutTargets: { version, targets: [target] },
    })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), async () => {
      if (phase === 'initial') return HttpResponse.json<ProjectDetail>(current(1, oldTarget))
      if (phase === 'background') return HttpResponse.json<ProjectDetail>(current(3, newerTarget))
      afterStarted.release()
      await afterHeld.pending
      return HttpResponse.json<ProjectDetail>(current(3, newerTarget))
    }),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async () => {
      saveStarted.release()
      await saveHeld.pending
      return HttpResponse.json<TargetList>({ version: 2, targets: [responseTarget] })
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: '주문 처리 QA', level: 1 })
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await saveStarted.pending
  phase = 'background'
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  await waitFor(() =>
    expect(
      queryClient.getQueryData<ProjectDetail>(projectDetail(admin.id, projectId).queryKey)?.sutTargets?.version,
    ).toBe(3),
  )
  phase = 'afterSave'
  saveHeld.release()
  await afterStarted.pending
  expect(queryClient.getQueryData<ProjectDetail>(projectDetail(admin.id, projectId).queryKey)?.sutTargets).toEqual({
    version: 3,
    targets: [newerTarget],
  })
  afterHeld.release()
  await waitFor(() =>
    expect(queryClient.getQueryState(projectDetail(admin.id, projectId).queryKey)?.fetchStatus).toBe('idle'),
  )
})

test('이름 저장 응답의 테스트 대상이 캐시보다 오래됐으면 더 새 목록과 주소를 유지하고 목록을 무효화한다', async () => {
  const renameStarted = holdResponse()
  const renameHeld = holdResponse()
  let phase: 'initial' | 'newer' = 'initial'
  let projectListCalls = 0
  const oldTarget = { name: 'orders', url: 'https://old.example.invalid', kind: 'none' as const, testAccountRef: null }
  const newerTarget = {
    name: 'orders',
    url: 'https://newer.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const item = detail({
    defaultSutUrls: { orders: oldTarget.url },
    sutTargets: { version: 1, targets: [oldTarget] },
  })
  const newer = detail({
    defaultSutUrls: { orders: newerTarget.url },
    sutTargets: { version: 2, targets: [newerTarget] },
  })
  const renamed = detail({ ...item, name: '바뀐 품질' })
  let renameDone = false
  server.use(
    http.get(endpoint('/projects'), () => {
      projectListCalls += 1
      return HttpResponse.json<ProjectView[]>([{ id: projectId, key: 'QA', name: '주문 처리 QA', tcCount: 2 }])
    }),
    http.get(endpoint(`/projects/${projectId}`), () =>
      HttpResponse.json<ProjectDetail>(
        phase === 'initial' ? item : renameDone ? { ...newer, name: '바뀐 품질' } : newer,
      ),
    ),
    http.post(endpoint(`/projects/${projectId}`), async () => {
      renameStarted.release()
      await renameHeld.pending
      renameDone = true
      return HttpResponse.json<ProjectDetail>(renamed)
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const name = main.getByLabelText('프로젝트 이름')
  await input.clear(name)
  await input.type(name, '바뀐 품질')
  await input.click(main.getByRole('button', { name: '프로젝트 이름 저장' }))
  await renameStarted.pending
  phase = 'newer'
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  await waitFor(() =>
    expect(
      queryClient.getQueryData<ProjectDetail>(projectDetail(admin.id, projectId).queryKey)?.sutTargets?.version,
    ).toBe(2),
  )
  const listCallsBefore = projectListCalls
  renameHeld.release()
  await waitFor(() =>
    expect(queryClient.getQueryData<ProjectDetail>(projectDetail(admin.id, projectId).queryKey)?.name).toBe(
      '바뀐 품질',
    ),
  )
  const cached = queryClient.getQueryData<ProjectDetail>(projectDetail(admin.id, projectId).queryKey)
  expect(cached?.sutTargets).toEqual({ version: 2, targets: [newerTarget] })
  expect(cached?.defaultSutUrls).toEqual({ orders: newerTarget.url })
  await waitFor(() => expect(projectListCalls).toBeGreaterThan(listCallsBefore))
})

test.each([
  {
    code: 'NOT_FOUND',
    status: 404,
    message: '프로젝트 또는 항목을 찾을 수 없습니다.',
  },
  {
    code: 'PASSWORD_CHANGE_REQUIRED',
    status: 403,
    message: '요청을 완료하지 못했습니다. 다시 시도하세요.',
  },
] as const)(
  '새 프로젝트 첫 권한 조회가 $code이면 폼을 숨기고 안내와 다시 시도를 보여 준다',
  async ({ code, status, message }) => {
    server.use(http.get(endpoint('/admin/projects'), () => contractError(code, status)))
    show('/admin/projects/new')
    const main = await loadedMain()
    expect(await main.findByRole('alert')).toHaveTextContent(message)
    expect(main.getByRole('button', { name: '다시 시도' })).toBeVisible()
    expect(main.queryByRole('heading', { name: '프로젝트 정보', level: 2 })).not.toBeInTheDocument()
    expect(main.queryByLabelText('이름')).not.toBeInTheDocument()
  },
)

test('이름 저장 중 403 뒤 저장 성공과 같은 데이터 조회 성공으로 거절이 풀리면 상세를 보여 준다', async () => {
  const renameStarted = holdResponse()
  const renameHeld = holdResponse()
  let phase: 'initial' | 'denied' | 'sameSuccess' = 'initial'
  const item = detail({
    defaultSutUrls: { orders: 'https://orders.example.invalid' },
    sutTargets: {
      version: 1,
      targets: [{ name: 'orders', url: 'https://orders.example.invalid', kind: 'none', testAccountRef: null }],
    },
  })
  const renamed = detail({ ...item, name: '바뀐 품질' })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => {
      if (phase === 'initial') return HttpResponse.json<ProjectDetail>(item)
      if (phase === 'denied') return contractError('FORBIDDEN', 403)
      return HttpResponse.json<ProjectDetail>(renamed)
    }),
    http.post(endpoint(`/projects/${projectId}`), async () => {
      renameStarted.release()
      await renameHeld.pending
      return HttpResponse.json<ProjectDetail>(renamed)
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const name = main.getByLabelText('프로젝트 이름')
  await input.clear(name)
  await input.type(name, renamed.name)
  await input.click(main.getByRole('button', { name: '프로젝트 이름 저장' }))
  await renameStarted.pending
  phase = 'denied'
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  expect(main.queryByRole('heading', { name: item.name, level: 1 })).not.toBeInTheDocument()

  phase = 'sameSuccess'
  renameHeld.release()
  expect(await main.findByRole('heading', { name: renamed.name, level: 1 })).toBeVisible()
  expect(main.getByLabelText('프로젝트 이름')).toHaveValue(renamed.name)
  expect(screen.queryByRole('status')).not.toBeInTheDocument()
})

test('프로젝트 이름 저장 중 화면을 떠나도 성공하면 상세 조회를 무효화한다', async () => {
  const renameStarted = holdResponse()
  const renameHeld = holdResponse()
  const item = detail()
  const renamed = detail({ ...item, name: '바뀐 품질' })
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json<ManagedProject[]>([])),
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json<ProjectDetail>(item)),
    http.post(endpoint(`/projects/${projectId}`), async () => {
      renameStarted.release()
      await renameHeld.pending
      return HttpResponse.json<ProjectDetail>(renamed)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  const { input } = show(`/admin/projects/${projectId}`, client)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  const name = main.getByLabelText('프로젝트 이름')
  await input.clear(name)
  await input.type(name, renamed.name)
  await input.click(main.getByRole('button', { name: '프로젝트 이름 저장' }))
  await renameStarted.pending
  await input.click(main.getByRole('link', { name: '프로젝트' }))
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  expect(await screen.findByRole('heading', { name: '아직 프로젝트가 없습니다.', level: 2 })).toBeVisible()
  const detailKey = projectDetail(admin.id, projectId).queryKey
  renameHeld.release()
  await waitFor(() => expect(client.getQueryData<ProjectDetail>(detailKey)?.name).toBe(renamed.name))
  await waitFor(() => expect(client.getQueryState(detailKey)?.isInvalidated).toBe(true))
})

test('테스트 대상 저장 중 403 뒤 저장 성공과 같은 데이터 조회 성공으로 거절이 풀리면 상세를 보여 준다', async () => {
  const saveStarted = holdResponse()
  const saveHeld = holdResponse()
  const nextStarted = holdResponse()
  const nextHeld = holdResponse()
  let phase: 'initial' | 'denied' | 'sameSuccess' = 'initial'
  const oldTarget = {
    name: 'orders',
    url: 'https://orders.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const savedTarget = {
    name: 'orders',
    url: 'https://saved.example.invalid',
    kind: 'none' as const,
    testAccountRef: null,
  }
  const item = detail({
    defaultSutUrls: { orders: oldTarget.url },
    sutTargets: { version: 1, targets: [oldTarget] },
  })
  const saved = detail({
    defaultSutUrls: { orders: savedTarget.url },
    sutTargets: { version: 2, targets: [savedTarget] },
  })
  server.use(
    http.get(endpoint(`/projects/${projectId}`), async () => {
      if (phase === 'initial') return HttpResponse.json<ProjectDetail>(item)
      if (phase === 'denied') return contractError('FORBIDDEN', 403)
      nextStarted.release()
      await nextHeld.pending
      return HttpResponse.json<ProjectDetail>(saved)
    }),
    http.post(endpoint(`/projects/${projectId}/sut-targets`), async () => {
      saveStarted.release()
      await saveHeld.pending
      return HttpResponse.json<TargetList>({ version: 2, targets: [savedTarget] })
    }),
  )
  const { input, queryClient } = show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  await main.findByRole('heading', { name: item.name, level: 1 })
  await input.click(main.getByRole('button', { name: '목록 저장' }))
  await saveStarted.pending
  phase = 'denied'
  void queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey })
  expect(await screen.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  expect(main.queryByLabelText('SUT 주소')).not.toBeInTheDocument()

  phase = 'sameSuccess'
  saveHeld.release()
  await nextStarted.pending
  expect(await screen.findByRole('status')).toHaveTextContent('프로젝트를 불러오는 중')
  expect(queryClient.getQueryData<ProjectDetail>(projectDetail(admin.id, projectId).queryKey)?.sutTargets).toEqual({
    version: 2,
    targets: [savedTarget],
  })
  expect(main.queryByLabelText('SUT 주소')).not.toBeInTheDocument()
  nextHeld.release()
  await waitFor(() => expect(main.getByLabelText('SUT 주소')).toHaveValue(savedTarget.url))
  expect(screen.queryByRole('status')).not.toBeInTheDocument()
})

test('새 프로젝트를 입력하다 떠나면 묻고, 지우면 묻지 않는다', async () => {
  server.use(http.get(endpoint('/admin/projects'), () => HttpResponse.json([])))
  const { input, router } = show('/admin/projects/new')
  const name = await screen.findByLabelText('이름')
  await input.type(name, '새 프로젝트')
  await input.click(screen.getByRole('link', { name: '홈' }))
  await input.click(await screen.findByRole('button', { name: '머무르기' }))
  expect(name).toHaveValue('새 프로젝트')

  await input.clear(name)
  await input.click(screen.getByRole('link', { name: '홈' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/'))
})

test('프로젝트 상세는 이름·테스트 대상·분류를 함께 고쳐도 한 번만 묻고, 되돌리면 묻지 않는다', async () => {
  server.use(http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json(detail())))
  const { input, router } = show(`/admin/projects/${projectId}`)
  const name = await screen.findByLabelText('프로젝트 이름')
  await input.type(name, '!')
  await input.click(screen.getByRole('button', { name: '대상 추가' }))
  await input.click(await screen.findByRole('button', { name: '분류 추가' }))
  await input.keyboard('결제')

  await input.click(screen.getByRole('link', { name: '홈' }))
  await input.click(await screen.findByRole('button', { name: '머무르기' }))
  expect(screen.queryByRole('button', { name: '머무르기' })).not.toBeInTheDocument()

  await input.click(screen.getByRole('link', { name: '홈' }))
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/'))
  expect(screen.queryByRole('button', { name: '머무르기' })).not.toBeInTheDocument()

  await router.navigate({ to: '/admin/projects/$projectId', params: { projectId } })
  const again = await screen.findByLabelText('프로젝트 이름')
  await input.type(again, '!{Backspace}')
  await input.click(screen.getByRole('button', { name: '대상 추가' }))
  await input.click(screen.getByRole('button', { name: '테스트 대상 1 제거' }))
  await input.click(screen.getByRole('link', { name: '홈' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/'))
})

test('이름을 저장하면 칸에 저장된 이름이 보이고, 다른 곳에서 되돌려도 떠날 때 묻지 않는다', async () => {
  let saved = detail()
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json(saved)),
    http.post(endpoint(`/projects/${projectId}`), async ({ request }) => {
      const body = (await request.json()) as { name: string }
      saved = detail({ name: body.name.trim() })
      return HttpResponse.json(saved)
    }),
  )
  const { input, router, queryClient } = show(`/admin/projects/${projectId}`)
  const original = detail().name
  const name = () => screen.getByLabelText('프로젝트 이름')
  const leave = async () => {
    await input.click(screen.getByRole('link', { name: '홈' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/'))
    await act(() => router.navigate({ to: '/admin/projects/$projectId', params: { projectId } }))
  }

  await input.type(await screen.findByLabelText('프로젝트 이름'), ' ')
  await input.click(screen.getByRole('button', { name: '프로젝트 이름 저장' }))
  await waitFor(() => expect(name()).toHaveValue(original))
  await leave()

  await input.clear(await screen.findByLabelText('프로젝트 이름'))
  await input.type(name(), '바뀐 품질')
  await input.click(screen.getByRole('button', { name: '프로젝트 이름 저장' }))
  await screen.findByRole('heading', { name: '바뀐 품질', level: 1 })
  saved = detail()
  await act(() => queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey }))
  await waitFor(() => expect(name()).toHaveValue(original))
  await leave()
})

test('이름 저장을 보낸 뒤 더 고친 내용은 저장이 끝나도 남는다', async () => {
  const held = holdResponse()
  let saved = detail()
  server.use(
    http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json(saved)),
    http.post(endpoint(`/projects/${projectId}`), async () => {
      await held.pending
      saved = detail({ name: '바뀐 품질' })
      return HttpResponse.json(saved)
    }),
  )
  const { input } = show(`/admin/projects/${projectId}`)
  const name = await screen.findByLabelText('프로젝트 이름')
  await input.clear(name)
  await input.type(name, '바뀐 품질')
  await input.click(screen.getByRole('button', { name: '프로젝트 이름 저장' }))
  await input.type(name, ' 추가')
  held.release()
  await screen.findByRole('heading', { name: '바뀐 품질', level: 1 })
  expect(screen.getByLabelText('프로젝트 이름')).toHaveValue('바뀐 품질 추가')
  await input.click(screen.getByRole('link', { name: '홈' }))
  expect(await screen.findByRole('button', { name: '머무르기' })).toBeVisible()
})

test('테스트 대상을 되돌린 뒤 다른 곳의 변경을 다시 읽어도 떠날 때 묻지 않는다', async () => {
  let saved = detail()
  server.use(http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json(saved)))
  const { input, router, queryClient } = show(`/admin/projects/${projectId}`)
  await input.click(await screen.findByRole('button', { name: '대상 추가' }))
  await input.click(screen.getByRole('button', { name: '테스트 대상 1 제거' }))
  saved = detail({
    sutTargets: {
      version: 1,
      targets: [{ name: 'orders', url: 'https://orders.example.invalid', kind: 'none', testAccountRef: null }],
    },
  })
  await act(() => queryClient.invalidateQueries({ queryKey: projectDetail(admin.id, projectId).queryKey }))
  expect(await screen.findByDisplayValue('https://orders.example.invalid')).toBeVisible()
  await input.click(screen.getByRole('link', { name: '홈' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/'))
})

test.each(sessions)('프로젝트 이름 저장이 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, admin, session)
  server.use(
    http.get(endpoint('/projects/' + projectId), () => HttpResponse.json(detail())),
    http.post(endpoint('/projects/' + projectId), deny),
  )
  const { input } = show('/admin/projects/' + projectId)
  await input.type(await screen.findByLabelText('프로젝트 이름'), ' 수정')
  await input.click(screen.getByRole('button', { name: '프로젝트 이름 저장' }))
  await check('이 화면에 접근할 권한이 없습니다.', '요청을 완료하지 못했습니다. 다시 시도하세요.')
})

test.each(sessions)('프로젝트 만들기가 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, admin, session)
  server.use(
    http.get(endpoint('/admin/projects'), () => HttpResponse.json([])),
    http.post(endpoint('/projects'), deny),
  )
  const { input } = show('/admin/projects/new')
  await input.type(await screen.findByLabelText('이름'), '주문')
  await input.type(screen.getByLabelText('TC 번호 앞글자'), 'QA')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await check('이 화면에 접근할 권한이 없습니다.', '요청을 완료하지 못했습니다. 다시 시도하세요.')
})

test.each(sessions)('테스트 대상 저장이 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, admin, session)
  const path = '/projects/' + projectId
  server.use(
    http.get(endpoint(path), () =>
      HttpResponse.json(
        detail({
          sutTargets: {
            version: 1,
            targets: [{ name: 'orders', url: 'https://example.org', kind: 'none', testAccountRef: null }],
          },
        }),
      ),
    ),
    http.post(endpoint(path + '/sut-targets'), deny),
  )
  const { input } = show('/admin' + path)
  await input.type(await screen.findByLabelText('SUT 주소'), '/new')
  await input.click(screen.getByRole('button', { name: '목록 저장' }))
  await check('이 화면에 접근할 권한이 없습니다.', '요청을 완료하지 못했습니다. 다시 시도하세요.')
})

test('프로젝트 이름과 테스트 대상 저장이 연달아 거절되면 세션을 한 번 확인하고 두 곳에 권한 안내를 보인다', async () => {
  const path = '/projects/' + projectId
  const held = holdResponse()
  let reads = 0
  const deny = () => contractError('FORBIDDEN', 403)
  server.use(
    http.get(endpoint(path), () =>
      HttpResponse.json(
        detail({
          sutTargets: {
            version: 1,
            targets: [{ name: 'orders', url: 'https://example.org', kind: 'none', testAccountRef: null }],
          },
        }),
      ),
    ),
    http.post(endpoint(path), deny),
    http.post(endpoint(path + '/sut-targets'), deny),
  )
  const { input } = show('/admin' + path)
  await input.type(await screen.findByLabelText('프로젝트 이름'), ' 수정')
  await input.type(screen.getByLabelText('SUT 주소'), '/new')
  server.use(
    http.get(endpoint('/me'), async () => {
      reads++
      await held.pending
      return HttpResponse.json(admin)
    }),
  )
  await input.click(screen.getByRole('button', { name: '프로젝트 이름 저장' }))
  await waitFor(() => expect(reads).toBe(1))
  await input.click(screen.getByRole('button', { name: '목록 저장' }))
  held.release()
  await waitFor(() => expect(screen.getAllByText('이 화면에 접근할 권한이 없습니다.')).toHaveLength(2))
  expect(reads).toBe(1)
})
