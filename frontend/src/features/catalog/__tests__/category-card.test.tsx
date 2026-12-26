import '@testing-library/jest-dom/vitest'

import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { toast } from 'sonner'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type {
  CategoryItem,
  ContractError,
  CurrentUser,
  ProjectDetail,
  ProjectView,
  User,
  UserAccess,
} from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { refusal } from '@/test/contract-error'
import { environmentHandler, workloadHandler } from '@/test/environment'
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
  inboxHandler,
  workloadHandler,
  environmentHandler,
  http.get(endpoint('/me'), () => HttpResponse.json(admin)),
  http.get(endpoint('/projects'), () => HttpResponse.json<ProjectView[]>([])),
  http.get(endpoint(`/projects/${projectId}`), () => HttpResponse.json(detail)),
  http.get(endpoint('/permissions'), () =>
    HttpResponse.json<UserAccess[]>([{ id: admin.id, email: admin.email, role: 'admin', projectIds: [] }]),
  ),
  http.get(endpoint('/users'), () =>
    HttpResponse.json<User[]>([
      {
        userId: admin.id,
        email: admin.email,
        role: 'admin',
        status: 'active',
        mustChangePassword: false,
        expiresAt: null,
        version: 1,
      },
    ]),
  ),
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

async function showCard() {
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
  return { card, input: userEvent.setup(), router, queryClient }
}

async function openCard(categories: () => CategoryItem[]) {
  server.use(http.get(endpoint(base), () => HttpResponse.json(categories())))
  const opened = await showCard()
  await opened.card.findByRole('table')
  return opened
}

test('분류 이름 변경 버튼에서 포인터를 떼면 말풍선이 닫혀 다음 분류를 편집할 수 있다', async () => {
  const { card, input } = await openCard(() => [order, payment])
  const first = card.getByRole('button', { name: '결제 이름 변경' })
  await input.hover(first)
  expect(await screen.findByRole('tooltip', { name: '결제 이름 변경' })).toBeVisible()
  await input.unhover(first)
  expect(screen.queryByRole('tooltip', { name: '결제 이름 변경' })).not.toBeInTheDocument()

  await input.click(card.getByRole('button', { name: '주문 이름 변경' }))
  expect(card.getByRole('textbox', { name: '주문의 새 이름' })).toHaveFocus()
})

test.each(['이름 변경', '삭제'])('분류 %s 창 대신 떠나기를 묻고 머무르면 입력과 연 자리를 복원한다', async (action) => {
  const { card, input, router } = await openCard(() => [order])
  await input.click(card.getByRole('button', { name: '분류 추가' }))
  const draft = card.getByLabelText('새 분류 이름')
  await input.type(draft, '새 분류')
  const opener = card.getByRole('button', { name: `주문 ${action}` })
  await input.click(opener)
  const oldDialog = await screen.findByRole('dialog')

  act(() => {
    void router.navigate({ to: '/admin/projects' })
  })
  const stay = await screen.findByRole('button', { name: '머무르기' })
  expect(oldDialog).not.toBeInTheDocument()
  await input.click(stay)
  await waitFor(() => expect(opener).toHaveFocus())
  expect(draft).toHaveValue('새 분류')
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

test.each(['503', '충돌', '시간 초과', '성공', '성공 중 입력'] as const)(
  '삭제 응답(%s) 전에 떠나기를 취소하면 결과와 입력이 남는다',
  async (outcome) => {
    const started = holdResponse()
    const answer = holdResponse()
    let categories = [payment, order]
    server.use(
      http.post(endpoint(`${base}/${order.id}/delete`), async () => {
        started.release()
        await answer.pending
        if (outcome === '충돌') {
          categories = [payment, { ...order, tcCount: 3 }]
          return refused('STALE_REVISION')
        }
        if (!outcome.startsWith('성공')) return refusal('UNAVAILABLE', 503)
        categories = [payment]
        return HttpResponse.json({ removedCount: 2 })
      }),
    )
    const { card, input, router } = await openCard(() => categories)
    await input.click(card.getByRole('button', { name: '분류 추가' }))
    const draft = card.getByLabelText('새 분류 이름')
    await input.type(draft, '새 분류')
    await input.click(card.getByRole('button', { name: '주문 삭제' }))
    const removal = screen.getByRole('dialog')
    const deadline = outcome === '시간 초과' ? new AbortController() : null
    const timeout = deadline && vi.spyOn(AbortSignal, 'timeout').mockReturnValue(deadline.signal)
    try {
      await input.click(within(removal).getByRole('button', { name: '삭제' }))
      await started.pending
      act(() => {
        void router.navigate({ to: '/admin/projects' })
      })
      const stay = await screen.findByRole('button', { name: '머무르기' })
      expect(removal).not.toBeInTheDocument()
      await input.click(stay)
      expect(draft).toHaveValue('새 분류')
      if (outcome === '성공 중 입력') await input.type(draft, ' 입력')
    } finally {
      deadline?.abort(new DOMException('', 'TimeoutError'))
      answer.release()
      timeout?.mockRestore()
    }
    if (outcome.startsWith('성공')) {
      await waitFor(() => expect(card.queryByRole('button', { name: '주문 삭제' })).not.toBeInTheDocument())
      if (outcome === '성공 중 입력') {
        expect(draft).toHaveFocus()
        await input.keyboard(' 계속')
        expect(draft).toHaveValue('새 분류 입력 계속')
      } else {
        expect(card.getByRole('button', { name: '결제 삭제' })).toHaveFocus()
      }
    } else {
      const row = card.getByRole('row', { name: /주문/ })
      expect(await within(row).findByRole('alert')).toBeVisible()
      await input.click(card.getByRole('button', { name: '분류 추가' }))
      expect(within(row).queryByRole('alert')).not.toBeInTheDocument()
    }
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  },
)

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

test('추가한 분류를 다시 읽지 못하면 이전 목록과 함께 재시도를 보인다', async () => {
  const { card, input } = await openCard(() => [order])
  server.use(
    http.post(endpoint(base), ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(admin.id)
      server.use(http.get(endpoint(base), () => HttpResponse.error(), { once: true }))
      return HttpResponse.json(payment, { status: 201 })
    }),
  )
  await input.click(card.getByRole('button', { name: '분류 추가' }))
  await input.type(card.getByLabelText('새 분류 이름'), payment.name)
  await input.click(card.getByRole('button', { name: '저장' }))
  expect(await card.findByText('분류를 불러오지 못했습니다.')).toBeVisible()
  expect(card.getByRole('button', { name: '주문 삭제' })).toBeVisible()
  server.use(http.get(endpoint(base), () => HttpResponse.json([order, payment])))
  await input.click(card.getByRole('button', { name: '다시 시도' }))
  expect(await card.findByRole('button', { name: '결제 삭제' })).toBeVisible()
})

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

test('삭제 제한 시간이 지나면 목록을 읽는 중에도 삭제 확인을 닫을 수 있다', async () => {
  const deadline = new AbortController()
  const write = holdResponse()
  const reading = holdResponse()
  const response = holdResponse()
  let sent = false
  server.use(
    http.get(endpoint(base), async () => {
      if (sent) {
        reading.release()
        await response.pending
      }
      return HttpResponse.json([order])
    }),
    http.post(endpoint(`${base}/${order.id}/delete`), async () => {
      sent = true
      write.release()
      await response.pending
      return HttpResponse.json({ removedCount: 0 })
    }),
  )
  const { card, input } = await showCard()
  const opener = await card.findByRole('button', { name: '주문 삭제' })
  await input.click(opener)
  const dialog = within(screen.getByRole('dialog'))
  const timeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValueOnce(deadline.signal)
  try {
    await input.click(dialog.getByRole('button', { name: '삭제' }))
    await write.pending
    deadline.abort(new DOMException('', 'TimeoutError'))
    await reading.pending
    expect(await dialog.findByRole('alert')).toBeVisible()
    await input.click(dialog.getByRole('button', { name: '취소' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(opener).toHaveFocus()
  } finally {
    response.release()
    timeout.mockRestore()
  }
})

test.each(['취소', 'Esc', '머무르기', '다른 입력', '다른 삭제 창'])(
  '삭제 창을 닫은 뒤(%s) 삭제가 확인되면 알리고 해당 행에서 잃을 초점만 옮긴다',
  async (close) => {
    const reread = holdRequest()
    let sent = false
    server.use(
      http.get(endpoint(base), async () => {
        if (!sent) return HttpResponse.json([payment, order])
        await reread.waitForRelease()
        return HttpResponse.json([payment])
      }),
      http.post(endpoint(`${base}/${order.id}/delete`), () => {
        sent = true
        return refusal('UNAVAILABLE', 503)
      }),
    )
    const { card, input, router } = await showCard()
    await input.click(await card.findByRole('button', { name: '분류 추가' }))
    const draft = card.getByLabelText('새 분류 이름')
    await input.type(draft, '편집 중')
    await input.click(card.getByRole('button', { name: '주문 삭제' }))
    const dialog = within(screen.getByRole('dialog'))
    try {
      await input.click(dialog.getByRole('button', { name: '삭제' }))
      await reread.started
      await dialog.findByRole('alert')
      if (close === '머무르기') {
        act(() => {
          void router.navigate({ to: '/admin/projects' })
        })
        await input.click(await screen.findByRole('button', { name: '머무르기' }))
      } else if (close === '취소') {
        await input.click(dialog.getByRole('button', { name: '취소' }))
      } else {
        await input.keyboard('{Escape}')
      }
      if (close === '다른 입력') await input.type(draft, ' 그대로')
      if (close === '다른 삭제 창') await input.click(card.getByRole('button', { name: '결제 삭제' }))
    } finally {
      reread.release()
    }
    if (close === '다른 삭제 창') {
      const next = screen.getByRole('dialog', { name: '‘결제’ 삭제' })
      const focused = document.activeElement
      await waitFor(() => expect(card.queryByText('주문')).not.toBeInTheDocument())
      expect(next).toBeVisible()
      expect(focused).toHaveFocus()
      return
    }
    expect(await screen.findByText('‘주문’을 삭제했습니다.')).toBeVisible()
    expect(draft).toHaveValue(close === '다른 입력' ? '편집 중 그대로' : '편집 중')
    const expected = close === '다른 입력' ? draft : card.getByRole('button', { name: '결제 삭제' })
    await waitFor(() => expect(expected).toHaveFocus())
  },
)

test('삭제 충돌 뒤 닫은 창의 분류가 목록에서 빠지면 다른 사람이 삭제했음을 알리고 옆 행으로 돌아온다', async () => {
  const reread = holdRequest()
  let sent = false
  server.use(
    http.get(endpoint(base), async () => {
      if (!sent) return HttpResponse.json([payment, order])
      await reread.waitForRelease()
      return HttpResponse.json([payment])
    }),
    http.post(endpoint(`${base}/${order.id}/delete`), () => {
      sent = true
      return refused('STALE_REVISION')
    }),
  )
  const { card, input } = await showCard()
  await input.click(await card.findByRole('button', { name: '주문 삭제' }))
  const dialog = within(screen.getByRole('dialog'))
  try {
    await input.click(dialog.getByRole('button', { name: '삭제' }))
    await reread.started
    await dialog.findByRole('alert')
    await input.click(dialog.getByRole('button', { name: '취소' }))
  } finally {
    reread.release()
  }

  expect(await screen.findByText('다른 사람이 이 분류를 먼저 삭제했습니다.')).toBeVisible()
  await waitFor(() => expect(card.getByRole('button', { name: '결제 삭제' })).toHaveFocus())
})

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
  expect(card.getByRole('button', { name: '저장' })).toHaveAttribute('aria-disabled', 'true')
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

const delivery: CategoryItem = { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3', name: '배송', tcCount: 0 }

test.each([
  { read: '최신 목록에만 있으면 완료한다', lost: true, early: [order], latest: [order, delivery] },
  { read: '먼저 읽던 목록에만 있으면 실패로 알린다', lost: true, early: [order, delivery], latest: [order] },
  { read: '저장에 성공하면 최신 목록을 보인다', lost: false, early: [order], latest: [order, delivery] },
])('첫 목록을 읽는 중에 추가하고 $read', async ({ lost, early, latest }) => {
  const held = holdResponse()
  let sent = 0
  server.use(
    http.get(endpoint(base), async () => {
      if (sent) return HttpResponse.json(latest)
      await held.pending
      return HttpResponse.json(early)
    }),
    http.post(endpoint(base), () => {
      sent += 1
      return lost ? HttpResponse.error() : HttpResponse.json(delivery, { status: 201 })
    }),
  )
  const { card, input } = await showCard()
  await input.click(card.getByRole('button', { name: '분류 추가' }))
  await input.type(card.getByLabelText('새 분류 이름'), '배송{Enter}')
  await waitFor(() => expect(sent).toBe(1))
  // 쓰기 전에 시작한 조회는 결과가 확인된 뒤에야 도착한다.
  await new Promise((resolve) => setTimeout(resolve, 50))
  held.release()
  const applied = latest.includes(delivery)
  if (applied) {
    expect(await card.findByRole('button', { name: '배송 삭제' })).toBeVisible()
    expect(screen.getByText('‘배송’을 추가했습니다.')).toBeVisible()
  } else {
    expect(await card.findByRole('alert')).toHaveTextContent('저장하지 못했습니다. 다시 시도하세요.')
    expect(card.getByLabelText('새 분류 이름')).toHaveValue('배송')
    expect(screen.queryByText('‘배송’을 추가했습니다.')).not.toBeInTheDocument()
  }
  expect(sent).toBe(1)
})

const answer = (status: number, rows: CategoryItem[]) =>
  status === 200
    ? HttpResponse.json(rows)
    : HttpResponse.json({ code: status === 403 ? 'FORBIDDEN' : 'UNAVAILABLE', retryable: false }, { status })
const openStates = [
  {
    open: '삭제 확인',
    run: async (card: Opened['card'], input: Opened['input']) => {
      await input.click(card.getByRole('button', { name: '주문 삭제' }))
      expect(screen.getByRole('dialog', { name: '‘주문’ 삭제' })).toBeVisible()
    },
  },
  {
    open: '편집 폐기 확인',
    run: async (card: Opened['card'], input: Opened['input']) => {
      await input.click(card.getByRole('button', { name: '주문 이름 변경' }))
      await input.type(card.getByLabelText('주문의 새 이름'), ' 처리')
      await input.click(card.getByRole('button', { name: '결제 이름 변경' }))
      expect(screen.getByRole('dialog', { name: '저장하지 않은 변경을 버릴까요?' })).toBeVisible()
    },
  },
  {
    open: '이름 입력',
    run: async (card: Opened['card'], input: Opened['input']) => {
      await input.click(card.getByRole('button', { name: '분류 추가' }))
      await input.type(card.getByLabelText('새 분류 이름'), '배송')
    },
  },
]

test.each(openStates)('$open 중에 조회가 거절되면 닫고 다시 확인될 때까지 분류 값을 보이지 않는다', async ({ run }) => {
  let status = 200
  let reads = 0
  const writes: string[] = []
  const note = ({ request }: { request: Request }) => {
    if (request.method !== 'GET') writes.push(request.method)
  }
  server.events.on('request:start', note)
  server.use(
    http.get(endpoint(base), () => {
      reads += 1
      return answer(status, [order, payment])
    }),
  )
  const { card, input } = await showCard()
  await card.findByRole('table')
  await run(card, input)
  const withheld = () => {
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(card.queryByRole('textbox')).not.toBeInTheDocument()
    expect(card.queryByRole('table')).not.toBeInTheDocument()
    expect(card.queryByRole('button', { name: '분류 추가' })).not.toBeInTheDocument()
    expect(screen.queryByText(/주문/, { selector: 'h2, p, td' })).not.toBeInTheDocument()
  }

  status = 403
  window.dispatchEvent(new Event('visibilitychange'))
  expect(await card.findByText('접근 권한이 없습니다.')).toBeVisible()
  withheld()
  status = 503
  const seen = reads
  window.dispatchEvent(new Event('visibilitychange'))
  await waitFor(() => expect(reads).toBeGreaterThan(seen))
  expect(await card.findByRole('alert')).toHaveTextContent('분류를 불러오지 못했습니다.')
  withheld()

  status = 200
  await input.click(card.getByRole('button', { name: '다시 시도' }))
  expect(await card.findByRole('table')).toBeVisible()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(card.queryByRole('textbox')).not.toBeInTheDocument()
  expect(writes).toEqual([])
  server.events.removeListener('request:start', note)
})

test('삭제가 거절되고 목록도 거절되면 확인 창을 닫고 권한 안내로 바꾼다', async () => {
  let status = 200
  let sent = 0
  server.use(
    http.get(endpoint(base), () => answer(status, [order])),
    http.post(endpoint(`${base}/${order.id}/delete`), () => {
      sent += 1
      status = 403
      return HttpResponse.json({ code: 'FORBIDDEN', retryable: false }, { status: 403 })
    }),
  )
  const { card, input } = await showCard()
  await card.findByRole('table')
  await input.click(card.getByRole('button', { name: '주문 삭제' }))
  await input.click(within(screen.getByRole('dialog')).getByRole('button', { name: '삭제' }))
  expect(await card.findByText('접근 권한이 없습니다.')).toBeVisible()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(card.queryByRole('table')).not.toBeInTheDocument()
  expect(sent).toBe(1)
})

const forbidden = () => HttpResponse.json({ code: 'FORBIDDEN', retryable: false }, { status: 403 })

test.each(writes.flatMap((write) => [200, 503].map((listed) => ({ ...write, listed }))))(
  '$action 요청이 거절되면(목록 $listed) 관리 권한을 다시 확인할 때까지 막고 확인 뒤 창과 입력을 닫는다',
  async ({ path, method, run, listed }) => {
    const held = holdResponse()
    let status = 200
    let sent = 0
    server.use(
      http.get(endpoint(base), () => answer(status, [order])),
      method(endpoint(path), () => {
        sent += 1
        status = listed
        server.use(
          http.get(endpoint('/me'), async () => {
            await held.pending
            return HttpResponse.json(admin)
          }),
        )
        return forbidden()
      }),
    )
    const { card, input, queryClient } = await showCard()
    await card.findByRole('table')
    await run(card, input)
    const pending = screen.getByRole('button', { name: /저장 중|삭제 중/ })
    expect(pending).toHaveAttribute('aria-disabled', 'true')
    await input.click(pending)
    expect(sent).toBe(1)
    held.release()
    // 쓰기 거절 직후에는 목록 재조회가 아직 끝나지 않아 안내가 하나만 보일 수 있다.
    if (listed === 503) {
      const key = ['tc-categories', admin.id, projectId]
      await waitFor(() => expect(queryClient.getQueryState(key)?.status).toBe('error'))
    }
    const notice = await card.findByRole('alert')
    expect(notice).toHaveTextContent('접근 권한이 없습니다.')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(notice.closest('[tabindex]')).toHaveFocus())
    expect(card.queryByRole('textbox')).not.toBeInTheDocument()
    const trash = card.getByRole('button', { name: '주문 삭제' })
    await waitFor(() => expect(trash).not.toHaveAttribute('aria-disabled'))
    await input.click(trash)
    expect(screen.getByRole('dialog', { name: '‘주문’ 삭제' })).toBeVisible()
    expect(card.queryByText('접근 권한이 없습니다.')).not.toBeInTheDocument()
    if (listed === 503) {
      await input.click(screen.getByRole('button', { name: '취소' }))
      expect(card.getByRole('alert')).toHaveTextContent('분류를 불러오지 못했습니다.')
      expect(card.getByRole('button', { name: '다시 시도' })).toBeVisible()
    }
  },
)

test('분류 쓰기가 거절되고 관리자 권한이 없어졌으면 관리 화면을 막는다', async () => {
  server.use(
    http.post(endpoint(`${base}/${order.id}/delete`), () => {
      server.use(http.get(endpoint('/me'), () => HttpResponse.json({ ...admin, role: 'user', isAdmin: false })))
      return forbidden()
    }),
  )
  const { card, input } = await openCard(() => [order])
  await input.click(card.getByRole('button', { name: '주문 삭제' }))
  await input.click(within(screen.getByRole('dialog')).getByRole('button', { name: '삭제' }))
  expect(await screen.findByText('접근 권한이 없습니다.')).toBeVisible()
  expect(screen.queryByRole('region', { name: 'TC 분류' })).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

test.each(
  writes.flatMap((write) =>
    sessions.filter((session) => session !== '같은 계정').map((session) => ({ ...write, session })),
  ),
)('분류 $action 요청이 거절되면 세션을 확인한다 · $session', async ({ session, path, method, run, action }) => {
  const { deny, check } = forbidWrite(server, admin, session)
  server.use(method(endpoint(path), deny))
  const { card, input } = await openCard(() => [order])
  await run(card, input)
  await check('접근 권한이 없습니다.', '저장하지 못했습니다. 다시 시도하세요.')
  if (session !== '조회 실패' && session !== '서버 오류') return
  const retry = vi.fn(() => forbidden())
  server.use(method(endpoint(path), retry))
  if (action === '삭제') {
    await input.click(within(screen.getByRole('dialog')).getByRole('button', { name: '삭제' }))
  } else {
    expect(card.getByRole('textbox')).toHaveValue('배송')
    await input.click(card.getByRole('button', { name: '저장' }))
  }
  await waitFor(() => expect(retry).toHaveBeenCalledOnce())
})

test.each(['삭제', '이름 변경'])('편집한 입력 없이 분류 %s 중 세션이 만료되면 로그인 화면을 연다', async (action) => {
  const deleting = action === '삭제'
  const method = deleting ? http.post : http.put
  server.use(
    method(endpoint(base + '/' + order.id + (deleting ? '/delete' : '')), () => {
      server.use(http.get(endpoint('/me'), () => refusal('SESSION_EXPIRED', 401)))
      return refusal('SESSION_EXPIRED', 401)
    }),
  )
  const { card, input } = await openCard(() => [order])
  await input.click(card.getByRole('button', { name: '주문 ' + action }))
  if (deleting) await input.click(within(screen.getByRole('dialog')).getByRole('button', { name: '삭제' }))
  else await input.click(card.getByRole('button', { name: '저장' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})
