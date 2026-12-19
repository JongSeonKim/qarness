import '@testing-library/jest-dom/vitest'

import { focusManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { testCases, tools } from '@/api/catalog'
import type {
  CaseDetail,
  CatalogItem,
  ContractError,
  CurrentUser,
  ProjectView,
  ProposalList,
  ToolDetail,
  ToolListItem,
} from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const endpoint = (path: string) => `*/api/v1/console${path}`
const user: CurrentUser = {
  id: '2bfb72c0-e61f-434a-b00a-afc512a1c1c9',
  email: 'writer@example.org',
  role: 'user',
  isAdmin: false,
  allProjectsAccess: false,
  accessibleProjects: [],
  adminCounts: null,
}
const project: ProjectView = { id: 'ed2dedf8-825e-494c-a377-dbd662dd3739', key: 'QA', name: '프로젝트', tcCount: 5 }
const projectB: ProjectView = {
  id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  key: 'QB',
  name: '프로젝트 B',
  tcCount: 0,
}
const caseId = '11111111-1111-4111-8111-111111111111'
const toolId = '22222222-2222-4222-8222-222222222222'
const secondToolId = '33333333-3333-4333-8333-333333333333'
const savedAt = new Date(new Date().getFullYear(), 11, 14, 15, 30, 0).toISOString()

const toolItem: ToolListItem = {
  id: toolId,
  key: 'TOOL-12',
  name: '주문 API 응답 확인',
  revision: 2,
  purpose: '주문 콘솔의 주문·재고 API 응답을 확인합니다.',
  requiresBrowserSession: false,
  bodyMarkdown: '주문 키를 확인한다.\n주문 키로 주문·재고 응답을 읽는다.',
  usedByTcCount: 1,
}
const secondTool: ToolListItem = {
  ...toolItem,
  id: secondToolId,
  key: 'TOOL-13',
  name: '결제 확인',
  purpose: '결제 응답을 확인합니다.',
}
const caseItem: CatalogItem = {
  id: caseId,
  key: 'TC-104',
  name: '주문 취소 후 재고 복구',
  revision: 3,
  tools: [{ id: toolId, name: toolItem.name }],
  updatedAt: savedAt,
}
const caseDetail = (overrides: Partial<CaseDetail> = {}): CaseDetail => ({
  savedByEmail: user.email,
  savedAt,
  id: caseId,
  key: caseItem.key,
  name: caseItem.name,
  revision: 3,
  outlineMarkdown: '취소 전 재고 수량을 기록합니다.',
  exclusiveRun: false,
  steps: [
    { stepNo: 1, title: '취소 전 재고 확인', bodyMarkdown: '주문 상품의 현재 수량을 기록한다.' },
    { stepNo: 2, title: '주문 취소', bodyMarkdown: '주문 취소 응답의 성공 여부를 확인한다.' },
  ],
  toolIds: [toolId],
  ...overrides,
})
const toolDetail = (overrides: Partial<ToolDetail> = {}): ToolDetail => ({
  savedByEmail: user.email,
  savedAt,
  id: toolId,
  key: toolItem.key,
  name: toolItem.name,
  revision: 2,
  purpose: toolItem.purpose,
  requiresBrowserSession: false,
  bodyMarkdown: toolItem.bodyMarkdown,
  ...overrides,
})

const server = setupServer(
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])),
  http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([caseItem])),
  http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([toolItem])),
  http.get(endpoint(`/projects/${project.id}/proposals`), () => HttpResponse.json<ProposalList>({ items: [] })),
  http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), () => HttpResponse.json(caseDetail())),
  http.get(endpoint(`/projects/${project.id}/tools/${toolId}`), () => HttpResponse.json(toolDetail())),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  focusManager.setFocused(undefined)
  server.resetHandlers()
  sessionStorage.clear()
  localStorage.clear()
})
afterAll(() => {
  server.close()
  vi.unstubAllGlobals()
})

function show(path: string) {
  sessionStorage.setItem('qarness-web:tab-user', user.id)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  const view = render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { queryClient, input: userEvent.setup(), router, view }
}

function refocus() {
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
}

const searchParams = (router: ReturnType<typeof makeRouter>) => new URLSearchParams(router.state.location.searchStr)

test('이전 rev는 그 버전 정의와 현재 버전 아님 배지를 보이고 현재 rev나 오래된 목록 값에는 배지가 없다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      return HttpResponse.json(
        rev === '2'
          ? caseDetail({
              revision: 2,
              name: '이전 취소 절차',
              outlineMarkdown: '이전 개요',
              steps: [{ stepNo: 1, title: '예전 단계', bodyMarkdown: '예전 내용' }],
            })
          : caseDetail(),
      )
    }),
  )

  const older = show(`/tcs/${caseId}?project=${project.key}&rev=2`)
  await waitForProjects(older.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '이전 취소 절차', level: 1 })).toBeVisible()
  expect(await screen.findByText('현재 버전 아님')).toBeVisible()
  const time = screen.getByText('12. 14. 15:30')
  expect(time.tagName).toBe('TIME')
  expect(time).toHaveAttribute('dateTime', savedAt)
  expect(time.closest('section')).toHaveTextContent('rev.2 · 저장 · writer@example.org · 12. 14. 15:30')
  older.view.unmount()
  cleanup()

  const current = show(`/tcs/${caseId}?project=${project.key}&rev=3`)
  await waitForProjects(current.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  await waitFor(() =>
    expect(current.queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('success'),
  )
  expect(screen.queryByText('현재 버전 아님')).not.toBeInTheDocument()
  current.view.unmount()
  cleanup()

  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([{ ...caseItem, revision: 1 }])),
  )
  const staleList = show(`/tcs/${caseId}?project=${project.key}&rev=2`)
  await waitForProjects(staleList.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '이전 취소 절차', level: 1 })).toBeVisible()
  await waitFor(() =>
    expect(staleList.queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('success'),
  )
  expect(screen.queryByText('현재 버전 아님')).not.toBeInTheDocument()
})

test('Tool 상세도 이전 rev에만 현재 버전 아님 배지를 보이고 브라우저 여부를 문장으로 표시한다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${toolId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      return HttpResponse.json(
        rev === '1' ? toolDetail({ revision: 1, name: '이전 Tool 이름', purpose: '첫 줄\n둘째 줄' }) : toolDetail(),
      )
    }),
  )
  const older = show(`/tools/${toolId}?project=${project.key}&rev=1`)
  await waitForProjects(older.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '이전 Tool 이름', level: 1 })).toBeVisible()
  expect(await screen.findByText('현재 버전 아님')).toBeVisible()
  expect(screen.getByText(/실행에 필요한 브라우저/).closest('p')).toHaveTextContent('실행에 필요한 브라우저 · 불필요')
  await waitFor(() => expect(screen.getByText(/첫 줄/).textContent).toBe('첫 줄\n둘째 줄'))
  older.view.unmount()
  cleanup()

  const current = show(`/tools/${toolId}?project=${project.key}&rev=2`)
  await waitForProjects(current.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: toolItem.name, level: 1 })).toBeVisible()
  await waitFor(() =>
    expect(current.queryClient.getQueryState(tools(user.id, project.id).queryKey)?.status).toBe('success'),
  )
  expect(screen.queryByText('현재 버전 아님')).not.toBeInTheDocument()
})

test('rev가 없거나 잘못됐으면 현재 버전을 연다', async () => {
  const requested: (string | null)[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      requested.push(new URL(request.url).searchParams.get('rev'))
      return HttpResponse.json(caseDetail())
    }),
  )
  for (const suffix of ['', '&rev=0', '&rev=-1', '&rev=abc', '&rev=1.5']) {
    const path = `/tcs/${caseId}?project=${project.key}${suffix}`
    const current = show(path)
    await waitForProjects(current.queryClient, user.id)
    expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
    expect(requested.at(-1)).toBeNull()
    current.view.unmount()
    cleanup()
  }
})

test('상세 맨 윗줄은 목록·제안 링크에 프로젝트를 붙이고 편집은 현재 버전을 연다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), () =>
      HttpResponse.json(caseDetail({ revision: 2, name: '이전 취소 절차' })),
    ),
    http.get(endpoint(`/projects/${project.id}/tools/${toolId}`), () =>
      HttpResponse.json(toolDetail({ revision: 1, name: '이전 Tool 이름' })),
    ),
  )

  const tc = show(`/tcs/${caseId}?project=${project.key}&rev=2`)
  await waitForProjects(tc.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '이전 취소 절차', level: 1 })).toBeVisible()
  expect(screen.getByRole('link', { name: 'TC 목록' })).toHaveAttribute('href', `/tcs?project=${project.key}`)
  expect(screen.getByRole('link', { name: '편집' })).toHaveAttribute(
    'href',
    `/tcs/${caseId}/edit?project=${project.key}`,
  )
  tc.view.unmount()
  cleanup()

  const tool = show(`/tools/${toolId}?project=${project.key}&rev=1`)
  await waitForProjects(tool.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '이전 Tool 이름', level: 1 })).toBeVisible()
  expect(screen.getByRole('link', { name: 'Tool 목록' })).toHaveAttribute('href', `/tools?project=${project.key}`)
  const proposalLink = screen.getByRole('link', { name: '이 항목 제안' })
  const proposalUrl = new URL(proposalLink.getAttribute('href') ?? '', 'http://example.test')
  expect(proposalUrl.pathname).toBe('/proposals')
  expect(proposalUrl.searchParams.get('project')).toBe(project.id)
  expect(proposalUrl.searchParams.get('targetId')).toBe(toolId)
  expect(screen.getByRole('link', { name: '편집' })).toHaveAttribute(
    'href',
    `/tools/${toolId}/edit?project=${project.key}`,
  )
})

test('TC 목록에서 상세를 열고 참조 Tool을 거쳐 Tool 상세의 걸러진 TC 목록을 연다', async () => {
  const relatedCases = [
    caseItem,
    ...Array.from({ length: 4 }, (_, index) => ({
      ...caseItem,
      id: `44444444-4444-4444-8444-44444444444${index}`,
      key: `TC-20${index}`,
      name: `추가 검사 ${index}`,
      revision: 1,
      tools: [{ id: toolId, name: toolItem.name }],
    })),
  ]
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json(relatedCases)),
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), () => HttpResponse.json(caseDetail())),
    http.get(endpoint(`/projects/${project.id}/tools/${toolId}`), () => HttpResponse.json(toolDetail())),
  )
  const { queryClient, input, router } = show(`/tcs?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await input.click(await screen.findByRole('link', { name: caseItem.name }))
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  expect(router.state.location.pathname).toBe(`/tcs/${caseId}`)
  expect(searchParams(router).get('project')).toBe(project.key)

  expect(screen.getByRole('heading', { name: '참조 Tool (1)' })).toBeVisible()
  await input.click(await screen.findByRole('link', { name: toolItem.name }))
  expect(await screen.findByRole('heading', { name: toolItem.name, level: 1 })).toBeVisible()
  expect(router.state.location.pathname).toBe(`/tools/${toolId}`)
  expect(searchParams(router).get('project')).toBe(project.key)

  const relatedHeading = await screen.findByRole('heading', { name: '이 Tool을 쓰는 TC (5)' })
  const relatedCard = relatedHeading.closest('section')
  expect(relatedCard).not.toBeNull()
  const related = within(relatedCard!)
  for (const item of relatedCases.slice(0, 4)) {
    expect(related.getByRole('link', { name: `${item.key} · ${item.name}` })).toBeVisible()
  }
  expect(
    related.queryByRole('link', { name: `${relatedCases[4]!.key} · ${relatedCases[4]!.name}` }),
  ).not.toBeInTheDocument()
  await input.click(related.getByRole('link', { name: 'TC 목록에서 모두 보기' }))

  expect(await screen.findByRole('combobox', { name: '참조 Tool' })).toHaveTextContent(toolItem.name)
  expect(screen.getByRole('status')).toHaveTextContent('5 / 5개')
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
  expect(searchParams(router).get('project')).toBe(project.key)
  expect(searchParams(router).get('tool')).toBe(toolId)
  for (const item of relatedCases) {
    expect(screen.getByRole('link', { name: item.name })).toBeVisible()
  }
})

test('단계 번호는 보이는 순서를 쓰고 단계 목록에서 고른 단계 제목에 초점을 두며 Esc로 접는다', async () => {
  const scroll = vi.spyOn(Element.prototype, 'scrollIntoView')
  const steps = [
    { stepNo: 5, title: '첫 제목', bodyMarkdown: '첫 본문' },
    { stepNo: 2, title: '둘째 제목', bodyMarkdown: '둘째 본문' },
    { stepNo: 9, title: '셋째 제목', bodyMarkdown: '셋째 본문' },
  ]
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), () => HttpResponse.json(caseDetail({ steps }))),
  )
  const { queryClient, input } = show(`/tcs/${caseId}?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  const first = await screen.findByRole('heading', { name: /첫 제목/, level: 3 })
  expect(within(first).getByText('S1')).toBeVisible()
  expect(within(first).queryByText('S5')).not.toBeInTheDocument()
  const second = screen.getByRole('heading', { name: /둘째 제목/, level: 3 })
  expect(within(second).getByText('S2')).toBeVisible()
  const third = screen.getByRole('heading', { name: /셋째 제목/, level: 3 })
  expect(within(third).getByText('S3')).toBeVisible()

  const toggle = screen.getByRole('button', { name: '단계로 이동 (3)' })
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await input.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  const item = await screen.findByRole('button', { name: 'S2 둘째 제목' })
  await input.click(item)
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('button', { name: 'S2 둘째 제목' })).not.toBeInTheDocument()
  expect(second).toHaveFocus()
  expect(scroll).toHaveBeenCalled()

  await input.click(toggle)
  await screen.findByRole('button', { name: 'S3 셋째 제목' })
  await input.keyboard('{Escape}')
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('button', { name: 'S3 셋째 제목' })).not.toBeInTheDocument()
  expect(toggle).toHaveFocus()
  scroll.mockRestore()
})

test('목록 조회만 실패해도 정의를 보이고 참조 Tool 수와 다시 시도를 보이며 초점을 유지한다', async () => {
  let fail = true
  let listRequests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      listRequests += 1
      return fail
        ? HttpResponse.json<ContractError>(
            { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
            { status: 503 },
          )
        : HttpResponse.json([toolItem, secondTool])
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), () =>
      HttpResponse.json(caseDetail({ toolIds: [toolId, secondToolId] })),
    ),
  )
  const { queryClient, input } = show(`/tcs/${caseId}?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  expect(screen.getByRole('heading', { name: '참조 Tool (2)' })).toBeVisible()
  expect(await screen.findByRole('alert')).toHaveTextContent('불러오지 못했습니다.')
  expect(screen.queryByRole('link', { name: toolItem.name })).not.toBeInTheDocument()

  fail = false
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('link', { name: toolItem.name })).toBeVisible()
  expect(screen.getByRole('link', { name: secondTool.name })).toBeVisible()
  expect(listRequests).toBe(2)
  expect(document.activeElement).not.toBe(document.body)
  expect(document.activeElement).toHaveAttribute('tabindex', '-1')
})

test('목록 재조회에 실패하면 이전 참조 Tool과 대기 제안 수를 지금 값처럼 보이지 않는다', async () => {
  let toolsFail = false
  let proposalsFail = false
  let toolRequests = 0
  let proposalRequests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      toolRequests += 1
      return toolsFail
        ? HttpResponse.json({ code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true }, { status: 503 })
        : HttpResponse.json([toolItem])
    }),
    http.get(endpoint(`/projects/${project.id}/proposals`), () => {
      proposalRequests += 1
      if (proposalsFail)
        return HttpResponse.json({ code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true }, { status: 503 })
      return HttpResponse.json<ProposalList>({
        items: [
          {
            proposalId: '99999999-9999-4999-8999-999999999999',
            proposalKey: 'P-18',
            projectId: project.id,
            submitterKind: 'author_agent',
            originRoundId: null,
            entity: 'tc',
            operation: 'update',
            targetId: caseId,
            targetKey: caseItem.key,
            baseRevision: 2,
            name: caseItem.name,
            reason: '재고 복구 단계를 고칩니다.',
            submittedAt: savedAt,
            state: 'pending',
            canDecide: true,
          },
        ],
      })
    }),
  )
  const { queryClient } = show(`/tcs/${caseId}?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('link', { name: toolItem.name })).toBeVisible()
  expect(await screen.findByRole('link', { name: '대기 제안 1' })).toBeVisible()

  toolsFail = true
  proposalsFail = true
  refocus()
  await waitFor(() => expect(toolRequests).toBe(2))
  await waitFor(() => expect(proposalRequests).toBe(2))
  expect(await screen.findByRole('alert')).toHaveTextContent('불러오지 못했습니다.')
  expect(screen.queryByRole('link', { name: toolItem.name })).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '대기 제안 1' })).not.toBeInTheDocument()
})

test('Tool 상세는 TC 목록 조회만 실패해도 정의를 보이고 이 Tool을 쓰는 TC 칸에 다시 시도를 둔다', async () => {
  let fail = true
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => {
      return fail
        ? HttpResponse.json<ContractError>(
            { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
            { status: 503 },
          )
        : HttpResponse.json([caseItem])
    }),
  )
  const { queryClient, input } = show(`/tools/${toolId}?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: toolItem.name, level: 1 })).toBeVisible()
  expect(screen.getByRole('heading', { name: '이 Tool을 쓰는 TC' })).toBeVisible()
  expect(await screen.findByRole('alert')).toHaveTextContent('불러오지 못했습니다.')

  fail = false
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('link', { name: `${caseItem.key} · ${caseItem.name}` })).toBeVisible()
  expect(screen.getByRole('heading', { name: '이 Tool을 쓰는 TC (1)' })).toBeVisible()
  expect(document.activeElement).not.toBe(document.body)
  expect(document.activeElement).toHaveAttribute('tabindex', '-1')
})

test('다른 rev로 옮기는 동안 앞 화면의 정의를 남기지 않는다', async () => {
  const started = holdResponse()
  const held = holdResponse()
  let navigate: (() => void) | null = null
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), async ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '1') {
        started.release()
        await held.pending
        return HttpResponse.json(caseDetail({ revision: 1, name: '첫 번째 버전' }))
      }
      return HttpResponse.json(caseDetail({ revision: 2, name: '두 번째 버전' }))
    }),
  )
  const { queryClient, router } = show(`/tcs/${caseId}?project=${project.key}&rev=2`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '두 번째 버전', level: 1 })).toBeVisible()
  navigate = () => {
    void router.navigate({
      to: '/tcs/$caseId',
      params: { caseId },
      search: { project: project.key, rev: 1 },
    })
  }
  act(() => {
    navigate?.()
  })
  await started.pending
  expect(screen.queryByRole('heading', { name: '두 번째 버전' })).not.toBeInTheDocument()
  expect(await screen.findByRole('status')).toHaveTextContent('불러오는 중')
  held.release()
  expect(await screen.findByRole('heading', { name: '첫 번째 버전', level: 1 })).toBeVisible()
})

test('참조 Tool이 없는 TC는 Tool 목록을 받기 전이나 실패해도 참조 Tool 없음이다', async () => {
  const hold = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), () =>
      HttpResponse.json(caseDetail({ toolIds: [] })),
    ),
    http.get(endpoint(`/projects/${project.id}/tools`), async () => {
      await hold.pending
      return HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
        { status: 503 },
      )
    }),
  )
  const { queryClient } = show(`/tcs/${caseId}?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  expect(screen.getByText('참조 Tool 없음')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()

  hold.release()
  await waitFor(() => expect(queryClient.getQueryState(tools(user.id, project.id).queryKey)?.status).toBe('error'))
  expect(screen.getByText('참조 Tool 없음')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('상세 본문의 일반 링크는 같은 탭에서 연다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), () =>
      HttpResponse.json(caseDetail({ outlineMarkdown: '[문서](https://example.org/doc)' })),
    ),
  )
  const { queryClient } = show(`/tcs/${caseId}?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  const link = await screen.findByRole('link', { name: '문서' })
  expect(link).not.toHaveAttribute('target')
  expect(link).not.toHaveAttribute('rel')
})
