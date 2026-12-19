import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { managedProjects } from '@/api/catalog'
import type {
  ContractError,
  CurrentUser,
  ManagedProject,
  ProjectDetail,
  ProjectView,
  TargetList,
} from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { holdResponse } from '@/test/hold-response'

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

const server = setupServer(http.get(endpoint('/me'), () => HttpResponse.json(admin)))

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
  expect(within(noTargets).getByText('없음')).toBeVisible()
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

test.each([
  {
    code: 'FORBIDDEN',
    status: 403,
    title: '접근 권한이 없습니다.',
    description: '접근이 필요하면 관리자에게 문의하세요.',
  },
  { code: 'SESSION_EXPIRED', status: 401, title: '로그인 세션이 만료되었습니다.', description: null },
] as const)('$code 응답은 문의 안내만 보여 주고 다시 시도가 없다', async ({ code, status, title, description }) => {
  server.use(
    http.get(endpoint('/admin/projects'), () =>
      HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status }),
    ),
  )
  show('/admin/projects')
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent(title)
  if (description) expect(alert).toHaveTextContent(description)
  else expect(alert).not.toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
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
  expect(main.getByRole('button', { name: '테스트 대상 저장' })).toBeEnabled()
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
  expect(await screen.findByRole('rowheader', { name: '새 품질' })).toBeVisible()
  expect(listRequests).toBe(2)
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
  await input.click(main.getByRole('button', { name: '만들기' }))
  await requested.pending
  await waitFor(() => {
    for (const field of fields) expect(field).toBeDisabled()
  })
  expect(main.getByRole('button', { name: '만들기' })).toBeDisabled()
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
  const remove = main.getByRole('button', { name: '대상 제거' })
  const save = main.getByRole('button', { name: '테스트 대상 저장' })
  await input.click(save)
  await requested.pending
  await waitFor(() => {
    expect(name).toBeDisabled()
    expect(url).toBeDisabled()
    expect(secret).toBeDisabled()
    expect(account).toBeDisabled()
    expect(add).toBeDisabled()
    expect(remove).toBeDisabled()
    expect(save).toBeDisabled()
  })
  held.release()
  await waitFor(() => expect(save).toBeEnabled())
})

test('상세의 NOT_FOUND는 되돌아가기와 제목 아래 안내만 보여 준다', async () => {
  server.use(http.get(endpoint(`/projects/${projectId}`), () => contractError('NOT_FOUND', 404)))
  show(`/admin/projects/${projectId}`)
  const main = await loadedMain()
  expect(await main.findByRole('heading', { name: '프로젝트 상세', level: 1 })).toBeVisible()
  expect(main.getByRole('link', { name: '프로젝트' })).toHaveAttribute('href', '/admin/projects')
  expect(await main.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
  expect(main.queryByRole('button')).not.toBeInTheDocument()
  expect(main.queryByRole('heading', { name: '테스트 대상', level: 2 })).not.toBeInTheDocument()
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
  await input.click(main.getByRole('button', { name: '테스트 대상 저장' }))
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
