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
import { caseRunHandlers, runHistoryBody } from '@/test/case-runs'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { holdRequest, holdResponse } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'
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
  categoryIds: [],
  categories: [],
  id: caseId,
  key: 'TC-104',
  name: '주문 취소 후 재고 복구',
  revision: 3,
  tools: [{ id: toolId, name: toolItem.name }],
  updatedAt: savedAt,
}
const caseDetail = (overrides: Partial<CaseDetail> = {}): CaseDetail => ({
  categoryIds: [],
  categories: [],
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
  inboxHandler,
  workloadHandler,
  environmentHandler,
  ...caseRunHandlers,
  http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),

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

test.each([
  { result: 'same', focusTarget: '원래 행' },
  { result: 'another', focusTarget: '검색칸' },
  { result: 'empty', focusTarget: '화면 제목' },
])('없는 TC에서 목록으로 돌아올 때 검색 조건과 초점을 복원한다 ($focusTarget)', async ({ result }) => {
  const listed = { ...caseItem, name: '비밀 주문 취소' }
  const list = endpoint(`/projects/${project.id}/test-cases`)
  server.use(
    http.get(list, () => HttpResponse.json([listed])),
    http.get(`${list}/${caseId}`, () =>
      HttpResponse.json<ContractError>({ code: 'NOT_FOUND', reason: 'Not found', retryable: false }, { status: 404 }),
    ),
  )
  const { input, router } = show(`/tcs?project=${project.key}&q=비밀`)
  const row = await screen.findByRole('link', { name: new RegExp(listed.name) })
  await input.click(row)
  expect(await screen.findByRole('heading', { name: 'TC를 찾을 수 없습니다' })).toBeVisible()
  const another = { ...listed, id: '44444444-4444-4444-8444-444444444444', name: '비밀 주문 조회' }
  if (result !== 'same') server.use(http.get(list, () => HttpResponse.json(result === 'empty' ? [] : [another])))
  await input.click(screen.getByRole('link', { name: '목록으로' }))

  expect(searchParams(router).get('q')).toBe('비밀')
  if (result === 'empty') {
    expect(await screen.findByRole('heading', { name: '이 프로젝트에 TC가 없습니다.' })).toBeVisible()
    expect(screen.queryByRole('textbox', { name: '이름 · 키 검색' })).not.toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('heading', { name: 'TC 목록', level: 1 })).toHaveFocus())
  } else {
    const search = await screen.findByRole('textbox', { name: '이름 · 키 검색' })
    expect(search).toHaveValue('비밀')
    const target = result === 'same' ? await screen.findByRole('link', { name: listed.name }) : search
    if (result === 'another') await screen.findByRole('link', { name: another.name })
    await waitFor(() => expect(target).toHaveFocus())
  }
})

test.each(['검색칸', '화면 제목'])(
  '없는 Tool에서 목록으로 돌아오면 검색 조건을 복원하고 %s에 초점을 둔다',
  async (focusTarget) => {
    const list = endpoint(`/projects/${project.id}/tools`)
    server.use(
      http.get(`${list}/${toolId}`, () =>
        HttpResponse.json<ContractError>({ code: 'NOT_FOUND', reason: 'Not found', retryable: false }, { status: 404 }),
      ),
    )
    const { input, router } = show(`/tools?project=${project.key}&q=주문`)
    await input.click(await screen.findByRole('link', { name: toolItem.name }))
    expect(await screen.findByRole('heading', { name: 'Tool을 찾을 수 없습니다' })).toBeVisible()
    server.use(http.get(list, () => HttpResponse.json(focusTarget === '검색칸' ? [secondTool] : [])))
    await input.click(screen.getByRole('link', { name: '목록으로' }))

    expect(searchParams(router).get('q')).toBe('주문')
    if (focusTarget === '검색칸') {
      expect(await screen.findByRole('heading', { name: '검색 결과가 없습니다' })).toBeVisible()
      const search = screen.getByRole('textbox', { name: '이름 또는 용도 검색' })
      expect(search).toHaveValue('주문')
      await waitFor(() => expect(search).toHaveFocus())
    } else {
      expect(await screen.findByRole('heading', { name: '등록된 Tool이 없습니다' })).toBeVisible()
      await waitFor(() => expect(screen.getByRole('heading', { name: 'Tool 목록', level: 1 })).toHaveFocus())
    }
  },
)

test('이전 rev는 그 버전 정의와 현재 버전 아님 배지를 보이고 현재 rev나 오래된 목록 값에는 배지가 없다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      return HttpResponse.json(
        rev === '2'
          ? caseDetail({
              revision: 2,
              name: '이전 취소 절차',
              categories: [{ id: 'ffffffff-ffff-4fff-8fff-fffffffffff1', name: '이전 주문' }],
              categoryIds: ['ffffffff-ffff-4fff-8fff-fffffffffff1'],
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
  expect(within(screen.getByRole('list', { name: '분류' })).getByText('이전 주문')).toBeVisible()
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
  const definitionCard = screen.getByRole('heading', { name: '이전 Tool 이름', level: 1 }).closest('section')
  expect(definitionCard).not.toBeNull()
  await waitFor(() => expect(within(definitionCard!).getByText(/첫 줄/).textContent).toBe('첫 줄\n둘째 줄'))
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
    requested.length = 0
    const path = `/tcs/${caseId}?project=${project.key}${suffix}`
    const current = show(path)
    await waitForProjects(current.queryClient, user.id)
    expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
    await waitFor(() =>
      expect(current.queryClient.getQueryState(['catalog-detail', user.id, project.id, 'tc', caseId, 2])?.status).toBe(
        'success',
      ),
    )
    await waitFor(() =>
      expect(current.queryClient.getQueryState(['catalog-detail', user.id, project.id, 'tc', caseId, 3])?.status).toBe(
        'success',
      ),
    )
    const invalid = suffix ? suffix.slice('&rev='.length) : null
    if (invalid !== null) expect(requested).not.toContain(invalid)
    expect(requested).toContain(null)
    expect(requested.every((rev) => rev === null || rev === '2' || rev === '3')).toBe(true)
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
  expect(screen.getByRole('status')).toHaveTextContent('TC 5개 중 5개')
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

test('저장 버전은 최신순 항목을 보이고 고른 버전의 정의를 주소에 남기며 뒤로 가기로 돌아온다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      return HttpResponse.json(rev === '2' ? caseDetail({ revision: 2, name: '두 번째 버전' }) : caseDetail())
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${caseId}?project=${project.key}&rev=3`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  await waitFor(() =>
    expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('success'),
  )
  const main = document.querySelector<HTMLElement>('main[data-scroll-restoration-id="main"]')
  expect(main).not.toBeNull()
  main!.scrollTop = 180

  const select = screen.getByRole('combobox', { name: '저장 버전' })
  expect(select).toHaveTextContent('rev.3 (현재)')
  await input.click(select)
  const listbox = await screen.findByRole('listbox', { name: '저장 버전' })
  expect(
    within(listbox)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['rev.3 (현재)', 'rev.2', 'rev.1'])
  await input.click(within(listbox).getByRole('option', { name: 'rev.2' }))

  expect(await screen.findByRole('heading', { name: '두 번째 버전', level: 1 })).toBeVisible()
  await waitFor(() => expect(searchParams(router).get('rev')).toBe('2'))
  expect(searchParams(router).get('project')).toBe(project.key)
  expect(screen.getByRole('combobox', { name: '저장 버전' })).toHaveFocus()
  expect(main!.scrollTop).toBe(180)

  act(() => {
    router.history.back()
  })
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  await waitFor(() => expect(searchParams(router).get('rev')).toBe('3'))
})

test('주소에 rev가 없을 때 이미 고른 현재 버전 항목을 다시 골라도 주소에 rev를 붙이지 않는다', async () => {
  const { queryClient, input, router } = show(`/tcs/${caseId}?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  await waitFor(() =>
    expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('success'),
  )

  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  const listbox = await screen.findByRole('listbox', { name: '저장 버전' })
  await input.click(within(listbox).getByRole('option', { name: 'rev.3 (현재)' }))
  await waitFor(() => expect(screen.queryByRole('listbox', { name: '저장 버전' })).not.toBeInTheDocument())
  expect(searchParams(router).get('rev')).toBeNull()
  expect(searchParams(router).get('project')).toBe(project.key)
  expect(screen.getByRole('combobox', { name: '저장 버전' })).toHaveFocus()
})

test('이전 버전에서 현재 버전을 고르면 주소에 현재 번호를 쓴다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      return HttpResponse.json(rev === '2' ? caseDetail({ revision: 2, name: '두 번째 버전' }) : caseDetail())
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${caseId}?project=${project.key}&rev=2`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '두 번째 버전', level: 1 })).toBeVisible()
  await waitFor(() =>
    expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('success'),
  )
  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  const listbox = await screen.findByRole('listbox', { name: '저장 버전' })
  await input.click(within(listbox).getByRole('option', { name: 'rev.3 (현재)' }))
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  await waitFor(() => expect(searchParams(router).get('rev')).toBe('3'))
  expect(searchParams(router).get('project')).toBe(project.key)
})

test('목록을 받기 전에는 주소의 rev까지만 보이고 목록을 받으면 현재 버전을 붙인다', async () => {
  const list = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), async () => {
      await list.pending
      return HttpResponse.json([caseItem])
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      return HttpResponse.json(rev === '2' ? caseDetail({ revision: 2, name: '예전 버전' }) : caseDetail())
    }),
  )
  const { queryClient, input } = show(`/tcs/${caseId}?project=${project.key}&rev=2`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '예전 버전', level: 1 })).toBeVisible()
  expect(screen.queryByRole('heading', { name: '저장 버전 비교' })).not.toBeInTheDocument()

  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  let listbox = await screen.findByRole('listbox', { name: '저장 버전' })
  expect(
    within(listbox)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['rev.2', 'rev.1'])
  await input.keyboard('{Escape}')

  list.release()
  await waitFor(() =>
    expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('success'),
  )
  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  listbox = await screen.findByRole('listbox', { name: '저장 버전' })
  expect(
    within(listbox)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['rev.3 (현재)', 'rev.2', 'rev.1'])
  await input.keyboard('{Escape}')
  expect(screen.getByRole('heading', { name: '저장 버전 비교' })).toBeVisible()
})

test('목록 값이 열어 본 버전보다 낮으면 열어 본 버전을 현재로 본다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([{ ...caseItem, revision: 1 }])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), () =>
      HttpResponse.json(caseDetail({ revision: 2, name: '예전 버전' })),
    ),
  )
  const { queryClient, input } = show(`/tcs/${caseId}?project=${project.key}&rev=2`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '예전 버전', level: 1 })).toBeVisible()
  await waitFor(() =>
    expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('success'),
  )
  expect(screen.getByRole('combobox', { name: '저장 버전' })).toHaveTextContent('rev.2 (현재)')
  expect(screen.queryByText('현재 버전 아님')).not.toBeInTheDocument()
  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  const listbox = await screen.findByRole('listbox', { name: '저장 버전' })
  expect(
    within(listbox)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['rev.2 (현재)', 'rev.1'])
})

test('저장 버전을 고르는 동안 초점을 다른 곳으로 옮기면 새 정의가 보여도 초점을 빼앗지 않는다', async () => {
  const started = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), async ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '2') {
        started.release()
        await held.pending
        return HttpResponse.json(caseDetail({ revision: 2, name: '두 번째 버전' }))
      }
      return HttpResponse.json(caseDetail())
    }),
  )
  const { queryClient, input } = show(`/tcs/${caseId}?project=${project.key}&rev=3`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  await input.click(await screen.findByRole('option', { name: 'rev.2' }))
  await started.pending
  expect(screen.getByRole('status')).toHaveTextContent('불러오는 중')

  const home = screen.getByRole('link', { name: '홈' })
  act(() => {
    home.focus()
  })
  held.release()
  expect(await screen.findByRole('heading', { name: '두 번째 버전', level: 1 })).toBeVisible()
  expect(home).toHaveFocus()
  expect(screen.getByRole('combobox', { name: '저장 버전' })).not.toHaveFocus()
})

test('TC 비교는 기본값으로 현재 바로 앞 버전과 현재를 읽고 바뀐 필드만 보여 준다', async () => {
  const requested: (string | null)[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      requested.push(rev)
      return HttpResponse.json(rev === '2' ? caseDetail({ revision: 2, name: '이전 이름' }) : caseDetail())
    }),
  )
  const { queryClient } = show(`/tcs/${caseId}?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  const compareHeading = await screen.findByRole('heading', { name: '저장 버전 비교' })
  const compareCard = compareHeading.closest('section')
  const bodyCard = screen.getByRole('heading', { name: 'TC 본문' }).closest('section')
  expect(compareCard).not.toBeNull()
  expect(bodyCard).not.toBeNull()
  expect(bodyCard!.compareDocumentPosition(compareCard!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

  const compare = within(compareCard!)
  expect(compare.getByRole('combobox', { name: '비교 기준 버전' })).toHaveTextContent('rev.2')
  expect(compare.getByRole('combobox', { name: '비교 대상 버전' })).toHaveTextContent('rev.3 (현재)')
  expect(await compare.findByRole('heading', { name: '이름', level: 3 })).toBeVisible()
  expect(compare.getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)).toEqual(['이름'])
  expect(compare.getByText('이전 이름').closest('del')).toBeVisible()
  expect(compare.getByText(caseItem.name).closest('ins')).toBeVisible()
  expect(requested).toEqual(expect.arrayContaining(['2', '3']))
})

test('Tool 비교는 사용법과 이 Tool을 쓰는 TC 사이에 있고 바뀐 필드만 보여 준다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${toolId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      return HttpResponse.json(rev === '1' ? toolDetail({ revision: 1, purpose: '이전 용도' }) : toolDetail())
    }),
  )
  const { queryClient } = show(`/tools/${toolId}?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: toolItem.name, level: 1 })).toBeVisible()
  const compareHeading = await screen.findByRole('heading', { name: '저장 버전 비교' })
  const compareCard = compareHeading.closest('section')
  const usageCard = screen.getByRole('heading', { name: '실행 Agent가 읽는 사용법' }).closest('section')
  const relatedCard = screen.getByRole('heading', { name: '이 Tool을 쓰는 TC (1)' }).closest('section')
  expect(compareCard).not.toBeNull()
  expect(usageCard).not.toBeNull()
  expect(relatedCard).not.toBeNull()
  expect(usageCard!.compareDocumentPosition(compareCard!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(compareCard!.compareDocumentPosition(relatedCard!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

  const compare = within(compareCard!)
  expect(compare.getByRole('combobox', { name: '비교 기준 버전' })).toHaveTextContent('rev.1')
  expect(compare.getByRole('combobox', { name: '비교 대상 버전' })).toHaveTextContent('rev.2 (현재)')
  expect(await compare.findByRole('heading', { name: '용도', level: 3 })).toBeVisible()
  expect(compare.getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)).toEqual(['용도'])
  expect(compare.getByText('이전 용도').closest('del')).toBeVisible()
  expect(compare.getByText(toolItem.purpose).closest('ins')).toBeVisible()
})

test.each([
  {
    label: 'TC',
    path: `/tcs/${caseId}?project=${project.key}&rev=3&from=3&to=3`,
    detailPath: `/projects/${project.id}/test-cases/${caseId}`,
    detail: (rev: string | null) => caseDetail({ revision: rev === null ? 3 : Number(rev) }),
    expected: ['3'],
  },
  {
    label: 'Tool',
    path: `/tools/${toolId}?project=${project.key}&rev=2&from=2&to=2`,
    detailPath: `/projects/${project.id}/tools/${toolId}`,
    detail: (rev: string | null) => toolDetail({ revision: rev === null ? 2 : Number(rev) }),
    expected: ['2'],
  },
])('$label 비교는 같은 버전이면 안내만 보이고 새 요청이 없다', async ({ path, detailPath, detail, expected }) => {
  const requested: (string | null)[] = []
  server.use(
    http.get(endpoint(detailPath), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      requested.push(rev)
      return HttpResponse.json(detail(rev))
    }),
  )
  const { queryClient } = show(path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '저장 버전 비교' })).toBeVisible()
  expect(screen.getByText('서로 다른 저장 버전을 고르세요')).toBeVisible()
  expect(screen.queryByText('변경 전')).not.toBeInTheDocument()
  expect(requested).toEqual(expected)
})

test.each([
  { code: 'FORBIDDEN', status: 403, message: '이 화면에 접근할 권한이 없습니다.' },
  { code: 'NOT_FOUND', status: 404, message: '프로젝트 또는 항목을 찾을 수 없습니다.' },
])('$code 버전은 내용을 보이지 않고 권한·항목 오류 글을 보인다', async ({ code, status, message }) => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '1') {
        return HttpResponse.json({ code, reason: code, retryable: false }, { status })
      }
      return HttpResponse.json(caseDetail())
    }),
  )
  const { queryClient } = show(`/tcs/${caseId}?project=${project.key}&rev=3&from=1&to=3`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '저장 버전 비교' })).toBeVisible()
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  expect(screen.queryByText('변경 전')).not.toBeInTheDocument()
  expect(screen.queryByText('변경 없음')).not.toBeInTheDocument()
})

test('권한 없는 버전으로 바꾸면 이전 비교 결과를 남기지 않는다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '1')
        return HttpResponse.json({ code: 'FORBIDDEN', reason: 'Forbidden', retryable: false }, { status: 403 })
      if (rev === '2') return HttpResponse.json(caseDetail({ revision: 2, name: '두 번째 버전' }))
      return HttpResponse.json(caseDetail())
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${caseId}?project=${project.key}&rev=3&from=2&to=3`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByText('두 번째 버전')).toBeVisible()
  expect(screen.getByText('저장 버전 비교').closest('section')).toHaveTextContent('두 번째 버전')

  await input.click(screen.getByRole('combobox', { name: '비교 기준 버전' }))
  const listbox = await screen.findByRole('listbox', { name: '비교 기준 버전' })
  await input.click(within(listbox).getByRole('option', { name: 'rev.1' }))
  await waitFor(() => expect(searchParams(router).get('from')).toBe('1'))
  expect(await screen.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  const compareCard = screen.getByRole('heading', { name: '저장 버전 비교' }).closest('section')
  expect(compareCard).not.toBeNull()
  expect(within(compareCard!).queryByText('두 번째 버전')).not.toBeInTheDocument()
  expect(within(compareCard!).queryByText('변경 전')).not.toBeInTheDocument()
})

test('비교 버전을 바꾸면 주소만 replace로 바꾸고 상세를 다시 읽지 않으며 초점과 스크롤을 유지한다', async () => {
  const detailRequests: (string | null)[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      detailRequests.push(rev)
      if (rev === '1') return HttpResponse.json(caseDetail({ revision: 1, name: '첫 번째 버전' }))
      if (rev === '2') return HttpResponse.json(caseDetail({ revision: 2, name: '두 번째 버전' }))
      return HttpResponse.json(caseDetail())
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${caseId}?project=${project.key}&rev=3&from=2&to=3`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByText('두 번째 버전')).toBeVisible()
  const main = document.querySelector<HTMLElement>('main[data-scroll-restoration-id="main"]')
  expect(main).not.toBeNull()
  main!.scrollTop = 240
  const rev3Requests = detailRequests.filter((rev) => rev === '3').length
  const historyLength = router.history.length

  const fromSelect = screen.getByRole('combobox', { name: '비교 기준 버전' })
  await input.click(fromSelect)
  const listbox = await screen.findByRole('listbox', { name: '비교 기준 버전' })
  await input.click(within(listbox).getByRole('option', { name: 'rev.1' }))
  expect(await screen.findByText('첫 번째 버전')).toBeVisible()
  await waitFor(() => expect(searchParams(router).get('from')).toBe('1'))
  expect(searchParams(router).get('to')).toBe('3')
  expect(searchParams(router).get('rev')).toBe('3')
  expect(fromSelect).toHaveFocus()
  expect(main!.scrollTop).toBe(240)
  expect(detailRequests.filter((rev) => rev === '3')).toHaveLength(rev3Requests)
  expect(router.history.length).toBe(historyLength)
})

test('비교 주소의 from,to가 현재보다 크면 기본값을 쓰고 저장 버전을 바꿔도 남긴다', async () => {
  const requested: (string | null)[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      requested.push(rev)
      if (rev === '1') return HttpResponse.json(caseDetail({ revision: 1, name: '첫 번째 버전' }))
      if (rev === '2') return HttpResponse.json(caseDetail({ revision: 2, name: '두 번째 버전' }))
      return HttpResponse.json(caseDetail())
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${caseId}?project=${project.key}&rev=3&from=9&to=9`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '저장 버전 비교' })).toBeVisible()
  expect(screen.getByRole('combobox', { name: '비교 기준 버전' })).toHaveTextContent('rev.2')
  expect(screen.getByRole('combobox', { name: '비교 대상 버전' })).toHaveTextContent('rev.3 (현재)')
  expect(requested).toEqual(expect.arrayContaining(['2', '3']))
  expect(requested).not.toContain('9')

  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  const listbox = await screen.findByRole('listbox', { name: '저장 버전' })
  await input.click(within(listbox).getByRole('option', { name: 'rev.2' }))
  expect(await screen.findByRole('heading', { name: '두 번째 버전', level: 1 })).toBeVisible()
  await waitFor(() => expect(searchParams(router).get('rev')).toBe('2'))
  expect(searchParams(router).get('from')).toBe('9')
  expect(searchParams(router).get('to')).toBe('9')
  expect(screen.getByRole('combobox', { name: '비교 기준 버전' })).toHaveTextContent('rev.2')
})

test('저장 버전을 바꿔도 주소의 비교 from,to는 남는다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '1') return HttpResponse.json(caseDetail({ revision: 1, name: '첫 번째 버전' }))
      if (rev === '2') return HttpResponse.json(caseDetail({ revision: 2, name: '두 번째 버전' }))
      return HttpResponse.json(caseDetail())
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${caseId}?project=${project.key}&rev=3&from=1&to=3`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByText('첫 번째 버전')).toBeVisible()

  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  const listbox = await screen.findByRole('listbox', { name: '저장 버전' })
  await input.click(within(listbox).getByRole('option', { name: 'rev.2' }))
  expect(await screen.findByRole('heading', { name: '두 번째 버전', level: 1 })).toBeVisible()
  await waitFor(() => expect(searchParams(router).get('rev')).toBe('2'))
  expect(searchParams(router).get('from')).toBe('1')
  expect(searchParams(router).get('to')).toBe('3')
})

test('비교 선택을 빨리 바꾸면 늦게 도착한 이전 버전 결과를 보이지 않는다', async () => {
  const started = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), async ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '1') {
        started.release()
        await held.pending
        return HttpResponse.json(caseDetail({ revision: 1, name: '첫 번째 버전' }))
      }
      if (rev === '2') return HttpResponse.json(caseDetail({ revision: 2, name: '두 번째 버전' }))
      return HttpResponse.json(caseDetail())
    }),
  )
  const { queryClient, input } = show(`/tcs/${caseId}?project=${project.key}&rev=3&from=2&to=3`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByText('두 번째 버전')).toBeVisible()

  await input.click(screen.getByRole('combobox', { name: '비교 기준 버전' }))
  await input.click(await screen.findByRole('option', { name: 'rev.1' }))
  await started.pending
  expect(screen.getByText('불러오는 중')).toBeVisible()

  await input.click(screen.getByRole('combobox', { name: '비교 기준 버전' }))
  await input.click(await screen.findByRole('option', { name: 'rev.2' }))
  expect(await screen.findByText('두 번째 버전')).toBeVisible()

  held.release()
  await waitFor(() => expect(screen.queryByText('불러오는 중')).not.toBeInTheDocument())
  expect(screen.queryByText('첫 번째 버전')).not.toBeInTheDocument()
  expect(screen.getByText('두 번째 버전')).toBeVisible()
})

test.each([
  {
    label: 'TC',
    path: `/tcs/${caseId}?project=${project.key}`,
    listPath: `/projects/${project.id}/test-cases`,
    detailPath: `/projects/${project.id}/test-cases/${caseId}`,
    list: [{ ...caseItem, revision: 1 }],
    detail: caseDetail({ revision: 1 }),
    listKey: testCases(user.id, project.id).queryKey,
  },
  {
    label: 'Tool',
    path: `/tools/${toolId}?project=${project.key}`,
    listPath: `/projects/${project.id}/tools`,
    detailPath: `/projects/${project.id}/tools/${toolId}`,
    list: [{ ...toolItem, revision: 1 }],
    detail: toolDetail({ revision: 1 }),
    listKey: tools(user.id, project.id).queryKey,
  },
])('$label 버전이 1개면 비교 카드를 두지 않는다', async ({ path, listPath, detailPath, list, detail, listKey }) => {
  server.use(
    http.get(endpoint(listPath), () => HttpResponse.json(list)),
    http.get(endpoint(detailPath), () => HttpResponse.json(detail)),
  )
  const { queryClient } = show(path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('combobox', { name: '저장 버전' })).toBeVisible()
  await waitFor(() => expect(queryClient.getQueryState(listKey)?.status).toBe('success'))
  expect(screen.queryByRole('heading', { name: '저장 버전 비교' })).not.toBeInTheDocument()
  expect(screen.queryByRole('combobox', { name: '비교 기준 버전' })).not.toBeInTheDocument()
})

test.each([
  {
    label: 'TC',
    kind: 'tc' as const,
    itemId: caseId,
    path: `/tcs/${caseId}?project=${project.key}&rev=3`,
    detailPath: `/projects/${project.id}/test-cases/${caseId}`,
    detail: (rev: string | null) => (rev === '2' ? caseDetail({ revision: 2, name: '두 번째 버전' }) : caseDetail()),
    targetRevision: 2,
    targetName: '두 번째 버전',
  },
  {
    label: 'Tool',
    kind: 'tool' as const,
    itemId: toolId,
    path: `/tools/${toolId}?project=${project.key}&rev=2`,
    detailPath: `/projects/${project.id}/tools/${toolId}`,
    detail: (rev: string | null) => (rev === '1' ? toolDetail({ revision: 1, name: '이전 Tool 이름' }) : toolDetail()),
    targetRevision: 1,
    targetName: '이전 Tool 이름',
  },
])(
  '$label 상세에서 이미 읽은 버전을 키보드로 고르면 목록이 닫히고 초점이 저장 버전에 있다',
  async ({ kind, itemId, path, detailPath, detail, targetRevision, targetName }) => {
    server.use(
      http.get(endpoint(detailPath), ({ request }) => {
        const rev = new URL(request.url).searchParams.get('rev')
        return HttpResponse.json(detail(rev))
      }),
    )
    const { queryClient, input, router } = show(path)
    await waitForProjects(queryClient, user.id)
    expect(
      await screen.findByRole('heading', {
        name: targetName === '이전 Tool 이름' ? toolItem.name : caseItem.name,
        level: 1,
      }),
    ).toBeVisible()
    await waitFor(() =>
      expect(
        queryClient.getQueryState(['catalog-detail', user.id, project.id, kind, itemId, targetRevision])?.status,
      ).toBe('success'),
    )

    const select = screen.getByRole('combobox', { name: '저장 버전' })
    select.focus()
    await input.keyboard('{Enter}')
    expect(await screen.findByRole('listbox', { name: '저장 버전' })).toBeVisible()
    await input.keyboard('{ArrowDown}')
    await input.keyboard('{Enter}')

    expect(await screen.findByRole('heading', { name: targetName, level: 1 })).toBeVisible()
    await waitFor(() => expect(searchParams(router).get('rev')).toBe(String(targetRevision)))
    expect(screen.queryByRole('listbox', { name: '저장 버전' })).not.toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: '저장 버전' })).toHaveFocus()
  },
)

test('TC 상세에서 접근 거절 뒤 다른 화면에 갔다 돌아와 다시 읽기가 503이어도 옛 내용을 보이지 않는다', async () => {
  let phase: 'initial' | 'denied' | 'unavailable' | 'restored' = 'initial'
  let requests = 0
  const detailPath = `/projects/${project.id}/test-cases/${caseId}`
  server.use(
    http.get(endpoint(detailPath), () => {
      requests += 1
      if (phase === 'initial' || phase === 'restored') return HttpResponse.json(caseDetail())
      if (phase === 'denied')
        return HttpResponse.json({ code: 'FORBIDDEN', reason: 'Forbidden', retryable: false }, { status: 403 })
      return HttpResponse.json({ code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${caseId}?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  expect(screen.getByRole('heading', { name: /취소 전 재고 확인/ })).toBeVisible()

  phase = 'denied'
  refocus()
  expect(await screen.findByRole('alert')).toHaveTextContent('접근 권한이 없습니다.')
  expect(screen.queryByRole('heading', { name: caseItem.name, level: 1 })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: /취소 전 재고 확인/ })).not.toBeInTheDocument()
  phase = 'unavailable'
  refocus()
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('불러오지 못했습니다.'))
  expect(screen.queryByRole('heading', { name: caseItem.name, level: 1 })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: /취소 전 재고 확인/ })).not.toBeInTheDocument()

  act(() => {
    void router.navigate({ to: '/tcs', search: { project: project.key } })
  })
  const link = await screen.findByRole('link', { name: caseItem.name })
  await input.click(link)
  await waitFor(() => expect(requests).toBeGreaterThanOrEqual(4))
  await waitFor(() =>
    expect(queryClient.getQueryState(['catalog-detail', user.id, project.id, 'tc', caseId, null])?.fetchStatus).toBe(
      'idle',
    ),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent('불러오지 못했습니다.')
  expect(screen.queryByRole('heading', { name: caseItem.name, level: 1 })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: /취소 전 재고 확인/ })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()

  phase = 'restored'
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  expect(await screen.findByRole('heading', { name: /취소 전 재고 확인/ })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('처음 읽는 버전을 고르는 동안 스크롤이 맨 위로 가도 새 정의가 보이면 원래 위치로 돌아온다', async () => {
  const started = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), async ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '2') {
        started.release()
        await held.pending
        return HttpResponse.json(caseDetail({ revision: 2, name: '두 번째 버전' }))
      }
      return HttpResponse.json(caseDetail())
    }),
  )
  const { queryClient, input } = show(`/tcs/${caseId}?project=${project.key}&rev=3`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  await waitFor(() =>
    expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('success'),
  )
  const main = document.querySelector<HTMLElement>('main[data-scroll-restoration-id="main"]')
  expect(main).not.toBeNull()
  main!.scrollTop = 200

  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  await input.click(await screen.findByRole('option', { name: 'rev.2' }))
  await started.pending
  main!.scrollTop = 0
  held.release()
  expect(await screen.findByRole('heading', { name: '두 번째 버전', level: 1 })).toBeVisible()
  await waitFor(() => expect(main!.scrollTop).toBe(200))
})

test('새 정의를 기다리는 동안 본문에 휠이나 터치 이벤트가 나면 위치를 되돌리지 않는다', async () => {
  const started = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), async ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '2') {
        started.release()
        await held.pending
        return HttpResponse.json(caseDetail({ revision: 2, name: '두 번째 버전' }))
      }
      return HttpResponse.json(caseDetail())
    }),
  )
  const { queryClient, input } = show(`/tcs/${caseId}?project=${project.key}&rev=3`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  await waitFor(() =>
    expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('success'),
  )
  const main = document.querySelector<HTMLElement>('main[data-scroll-restoration-id="main"]')
  expect(main).not.toBeNull()
  main!.scrollTop = 200

  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  await input.click(await screen.findByRole('option', { name: 'rev.2' }))
  await started.pending
  main!.scrollTop = 0
  act(() => {
    main!.dispatchEvent(new Event('wheel', { bubbles: true }))
    main!.dispatchEvent(new Event('touchmove', { bubbles: true }))
  })
  held.release()
  expect(await screen.findByRole('heading', { name: '두 번째 버전', level: 1 })).toBeVisible()
  expect(main!.scrollTop).toBe(0)
})

test('새 정의를 기다리는 동안 사이드바에 휠이나 터치 이벤트가 나도 본문 위치를 되돌린다', async () => {
  const started = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${caseId}`), async ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '2') {
        started.release()
        await held.pending
        return HttpResponse.json(caseDetail({ revision: 2, name: '두 번째 버전' }))
      }
      return HttpResponse.json(caseDetail())
    }),
  )
  const { queryClient, input } = show(`/tcs/${caseId}?project=${project.key}&rev=3`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: caseItem.name, level: 1 })).toBeVisible()
  await waitFor(() =>
    expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('success'),
  )
  const main = document.querySelector<HTMLElement>('main[data-scroll-restoration-id="main"]')
  const sidebar = document.querySelector<HTMLElement>('[data-slot="sidebar-content"]')
  expect(main).not.toBeNull()
  expect(sidebar).not.toBeNull()
  main!.scrollTop = 200

  await input.click(screen.getByRole('combobox', { name: '저장 버전' }))
  await input.click(await screen.findByRole('option', { name: 'rev.2' }))
  await started.pending
  main!.scrollTop = 0
  act(() => {
    sidebar!.dispatchEvent(new Event('wheel', { bubbles: true }))
    sidebar!.dispatchEvent(new Event('touchmove', { bubbles: true }))
  })
  held.release()
  expect(await screen.findByRole('heading', { name: '두 번째 버전', level: 1 })).toBeVisible()
  await waitFor(() => expect(main!.scrollTop).toBe(200))
})

test.each([
  {
    label: 'TC',
    kind: 'tc',
    itemId: caseId,
    path: `/tcs/${caseId}?project=${project.key}&rev=1&from=1&to=3`,
    detailPath: `/projects/${project.id}/test-cases/${caseId}`,
    detail: (rev: string | null) => (rev === '1' ? caseDetail({ revision: 1, name: '첫 번째 버전' }) : caseDetail()),
    field: '이름',
  },
  {
    label: 'Tool',
    kind: 'tool',
    itemId: toolId,
    path: `/tools/${toolId}?project=${project.key}&rev=1&from=1&to=2`,
    detailPath: `/projects/${project.id}/tools/${toolId}`,
    detail: (rev: string | null) => (rev === '1' ? toolDetail({ revision: 1, purpose: '이전 용도' }) : toolDetail()),
    field: '용도',
  },
])(
  '$label 상세는 이미 읽은 버전을 비교 조회로 다시 요청하지 않는다',
  async ({ kind, itemId, path, detailPath, detail, field }) => {
    const requested: (string | null)[] = []
    server.use(
      http.get(endpoint(detailPath), ({ request }) => {
        const rev = new URL(request.url).searchParams.get('rev')
        requested.push(rev)
        return HttpResponse.json(detail(rev))
      }),
    )
    const { queryClient } = show(path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: field, level: 3 })).toBeVisible()
    const cached = queryClient.getQueryState(['catalog-detail', user.id, project.id, kind, itemId, 1])
    expect(cached?.status).toBe('success')
    expect(requested.filter((rev) => rev === '1')).toHaveLength(1)
  },
)

test.each([
  {
    label: 'TC',
    path: `/tcs/${caseId}?project=${project.key}&rev=2&from=2&to=3`,
    detailPath: `/projects/${project.id}/test-cases/${caseId}`,
    detail: (rev: string | null) => (rev === '2' ? caseDetail({ revision: 2, name: '두 번째 버전' }) : caseDetail()),
    heading: '두 번째 버전',
    field: '이름',
  },
  {
    label: 'Tool',
    path: `/tools/${toolId}?project=${project.key}&rev=1&from=1&to=2`,
    detailPath: `/projects/${project.id}/tools/${toolId}`,
    detail: (rev: string | null) =>
      rev === '1' ? toolDetail({ revision: 1, name: '이전 Tool 이름', purpose: '이전 용도' }) : toolDetail(),
    heading: '이전 Tool 이름',
    field: '용도',
  },
])(
  '$label 비교 영역 다시 시도가 403이고 창 초점 다시 읽기가 503이어도 상세를 숨긴다',
  async ({ path, detailPath, detail, heading, field }) => {
    let phase: 'initial' | 'unavailable' | 'denied' | 'laterUnavailable' = 'initial'
    server.use(
      http.get(endpoint(detailPath), ({ request }) => {
        const rev = new URL(request.url).searchParams.get('rev')
        if (phase === 'initial') return HttpResponse.json(detail(rev))
        if (phase === 'denied')
          return HttpResponse.json({ code: 'FORBIDDEN', reason: 'Forbidden', retryable: false }, { status: 403 })
        return HttpResponse.json({ code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true }, { status: 503 })
      }),
    )
    const { queryClient, input } = show(path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: heading, level: 1 })).toBeVisible()
    const compareHeading = await screen.findByRole('heading', { name: '저장 버전 비교' })
    const compareCard = compareHeading.closest('section')
    expect(compareCard).not.toBeNull()
    const compare = within(compareCard!)
    expect(await compare.findByRole('heading', { name: field, level: 3 })).toBeVisible()

    phase = 'unavailable'
    refocus()
    await waitFor(() => expect(compare.getByRole('button', { name: '다시 시도' })).toBeVisible())

    phase = 'denied'
    await input.click(compare.getByRole('button', { name: '다시 시도' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('접근 권한이 없습니다.')
    expect(screen.queryByRole('heading', { name: heading, level: 1 })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: '저장 버전 비교' })).not.toBeInTheDocument()

    phase = 'laterUnavailable'
    refocus()
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('불러오지 못했습니다.'))
    expect(screen.queryByRole('heading', { name: heading, level: 1 })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: '저장 버전 비교' })).not.toBeInTheDocument()
  },
)

test.each([
  {
    label: 'TC',
    path: `/tcs/${caseId}?project=${project.key}&rev=2&from=2&to=3`,
    detailPath: `/projects/${project.id}/test-cases/${caseId}`,
    detail: (rev: string | null) => (rev === '2' ? caseDetail({ revision: 2, name: '두 번째 버전' }) : caseDetail()),
    heading: '두 번째 버전',
    field: '이름',
  },
  {
    label: 'Tool',
    path: `/tools/${toolId}?project=${project.key}&rev=1&from=1&to=2`,
    detailPath: `/projects/${project.id}/tools/${toolId}`,
    detail: (rev: string | null) =>
      rev === '1' ? toolDetail({ revision: 1, name: '이전 Tool 이름', purpose: '이전 용도' }) : toolDetail(),
    heading: '이전 Tool 이름',
    field: '용도',
  },
])(
  '$label 비교 조회가 성공하면 비교 재시도 403 기록이 풀려 상세가 다시 보인다',
  async ({ path, detailPath, detail, heading, field }) => {
    let phase: 'initial' | 'unavailable' | 'denied' | 'restored' = 'initial'
    server.use(
      http.get(endpoint(detailPath), ({ request }) => {
        const rev = new URL(request.url).searchParams.get('rev')
        if (phase === 'initial' || phase === 'restored') return HttpResponse.json(detail(rev))
        if (phase === 'denied')
          return HttpResponse.json({ code: 'FORBIDDEN', reason: 'Forbidden', retryable: false }, { status: 403 })
        return HttpResponse.json({ code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true }, { status: 503 })
      }),
    )
    const { queryClient, input } = show(path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: heading, level: 1 })).toBeVisible()
    const compareHeading = await screen.findByRole('heading', { name: '저장 버전 비교' })
    const compareCard = compareHeading.closest('section')
    expect(compareCard).not.toBeNull()
    const compare = within(compareCard!)
    expect(await compare.findByRole('heading', { name: field, level: 3 })).toBeVisible()

    phase = 'unavailable'
    refocus()
    await waitFor(() => expect(compare.getByRole('button', { name: '다시 시도' })).toBeVisible())
    phase = 'denied'
    await input.click(compare.getByRole('button', { name: '다시 시도' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('접근 권한이 없습니다.')
    expect(screen.queryByRole('heading', { name: heading, level: 1 })).not.toBeInTheDocument()

    phase = 'restored'
    refocus()
    expect(await screen.findByRole('heading', { name: heading, level: 1 })).toBeVisible()
    expect(await screen.findByRole('heading', { name: field, level: 3 })).toBeVisible()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  },
)

test.each([
  { status: 404, code: 'NOT_FOUND', notice: 'TC를 찾을 수 없습니다' },
  { status: 403, code: 'FORBIDDEN', notice: '접근 권한이 없습니다.' },
] as const)(
  '딸린 조회의 $status가 먼저 와도 상세의 답이 오기 전에는 화면이 그대로다',
  async ({ status, code, notice }) => {
    const detail = holdRequest()
    const answered: string[] = []
    const refuse = () => HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status })
    const root = `/projects/${project.id}`
    server.use(
      ...['test-cases', 'tools', 'proposals', `test-cases/${caseId}/runs`].map((path) =>
        http.get(endpoint(`${root}/${path}`), () => {
          answered.push(path)
          return refuse()
        }),
      ),
      http.get(endpoint(`${root}/test-cases/${caseId}`), async () => {
        await detail.waitForRelease()
        return refuse()
      }),
    )
    show(`/tcs/${caseId}?project=${project.key}`)
    await detail.started
    await waitFor(() => expect(new Set(answered).size).toBe(4))
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
    expect(screen.getByText('불러오는 중')).toBeVisible()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText(notice)).not.toBeInTheDocument()

    detail.release()
    expect(await screen.findByText(notice)).toBeVisible()
  },
)

test('상세를 다시 시도하면 실패한 딸린 조회만 함께 다시 읽는다', async () => {
  let down = true
  const reads: string[] = []
  const root = `/projects/${project.id}`
  const answer =
    (name: string, body: () => object) =>
    ({ request }: { request: Request }) => {
      // `rev`가 붙은 읽기는 버전 비교 카드의 것이다.
      if (!new URL(request.url).searchParams.has('rev')) reads.push(name)
      // Tool 목록은 처음부터 성공해 다시 읽지 않아야 한다.
      if (down && name !== 'tools')
        return HttpResponse.json<ContractError>(
          { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
          { status: 503 },
        )
      return HttpResponse.json(body())
    }
  server.use(
    http.get(
      endpoint(`${root}/test-cases/${caseId}`),
      answer('detail', () => caseDetail()),
    ),
    http.get(
      endpoint(`${root}/test-cases`),
      answer('cases', () => [caseItem]),
    ),
    http.get(
      endpoint(`${root}/tools`),
      answer('tools', () => [toolItem]),
    ),
    http.get(
      endpoint(`${root}/proposals`),
      answer('proposals', () => ({ items: [{}] })),
    ),
    http.get(
      endpoint(`${root}/test-cases/${caseId}/runs`),
      answer('runs', () => runHistoryBody()),
    ),
  )
  const { input, queryClient } = show(`/tcs/${caseId}?project=${project.key}`)
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))

  down = false
  reads.length = 0
  await input.click(retry)

  expect(await screen.findByText('실행 이력이 없습니다.')).toBeVisible()
  expect(await screen.findByText('대기 제안 1')).toBeVisible()
  expect(reads.sort()).toEqual(['cases', 'detail', 'proposals', 'runs'])
})
