import '@testing-library/jest-dom/vitest'

import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { toast } from 'sonner'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type { CategoryItem, ContractError, CurrentUser, ProjectDetail, ProjectView } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'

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
const detail: ProjectDetail = {
  id: projectId,
  key: 'QA',
  name: '주문 처리 QA',
  tcCount: 2,
  defaultSutUrls: null,
  sutTargets: { version: 0, targets: [] },
  accounts: [],
}
const order: CategoryItem = { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1', name: '주문', tcCount: 2 }
const payment: CategoryItem = { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2', name: '결제', tcCount: 0 }
const base = `/projects/${projectId}/tc-categories`
const refused = (code: ContractError['code']) =>
  HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status: 409 })

const server = setupServer(
  http.get(endpoint('/me'), () => HttpResponse.json(admin)),
  http.get(endpoint('/projects'), () => HttpResponse.json<ProjectView[]>([])),
  http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json(detail)),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  onlineManager.setOnline(true)
  toast.dismiss()
  cleanup()
  server.resetHandlers()
  sessionStorage.clear()
  localStorage.clear()
})
afterAll(() => {
  server.close()
  vi.unstubAllGlobals()
})

async function openCard(categories: () => CategoryItem[]) {
  server.use(http.get(endpoint(base), () => HttpResponse.json(categories())))
  sessionStorage.setItem('qarness-web:tab-user', admin.id)
  const router = makeRouter(createMemoryHistory({ initialEntries: [`/admin/projects/${projectId}`] }))
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  const card = within(await screen.findByRole('region', { name: 'TC 분류' }))
  await card.findByRole('table')
  return { card, input: userEvent.setup() }
}

test('이름은 정리해 보내고 겹치는 이름은 입력을 남긴 채 입력 아래에 알린다', async () => {
  const bodies: unknown[] = []
  server.use(
    http.post(endpoint(base), async ({ request }) => {
      bodies.push(await request.json())
      return refused('CATEGORY_NAME_TAKEN')
    }),
  )
  const { card, input } = await openCard(() => [order])
  await input.click(card.getByRole('button', { name: '분류 추가' }))
  const name = card.getByLabelText('새 분류 이름')
  await input.type(name, '   {Enter}')
  expect(card.getByRole('alert')).toHaveTextContent('이름을 입력하세요.')
  await input.clear(name)
  await input.type(name, ' 주문 {Enter}')
  expect(card.getByRole('alert')).toHaveTextContent('같은 이름의 분류가 이미 있습니다.')
  expect(bodies).toEqual([])

  await input.clear(name)
  await input.type(name, '  환불   요청 {Enter}')
  await waitFor(() => expect(card.getByRole('alert')).toHaveTextContent('같은 이름의 분류가 이미 있습니다.'))
  expect(bodies).toEqual([{ name: '환불 요청' }])
  expect(name).toHaveValue('  환불   요청 ')
  expect(name).toHaveFocus()
})

test('다른 사람이 먼저 바꾼 이름은 알려 주고 입력한 이름으로 다시 저장하게 한다', async () => {
  let categories = [order]
  const bodies: { name: string; expectedName: string }[] = []
  server.use(
    http.put(endpoint(`${base}/${order.id}`), async ({ request }) => {
      const body = (await request.json()) as { name: string; expectedName: string }
      bodies.push(body)
      if (body.expectedName === order.name) {
        categories = [{ ...order, name: '배송' }]
        return refused('STALE_REVISION')
      }
      categories = [{ ...order, name: body.name }]
      return HttpResponse.json(categories[0])
    }),
  )
  const { card, input } = await openCard(() => categories)
  await input.click(card.getByRole('button', { name: '주문 이름 변경' }))
  const name = card.getByLabelText('주문의 새 이름')
  expect(card.getByText('이 분류를 쓰는 TC 2개에 새 이름이 표시됩니다.')).toBeVisible()
  await input.clear(name)
  await input.type(name, '주문 처리{Enter}')
  expect(await card.findByRole('alert')).toHaveTextContent(
    '다른 사람이 ‘배송’으로 바꿨습니다. 계속하려면 다시 저장하세요.',
  )
  expect(card.getByRole('textbox')).toHaveValue('주문 처리')

  await input.click(card.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(card.getByRole('button', { name: '주문 처리 이름 변경' })).toHaveFocus())
  expect(bodies.map((body) => body.expectedName)).toEqual(['주문', '배송'])
})

test('확인한 뒤 이름이나 사용 수가 바뀌면 다시 확인받고 삭제한 뒤 옆 행으로 초점을 옮긴다', async () => {
  let categories = [payment, order]
  const bodies: unknown[] = []
  server.use(
    http.post(endpoint(`${base}/${order.id}/delete`), async ({ request }) => {
      bodies.push(await request.json())
      if (bodies.length === 1) {
        categories = [payment, { ...order, tcCount: 3 }]
        return refused('STALE_REVISION')
      }
      categories = [payment]
      return HttpResponse.json({ removedCount: 3 })
    }),
  )
  const { card, input } = await openCard(() => categories)
  await input.click(card.getByRole('button', { name: '주문 삭제' }))
  const dialog = within(screen.getByRole('dialog', { name: '‘주문’ 삭제' }))
  expect(dialog.getByText('TC 2개에서 이 분류가 빠집니다. TC마다 새 저장 버전이 생깁니다.')).toBeVisible()
  await input.click(dialog.getByRole('button', { name: '삭제' }))
  expect(await dialog.findByRole('alert')).toHaveTextContent('분류가 바뀌었습니다. 다시 확인해 주세요.')
  expect(dialog.getByText('TC 3개에서 이 분류가 빠집니다. TC마다 새 저장 버전이 생깁니다.')).toBeVisible()
  expect(bodies).toHaveLength(1)

  await input.click(dialog.getByRole('button', { name: '삭제' }))
  await waitFor(() => expect(card.getByRole('button', { name: '결제 삭제' })).toHaveFocus())
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(bodies).toEqual([
    { expectedName: '주문', expectedTcCount: 2 },
    { expectedName: '주문', expectedTcCount: 3 },
  ])
})

test('분류 조회가 거절되면 뒤이은 일시 오류에도 다시 확인할 때까지 이전 목록을 보이지 않는다', async () => {
  const { card, input } = await openCard(() => [order])
  let status = 403
  let requests = 0
  server.use(
    http.get(endpoint(base), () => {
      requests += 1
      return HttpResponse.json({ code: status === 403 ? 'FORBIDDEN' : 'UNAVAILABLE', retryable: false }, { status })
    }),
  )
  window.dispatchEvent(new Event('visibilitychange'))
  expect(await card.findByRole('alert')).toHaveTextContent('분류를 불러오지 못했습니다.')
  expect(card.queryByRole('table')).not.toBeInTheDocument()

  status = 503
  const seen = requests
  await input.click(card.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(requests).toBeGreaterThan(seen))
  expect(card.queryByRole('table')).not.toBeInTheDocument()

  server.use(http.get(endpoint(base), () => HttpResponse.json([order])))
  await input.click(card.getByRole('button', { name: '다시 시도' }))
  expect(await card.findByRole('table')).toBeVisible()
})

const lost = {
  '통신 실패': () => HttpResponse.error(),
  '서버 오류': () => new HttpResponse(null, { status: 500 }),
}
type Opened = Awaited<ReturnType<typeof openCard>>
const writes = [
  {
    action: '추가',
    path: base,
    method: http.post,
    applied: [order, { ...payment, name: '배송' }],
    run: async (card: Opened['card'], input: Opened['input']) => {
      await input.click(card.getByRole('button', { name: '분류 추가' }))
      await input.type(card.getByLabelText('새 분류 이름'), '배송')
      await input.click(card.getByRole('button', { name: '저장' }))
    },
    done: '‘배송’을 추가했습니다.',
  },
  {
    action: '이름 변경',
    path: `${base}/${order.id}`,
    method: http.put,
    applied: [{ ...order, name: '배송' }],
    run: async (card: Opened['card'], input: Opened['input']) => {
      await input.click(card.getByRole('button', { name: '주문 이름 변경' }))
      await input.clear(card.getByLabelText('주문의 새 이름'))
      await input.type(card.getByLabelText('주문의 새 이름'), '배송')
      await input.click(card.getByRole('button', { name: '저장' }))
    },
    done: '이름을 ‘배송’으로 바꿨습니다.',
  },
  {
    action: '삭제',
    path: `${base}/${order.id}/delete`,
    method: http.post,
    applied: [],
    run: async (card: Opened['card'], input: Opened['input']) => {
      await input.click(card.getByRole('button', { name: '주문 삭제' }))
      await input.click(within(screen.getByRole('dialog')).getByRole('button', { name: '삭제' }))
    },
    done: '‘주문’을 삭제했습니다.',
  },
]

test.each(
  writes.flatMap((write) => Object.entries(lost).map(([failure, respond]) => ({ ...write, failure, respond }))),
)(
  '$action 요청의 결과를 알 수 없으면($failure) 목록을 다시 읽고 반영됐으면 완료한다',
  async ({ path, method, applied, run, done, respond }) => {
    let categories = [order]
    let sent = 0
    server.use(
      method(endpoint(path), () => {
        sent += 1
        categories = applied
        return respond()
      }),
    )
    const { card, input } = await openCard(() => categories)
    await run(card, input)
    expect(await screen.findByText(done)).toBeVisible()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(card.queryByRole('button', { name: '저장' })).not.toBeInTheDocument()
    expect(sent).toBe(1)
  },
)

test.each(writes)(
  '$action 요청이 반영되지 않았으면 다시 읽은 뒤 입력을 남기고 실패를 알린다',
  async ({ path, method, run, done }) => {
    let reads = 0
    let sent = 0
    server.use(
      method(endpoint(path), () => {
        sent += 1
        return HttpResponse.error()
      }),
    )
    const { card, input } = await openCard(() => {
      reads += 1
      return [order]
    })
    const before = reads
    await run(card, input)
    await waitFor(() => expect(reads).toBeGreaterThan(before))
    expect(await screen.findByRole('alert')).toHaveTextContent('저장하지 못했습니다. 다시 시도하세요.')
    expect(screen.queryByText(done)).not.toBeInTheDocument()
    expect(sent).toBe(1)
    if (!screen.queryByRole('dialog')) expect(card.getByDisplayValue('배송')).toBeVisible()
  },
)

test('오프라인이 되어 목록을 읽을 수 없으면 기다리지 않고 실패를 알린다', async () => {
  server.use(
    http.post(endpoint(base), () => {
      onlineManager.setOnline(false)
      return HttpResponse.error()
    }),
  )
  const { card, input } = await openCard(() => [order])
  await input.click(card.getByRole('button', { name: '분류 추가' }))
  await input.type(card.getByLabelText('새 분류 이름'), '배송{Enter}')
  expect(await card.findByRole('alert')).toHaveTextContent('저장하지 못했습니다. 다시 시도하세요.')
  expect(card.getByLabelText('새 분류 이름')).toHaveValue('배송')
  expect(card.getByRole('button', { name: '저장' })).not.toHaveAttribute('aria-disabled')
})

test('이미 열린 추가 입력에서 분류 추가를 다시 누르면 입력을 남기고 그 입력으로 간다', async () => {
  const { card, input } = await openCard(() => [order])
  await input.click(card.getByRole('button', { name: '분류 추가' }))
  const name = card.getByLabelText('새 분류 이름')
  await input.type(name, '배송')
  await input.click(card.getByRole('button', { name: '분류 추가' }))
  expect(card.getByLabelText('새 분류 이름')).toHaveValue('배송')
  expect(name).toHaveFocus()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})
