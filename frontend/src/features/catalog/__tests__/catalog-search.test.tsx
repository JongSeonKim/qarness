import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { testCases } from '@/api/catalog'
import type { CaseDetail, CatalogItem, CurrentUser, ProjectView, ToolDetail, ToolListItem } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { caseRunHandlers } from '@/test/case-runs'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { holdResponse } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'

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
const project: ProjectView = {
  id: 'ed2dedf8-825e-494c-a377-dbd662dd3739',
  key: 'QA',
  name: '프로젝트',
  tcCount: 4,
}
const projectB: ProjectView = {
  id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  key: 'QB',
  name: '프로젝트 B',
  tcCount: 1,
}
const toolOrderId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
const toolPayId = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
const sameToolAId = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc1'
const sameToolBId = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc2'
const sharedToolId = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd'

const caseItem = (overrides: Partial<CatalogItem> = {}): CatalogItem => ({
  categoryIds: [],
  categories: [],
  id: '11111111-1111-4111-8111-111111111111',
  key: 'QA-001',
  name: '로그인 검사',
  revision: 1,
  tools: [{ id: toolOrderId, name: '주문 API 응답 확인' }],
  updatedAt: '2026-12-16T04:00:00Z',
  ...overrides,
})
const loginCase = caseItem()
const logoutCase = caseItem({
  id: '11111111-1111-4111-8111-111111111112',
  key: 'QA-002',
  name: '로그아웃 검사',
  updatedAt: '2026-12-16T05:00:00Z',
})
const loginPayCase = caseItem({
  id: '11111111-1111-4111-8111-111111111113',
  key: 'QA-003',
  name: '로그인 결제',
  tools: [{ id: toolPayId, name: '결제 확인' }],
  updatedAt: '2026-12-16T06:00:00Z',
})
const detailCase = caseItem({
  id: '11111111-1111-4111-8111-111111111114',
  key: 'QA-004',
  name: '상세 조회',
  tools: [],
  updatedAt: '2026-12-16T07:00:00Z',
})
const mainCases = [loginCase, logoutCase, loginPayCase, detailCase]

const toolItem = (overrides: Partial<ToolListItem> = {}): ToolListItem => ({
  id: toolOrderId,
  key: 'QA-001',
  name: '주문 API 확인',
  revision: 1,
  purpose: '주문 흐름의 응답을 확인한다.',
  requiresBrowserSession: false,
  bodyMarkdown: '사용 방법',
  usedByTcCount: 2,
  ...overrides,
})
const toolCases = [
  toolItem(),
  toolItem({ id: toolPayId, key: 'QA-002', name: '결제 확인', purpose: '쿠폰 적용 금액을 확인한다.' }),
  toolItem({ id: sharedToolId, key: 'QA-003', name: '재고 동기화', purpose: '주문 API 재고를 맞춘다.' }),
]
const toolDetail = (entry: ToolListItem): ToolDetail => ({
  savedByEmail: user.email,
  savedAt: '2026-12-16T04:00:00Z',
  id: entry.id,
  key: entry.key,
  name: entry.name,
  revision: entry.revision,
  purpose: entry.purpose,
  requiresBrowserSession: entry.requiresBrowserSession,
  bodyMarkdown: entry.bodyMarkdown,
})

const caseOutput = (item: CatalogItem): CaseDetail => ({
  categoryIds: [],
  categories: [],
  savedByEmail: user.email,
  savedAt: '2026-12-16T04:00:00Z',
  id: item.id,
  key: item.key,
  name: item.name,
  revision: item.revision,
  outlineMarkdown: '개요',
  exclusiveRun: false,
  steps: [{ stepNo: 1, title: '단계', bodyMarkdown: '내용' }],
  toolIds: item.tools.map((tool) => tool.id),
})

const server = setupServer(
  inboxHandler,
  workloadHandler,
  ...caseRunHandlers,
  environmentHandler,
  http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),

  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/projects'), () => HttpResponse.json([project])),
  http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json(mainCases)),
  http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
  http.get(endpoint(`/projects/${project.id}/proposals`), () => HttpResponse.json({ items: [] })),
  http.get(endpoint(`/projects/${project.id}/test-cases/${loginCase.id}`), () =>
    HttpResponse.json(caseOutput(loginCase)),
  ),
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

function show(
  path: string,
  entries?: string[],
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  sessionStorage.setItem('qarness-web:tab-user', user.id)
  const history = entries
    ? createMemoryHistory({ initialEntries: entries, initialIndex: entries.length - 1 })
    : createMemoryHistory({ initialEntries: [path] })
  const router = makeRouter(history)
  render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { input: userEvent.setup(), router }
}

const searchParams = (router: ReturnType<typeof makeRouter>) => new URLSearchParams(router.state.location.searchStr)

function visibilityRefetch() {
  act(() => {
    window.dispatchEvent(new Event('visibilitychange'))
  })
}

test('TC 검색어와 참조 Tool을 함께 걸면 둘 다 맞는 TC만 남고 결과 수와 주소가 맞으며 하나를 풀면 남은 조건으로 거른다', async () => {
  const { input, router } = show(`/tcs?project=${project.key}`)
  expect(await screen.findByRole('link', { name: loginCase.name })).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개')

  const search = screen.getByLabelText('이름 · 키 검색')
  await input.type(search, '로그인')
  expect(await screen.findByText('TC 4개 중 2개')).toBeVisible()
  expect(screen.getByRole('link', { name: loginCase.name })).toBeVisible()
  expect(screen.getByRole('link', { name: loginPayCase.name })).toBeVisible()
  expect(screen.queryByRole('link', { name: logoutCase.name })).not.toBeInTheDocument()
  await waitFor(() => expect(searchParams(router).get('q')).toBe('로그인'))
  expect(searchParams(router).get('project')).toBe(project.key)
  expect(router.history.length).toBe(1)

  await input.click(screen.getByRole('combobox', { name: '참조 Tool' }))
  const listbox = await screen.findByRole('listbox', { name: '참조 Tool' })
  await input.click(within(listbox).getByRole('option', { name: '주문 API 응답 확인' }))
  expect(await screen.findByText('TC 4개 중 1개')).toBeVisible()
  expect(screen.getByRole('link', { name: loginCase.name })).toBeVisible()
  expect(screen.queryByRole('link', { name: loginPayCase.name })).not.toBeInTheDocument()
  await waitFor(() => expect(searchParams(router).get('tool')).toBe(toolOrderId))

  await input.clear(search)
  expect(await screen.findByText('TC 4개 중 2개')).toBeVisible()
  expect(screen.getByRole('link', { name: loginCase.name })).toBeVisible()
  expect(screen.getByRole('link', { name: logoutCase.name })).toBeVisible()
  await waitFor(() => expect(searchParams(router).get('q')).toBeNull())
  expect(searchParams(router).get('tool')).toBe(toolOrderId)
  expect(router.history.length).toBe(1)

  await input.click(screen.getByRole('combobox', { name: '참조 Tool' }))
  const allListbox = await screen.findByRole('listbox', { name: '참조 Tool' })
  await input.click(within(allListbox).getByRole('option', { name: '전체' }))
  expect(await screen.findByText('TC 4개')).toBeVisible()
  await waitFor(() => expect(searchParams(router).get('tool')).toBeNull())
  expect(searchParams(router).get('project')).toBe(project.key)

  await input.type(search, 'qa-003')
  expect(await screen.findByText('TC 4개 중 1개')).toBeVisible()
  expect(screen.getByRole('link', { name: loginPayCase.name })).toBeVisible()
})

test('참조 Tool 선택지는 TC가 참조하는 Tool만 이름순으로 보이고 가장 최근 TC의 이름으로 같은 이름도 ID별로 고른다', async () => {
  let toolRequests = 0
  const oldName = caseItem({
    id: '22222222-2222-4222-8222-222222222222',
    key: 'QA-101',
    name: '오래된 이름',
    tools: [{ id: sharedToolId, name: '예전 이름' }],
    updatedAt: '2026-12-15T00:00:00Z',
  })
  const latestName = caseItem({
    id: '22222222-2222-4222-8222-222222222223',
    key: 'QA-102',
    name: '최근 이름',
    tools: [{ id: sharedToolId, name: '최근 이름' }],
    updatedAt: '2026-12-17T00:00:00Z',
  })
  const sameA = caseItem({
    id: '22222222-2222-4222-8222-222222222224',
    key: 'QA-103',
    name: '같은 이름 A',
    tools: [{ id: sameToolAId, name: '같은 이름' }],
    updatedAt: '2026-12-16T00:00:00Z',
  })
  const sameB = caseItem({
    id: '22222222-2222-4222-8222-222222222225',
    key: 'QA-104',
    name: '같은 이름 B',
    tools: [{ id: sameToolBId, name: '같은 이름' }],
    updatedAt: '2026-12-16T00:00:00Z',
  })
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () =>
      HttpResponse.json([oldName, latestName, sameA, sameB]),
    ),
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      toolRequests += 1
      return HttpResponse.json([toolItem()])
    }),
  )
  const { input } = show(`/tcs?project=${project.key}`)
  expect(await screen.findByRole('link', { name: latestName.name })).toBeVisible()
  await input.click(screen.getByRole('combobox', { name: '참조 Tool' }))
  const listbox = await screen.findByRole('listbox', { name: '참조 Tool' })
  const options = within(listbox).getAllByRole('option')
  expect(options.map((option) => option.textContent)).toEqual(['전체', '같은 이름', '같은 이름', '최근 이름'])
  expect(within(listbox).queryByRole('option', { name: '예전 이름' })).not.toBeInTheDocument()
  expect(toolRequests).toBe(0)

  await input.click(within(listbox).getAllByRole('option', { name: '같은 이름' })[0]!)
  expect(await screen.findByText('TC 4개 중 1개')).toBeVisible()
  expect(screen.getByRole('link', { name: sameA.name })).toBeVisible()
  expect(screen.queryByRole('link', { name: sameB.name })).not.toBeInTheDocument()

  await input.click(screen.getByRole('combobox', { name: '참조 Tool' }))
  const nextListbox = await screen.findByRole('listbox', { name: '참조 Tool' })
  await input.click(within(nextListbox).getAllByRole('option', { name: '같은 이름' })[1]!)
  expect(await screen.findByText('TC 4개 중 1개')).toBeVisible()
  expect(screen.getByRole('link', { name: sameB.name })).toBeVisible()
  expect(screen.queryByRole('link', { name: sameA.name })).not.toBeInTheDocument()
})

test('Tool 목록을 이름과 용도로 찾고 결과 수와 주소를 맞춘다', async () => {
  server.use(http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json(toolCases)))
  const { input, router } = show(`/tools?project=${project.key}`)
  expect(await screen.findByRole('link', { name: toolCases[0]!.name })).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('Tool 3개')
  expect(screen.queryByRole('combobox', { name: '참조 Tool' })).not.toBeInTheDocument()

  const search = screen.getByLabelText('이름 또는 용도 검색')
  await input.type(search, '주문')
  expect(await screen.findByText('Tool 3개 중 2개')).toBeVisible()
  expect(screen.getByRole('link', { name: toolCases[0]!.name })).toBeVisible()
  expect(screen.getByRole('link', { name: toolCases[2]!.name })).toBeVisible()
  expect(screen.queryByRole('link', { name: toolCases[1]!.name })).not.toBeInTheDocument()
  await waitFor(() => expect(searchParams(router).get('q')).toBe('주문'))
  expect(searchParams(router).get('project')).toBe(project.key)

  await input.clear(search)
  await input.type(search, '쿠폰')
  expect(await screen.findByText('Tool 3개 중 1개')).toBeVisible()
  expect(screen.getByRole('link', { name: toolCases[1]!.name })).toBeVisible()
})

test('TC 결과가 없을 때 조건 버튼을 풀면 남은 조건으로 거르고 푼 조건의 칸에 초점을 둔다', async () => {
  const { input, router } = show(`/tcs?project=${project.key}&q=로그아웃&tool=${toolPayId}`)
  expect(await screen.findByRole('heading', { name: '조건에 맞는 TC가 없습니다' })).toBeVisible()
  expect(screen.getByText('아래 조건을 해제하면 다시 찾아볼 수 있습니다.')).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개 중 0개')

  await input.click(screen.getByRole('button', { name: '검색: 로그아웃 조건 해제' }))
  expect(await screen.findByRole('link', { name: loginPayCase.name })).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개 중 1개')
  expect(screen.getByLabelText('이름 · 키 검색')).toHaveValue('')
  expect(screen.getByLabelText('이름 · 키 검색')).toHaveFocus()
  await waitFor(() => expect(searchParams(router).get('q')).toBeNull())
  expect(searchParams(router).get('tool')).toBe(toolPayId)
})

test('TC 결과가 없을 때 참조 Tool 조건을 풀면 결과가 돌아오고 참조 Tool 선택에 초점을 둔다', async () => {
  const { input, router } = show(`/tcs?project=${project.key}&q=결제&tool=${toolOrderId}`)
  expect(await screen.findByRole('heading', { name: '조건에 맞는 TC가 없습니다' })).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개 중 0개')

  await input.click(screen.getByRole('button', { name: '참조 Tool: 주문 API 응답 확인 조건 해제' }))
  expect(await screen.findByRole('link', { name: loginPayCase.name })).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개 중 1개')
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('전체')
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveFocus()
  await waitFor(() => expect(searchParams(router).get('tool')).toBeNull())
  expect(searchParams(router).get('q')).toBe('결제')
})

test('조건을 풀고도 결과가 없으면 남은 조건 버튼으로 초점을 옮긴다', async () => {
  const { input, router } = show(`/tcs?project=${project.key}&q=없는말&tool=${toolPayId}`)
  expect(await screen.findByRole('heading', { name: '조건에 맞는 TC가 없습니다' })).toBeVisible()

  await input.click(screen.getByRole('button', { name: '참조 Tool: 결제 확인 조건 해제' }))
  expect(await screen.findByRole('button', { name: '검색: 없는말 조건 해제' })).toHaveFocus()
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개 중 0개')
  await waitFor(() => expect(searchParams(router).get('tool')).toBeNull())

  await input.click(screen.getByRole('button', { name: '검색: 없는말 조건 해제' }))
  expect(await screen.findByRole('link', { name: loginCase.name })).toBeVisible()
  expect(screen.getByLabelText('이름 · 키 검색')).toHaveFocus()
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개')
})

test('모든 조건 해제와 Tool 검색어 지우기는 조건을 모두 푼 뒤 검색 칸으로 초점을 돌린다', async () => {
  const first = show(`/tcs?project=${project.key}&q=없는말&tool=${toolPayId}`)
  expect(await screen.findByRole('button', { name: '모든 조건 해제' })).toBeVisible()
  await first.input.click(screen.getByRole('button', { name: '모든 조건 해제' }))
  expect(await screen.findByRole('link', { name: loginCase.name })).toBeVisible()
  expect(screen.getByLabelText('이름 · 키 검색')).toHaveFocus()
  expect(screen.getByLabelText('이름 · 키 검색')).toHaveValue('')
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('전체')
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개')
  await waitFor(() => expect(searchParams(first.router).get('q')).toBeNull())
  expect(searchParams(first.router).get('tool')).toBeNull()
  first.router.history.destroy()
  cleanup()

  server.use(http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json(toolCases)))
  const second = show(`/tools?project=${project.key}&q=없는말`)
  expect(await screen.findByRole('heading', { name: '검색 결과가 없습니다' })).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('Tool 3개 중 0개')
  await second.input.click(screen.getByRole('button', { name: '검색어 지우기' }))
  expect(await screen.findByRole('link', { name: toolCases[0]!.name })).toBeVisible()
  expect(screen.getByLabelText('이름 또는 용도 검색')).toHaveFocus()
  expect(screen.getByLabelText('이름 또는 용도 검색')).toHaveValue('')
  expect(screen.getByRole('status')).toHaveTextContent('Tool 3개')
  await waitFor(() => expect(searchParams(second.router).get('q')).toBeNull())
})

test('조건을 건 TC 목록에서 상세 화면에 갔다가 뒤로 가면 조건과 누른 링크의 초점이 돌아온다', async () => {
  let cases = mainCases
  server.use(http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json(cases)))
  const { input, router } = show(`/tcs?project=${project.key}&q=로그인&tool=${toolOrderId}`)
  const link = await screen.findByRole('link', { name: loginCase.name })
  expect(link).not.toHaveFocus()
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개 중 1개')

  await input.click(link)
  expect(await screen.findByRole('heading', { name: loginCase.name, level: 1 })).toBeVisible()
  act(() => router.history.back())

  const restored = await screen.findByRole('link', { name: loginCase.name })
  expect(screen.getByLabelText('이름 · 키 검색')).toHaveValue('로그인')
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('주문 API 응답 확인')
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개 중 1개')
  await waitFor(() => expect(restored).toHaveFocus())
  expect(searchParams(router).get('q')).toBe('로그인')
  expect(searchParams(router).get('tool')).toBe(toolOrderId)

  cases = [{ ...loginCase, tools: [] }]
  visibilityRefetch()
  await waitFor(() => expect(searchParams(router).get('tool')).toBeNull())
  expect(await screen.findByRole('link', { name: loginCase.name })).toBeVisible()

  act(() => router.history.forward())
  expect(await screen.findByRole('heading', { name: loginCase.name, level: 1 })).toBeVisible()
  act(() => router.history.back())
  const restoredAfterReplace = await screen.findByRole('link', { name: loginCase.name })
  expect(screen.getByRole('status')).toHaveTextContent('TC 1개 중 1개')
  await waitFor(() => expect(restoredAfterReplace).toHaveFocus())
  expect(searchParams(router).get('q')).toBe('로그인')
  expect(searchParams(router).get('tool')).toBeNull()
})

test('앞으로 가기로 다시 연 목록에서는 누른 링크로 초점을 옮기지 않는다', async () => {
  const path = `/tcs?project=${project.key}&q=로그인&tool=${toolOrderId}`
  const { input, router } = show(path, [`/tools?project=${project.key}`, path])
  const link = await screen.findByRole('link', { name: loginCase.name })
  await input.click(link)
  expect(await screen.findByRole('heading', { name: loginCase.name, level: 1 })).toBeVisible()
  act(() => router.history.back())
  await waitFor(() => expect(screen.getByRole('link', { name: loginCase.name })).toHaveFocus())

  act(() => router.history.back())
  expect(await screen.findByRole('heading', { name: '등록된 Tool이 없습니다', level: 2 })).toBeVisible()
  act(() => router.history.forward())
  const forwardLink = await screen.findByRole('link', { name: loginCase.name })
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('TC 4개 중 1개'))
  expect(forwardLink).not.toHaveFocus()
})

test('프로젝트를 바꾸면 검색어와 참조 Tool 조건이 모두 사라진다', async () => {
  const projectBCase = caseItem({
    id: '33333333-3333-4333-8333-333333333333',
    key: 'QB-001',
    name: '프로젝트 B 검사',
    tools: [],
  })
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])),
    http.get(endpoint(`/projects/${projectB.id}/test-cases`), () => HttpResponse.json([projectBCase])),
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json(mainCases)),
  )
  const { input, router } = show(`/tcs?project=${project.key}&q=로그인&tool=${toolOrderId}`)
  expect(await screen.findByRole('link', { name: loginCase.name })).toBeVisible()
  expect(screen.getByLabelText('이름 · 키 검색')).toHaveValue('로그인')
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('주문 API 응답 확인')

  await input.click(screen.getByRole('button', { name: `${project.name} · 프로젝트 선택` }))
  const menu = await screen.findByRole('menu')
  await input.click(within(menu).getByRole('menuitemradio', { name: projectB.name }))

  expect(await screen.findByRole('link', { name: projectBCase.name })).toBeVisible()
  expect(screen.getByLabelText('이름 · 키 검색')).toHaveValue('')
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('전체')
  expect(screen.getByRole('status')).toHaveTextContent('TC 1개')
  await waitFor(() => expect(searchParams(router).get('project')).toBe(projectB.key))
  expect(searchParams(router).get('q')).toBeNull()
  expect(searchParams(router).get('tool')).toBeNull()
})

test('주소의 참조 Tool이 지금 목록이 참조하는 Tool이 아니면 전체로 보고 거르지 않는다', async () => {
  const { router } = show(`/tcs?project=${project.key}&tool=missing-tool`)
  expect(await screen.findByRole('link', { name: loginCase.name })).toBeVisible()
  expect(screen.getByRole('link', { name: logoutCase.name })).toBeVisible()
  expect(screen.getByRole('link', { name: loginPayCase.name })).toBeVisible()
  expect(screen.getByRole('link', { name: detailCase.name })).toBeVisible()
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('전체')
  expect(screen.getByRole('status')).toHaveTextContent('TC 4개')
  await waitFor(() => expect(searchParams(router).get('tool')).toBeNull())
})

test.each([
  { kind: 'tc', path: '/tcs' },
  { kind: 'tool', path: '/tools' },
] as const)(
  '$path project가 없는 주소에서 검색하고 프로젝트를 바꾼 뒤 뒤로 가면 처음 프로젝트와 조건이 함께 돌아온다',
  async ({ kind, path }) => {
    const projectBCase = caseItem({
      id: '55555555-5555-4555-8555-555555555555',
      key: 'QB-001',
      name: '프로젝트 B 검사',
      tools: [],
    })
    const projectBTool = toolItem({ id: '66666666-6666-4666-8666-666666666666', key: 'QB-001', name: 'B 도구' })
    server.use(
      http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])),
      http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json(mainCases)),
      http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json(toolCases)),
      http.get(endpoint(`/projects/${projectB.id}/test-cases`), () => HttpResponse.json([projectBCase])),
      http.get(endpoint(`/projects/${projectB.id}/tools`), () => HttpResponse.json([projectBTool])),
    )
    const { input, router } = show(path)
    expect(await screen.findByRole('link', { name: kind === 'tc' ? loginCase.name : toolCases[0]!.name })).toBeVisible()
    expect(screen.getByRole('button', { name: `${project.name} · 프로젝트 선택` })).toBeVisible()

    const query = kind === 'tc' ? '로그인' : '쿠폰'
    await input.type(screen.getByLabelText(kind === 'tc' ? '이름 · 키 검색' : '이름 또는 용도 검색'), query)
    await waitFor(() => expect(searchParams(router).get('q')).toBe(query))
    expect(searchParams(router).get('project')).toBe(project.key)
    if (kind === 'tc') {
      await input.click(screen.getByRole('combobox', { name: '참조 Tool' }))
      const listbox = await screen.findByRole('listbox', { name: '참조 Tool' })
      await input.click(within(listbox).getByRole('option', { name: '주문 API 응답 확인' }))
      await waitFor(() => expect(searchParams(router).get('tool')).toBe(toolOrderId))
      expect(searchParams(router).get('project')).toBe(project.key)
    }

    await input.click(screen.getByRole('button', { name: `${project.name} · 프로젝트 선택` }))
    const menu = await screen.findByRole('menu')
    await input.click(within(menu).getByRole('menuitemradio', { name: projectB.name }))
    expect(
      await screen.findByRole('link', { name: kind === 'tc' ? projectBCase.name : projectBTool.name }),
    ).toBeVisible()
    expect(searchParams(router).get('project')).toBe(projectB.key)
    expect(searchParams(router).get('q')).toBeNull()
    expect(searchParams(router).get('tool')).toBeNull()

    act(() => router.history.back())
    expect(await screen.findByRole('link', { name: kind === 'tc' ? loginCase.name : toolCases[1]!.name })).toBeVisible()
    await waitFor(() => expect(searchParams(router).get('project')).toBe(project.key))
    expect(searchParams(router).get('q')).toBe(query)
    expect(searchParams(router).get('tool')).toBe(kind === 'tc' ? toolOrderId : null)
    expect(screen.getByLabelText(kind === 'tc' ? '이름 · 키 검색' : '이름 또는 용도 검색')).toHaveValue(query)
    if (kind === 'tc') {
      expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('주문 API 응답 확인')
    }
    expect(screen.getByRole('button', { name: `${project.name} · 프로젝트 선택` })).toBeVisible()
  },
)

test('재조회에서 참조가 사라지면 주소에서 tool을 빼고 다음 재조회에서 참조가 돌아와도 전체다', async () => {
  let responseItems = mainCases
  let listRequests = 0
  let hold: ReturnType<typeof holdResponse> | null = null
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), async () => {
      listRequests += 1
      if (hold) await hold.pending
      return HttpResponse.json(responseItems)
    }),
  )
  const { router } = show(`/tcs?project=${project.key}&tool=${toolOrderId}`)
  expect(await screen.findByRole('link', { name: loginCase.name })).toBeVisible()
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('주문 API 응답 확인')
  expect(searchParams(router).get('tool')).toBe(toolOrderId)

  responseItems = [loginPayCase]
  hold = holdResponse()
  visibilityRefetch()
  await waitFor(() => expect(listRequests).toBe(2))
  expect(searchParams(router).get('tool')).toBe(toolOrderId)
  hold.release()
  await waitFor(() => expect(searchParams(router).get('tool')).toBeNull())
  expect(await screen.findByRole('link', { name: loginPayCase.name })).toBeVisible()
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('전체')
  expect(screen.getByRole('status')).toHaveTextContent('TC 1개')

  hold = null
  responseItems = mainCases
  visibilityRefetch()
  await waitFor(() => expect(listRequests).toBe(3))
  expect(await screen.findByText('TC 4개')).toBeVisible()
  expect(screen.getByRole('link', { name: detailCase.name })).toBeVisible()
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('전체')
  expect(searchParams(router).get('tool')).toBeNull()
})

test('캐시 목록에 참조가 없어도 재조회가 끝나기 전에는 주소의 tool을 빼지 않는다', async () => {
  const hold = holdResponse()
  let started = false
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), async () => {
      started = true
      await hold.pending
      return HttpResponse.json([loginPayCase])
    }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  queryClient.setQueryData(testCases(user.id, project.id).queryKey, [loginPayCase])
  const { router } = show(`/tcs?project=${project.key}&tool=${toolOrderId}`, undefined, queryClient)
  await waitFor(() => expect(started).toBe(true))
  expect(screen.getByRole('link', { name: loginPayCase.name })).toBeVisible()
  expect(searchParams(router).get('tool')).toBe(toolOrderId)
  hold.release()
  await waitFor(() => expect(searchParams(router).get('tool')).toBeNull())
  expect(screen.getByRole('combobox', { name: '참조 Tool' })).toHaveTextContent('전체')
})

test.each(['뒤로 가기', '목록 버튼', '편집 취소'])(
  '조건을 건 Tool 목록에서 상세를 연 뒤 %s로 돌아오면 조건과 행 초점을 복원한다',
  async (returnVia) => {
    const selected = toolCases[1]!
    server.use(
      http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json(toolCases)),
      http.get(endpoint(`/projects/${project.id}/tools/${selected.id}`), () => HttpResponse.json(toolDetail(selected))),
    )
    const { input, router } = show(`/tools?project=${project.key}&q=쿠폰`)
    const link = await screen.findByRole('link', { name: selected.name })
    expect(screen.getByRole('status')).toHaveTextContent('Tool 3개 중 1개')

    await input.click(link)
    expect(await screen.findByRole('heading', { name: selected.name, level: 1 })).toBeVisible()
    if (returnVia === '뒤로 가기') {
      act(() => router.history.back())
    } else if (returnVia === '편집 취소') {
      await input.click(screen.getByRole('link', { name: '편집' }))
      await input.click(await screen.findByRole('button', { name: '취소' }))
    } else {
      await input.click(screen.getByRole('link', { name: 'Tool 목록' }))
    }

    const restored = await screen.findByRole('link', { name: selected.name })
    expect(screen.getByLabelText('이름 또는 용도 검색')).toHaveValue('쿠폰')
    expect(screen.getByRole('status')).toHaveTextContent('Tool 3개 중 1개')
    await waitFor(() => expect(restored).toHaveFocus())
    expect(searchParams(router).get('q')).toBe('쿠폰')
  },
)

test('NFD 한글과 대소문자를 가리지 않고 특수 문자는 글자 그대로 찾는다', async () => {
  const specialCase = caseItem({
    id: '44444444-4444-4444-8444-444444444444',
    key: 'QA-500',
    name: '오류 (500) 발생',
    tools: [],
  })
  const cases = [
    {
      label: 'NFD 한글',
      query: '로그인'.normalize('NFD'),
      items: mainCases,
      expected: [loginCase, loginPayCase],
      total: mainCases.length,
    },
    {
      label: '대소문자',
      query: 'qa-001',
      items: mainCases,
      expected: [loginCase],
      total: mainCases.length,
    },
    {
      label: '특수 문자',
      query: '(500)',
      items: [specialCase, loginCase],
      expected: [specialCase],
      total: 2,
    },
  ]
  for (const entry of cases) {
    server.use(http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json(entry.items)))
    const { input } = show(`/tcs?project=${project.key}`)
    await screen.findByRole('link', { name: loginCase.name })
    await input.type(screen.getByLabelText('이름 · 키 검색'), entry.query)
    expect(await screen.findByText(`TC ${entry.total}개 중 ${entry.expected.length}개`), entry.label).toBeVisible()
    for (const item of entry.expected) {
      expect(screen.getByRole('link', { name: item.name }), entry.label).toBeVisible()
    }
    for (const item of entry.items.filter((item) => !entry.expected.some((found) => found.id === item.id))) {
      expect(screen.queryByRole('link', { name: item.name }), entry.label).not.toBeInTheDocument()
    }
    cleanup()
  }
})

const named = { id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1', name: '분류 없음' }
const payment = { id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee2', name: '결제' }
const unused = { id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee3', name: '환불' }
const categorized = (item: CatalogItem, ...categories: CatalogItem['categories']): CatalogItem => ({
  ...item,
  categories,
  categoryIds: categories.map((category) => category.id),
})
const categoryOptions = (rows: CatalogItem[], ...categories: CatalogItem['categories']) => [
  http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json(rows)),
  http.get(endpoint(`/projects/${project.id}/tc-categories`), () =>
    HttpResponse.json(
      categories.map((category) => ({
        ...category,
        tcCount: rows.filter((row) => row.categoryIds.includes(category.id)).length,
      })),
    ),
  ),
]

test('새 탭의 TC 상세에서 목록 주소의 검색과 분류, Tool ID를 복원하고 행에 초점을 둔다', async () => {
  const row = categorized(loginCase, named)
  server.use(...categoryOptions([row, logoutCase], named))
  show(`/tcs?project=QA&q=로그인&category=${named.id}&tool=${toolOrderId}`)
  const link = await screen.findByRole('link', { name: row.name })
  expect(screen.getByRole('cell', { name: '분류 없음 (이름)' })).toBeVisible()
  const href = link.getAttribute('href')!
  cleanup()
  const { input, router } = show(href)
  await input.click(await screen.findByRole('link', { name: 'TC 목록' }))
  await waitFor(() => expect(screen.getByRole('link', { name: row.name })).toHaveFocus())
  expect(router.history.location.state.catalogFocus).toBeUndefined()
  expect(Object.fromEntries(searchParams(router))).toMatchObject({
    q: '로그인',
    category: named.id,
    tool: toolOrderId,
  })
})

test('분류 없음 조건은 같은 이름의 분류와 구별하고 다른 분류와 함께 고르지 않는다', async () => {
  server.use(...categoryOptions([categorized(loginCase, named), logoutCase], named))
  const { input, router } = show('/tcs?project=QA&category=none')
  expect(await screen.findByRole('link', { name: logoutCase.name })).toBeVisible()
  expect(screen.queryByRole('link', { name: loginCase.name })).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '분류 · 분류 없음' }))
  await input.click(await screen.findByRole('checkbox', { name: '분류 없음 (이름)' }))
  expect(await screen.findByRole('link', { name: loginCase.name })).toBeVisible()
  expect(screen.queryByRole('link', { name: logoutCase.name })).not.toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: '분류 없음' })).not.toBeChecked()
  expect(searchParams(router).get('category')).toBe(named.id)
})

test('고른 분류를 모두 가진 TC만 보이고 삭제된 분류는 조건에서 뺀 뒤 알린다', async () => {
  const both = categorized(loginCase, named, payment)
  const one = categorized(logoutCase, payment)
  server.use(...categoryOptions([both, one], named, payment))
  const { input, router } = show('/tcs')
  await input.click(await screen.findByRole('button', { name: '분류 · 모든 분류' }))
  await input.click(await screen.findByRole('checkbox', { name: '결제' }))
  await waitFor(() => expect(searchParams(router).get('category')).toBe(payment.id))
  expect.soft(searchParams(router).get('project')).toBe(project.key)
  expect(screen.getByRole('link', { name: one.name })).toBeVisible()
  await input.click(screen.getByRole('checkbox', { name: '분류 없음 (이름)' }))
  await waitFor(() => expect(screen.queryByRole('link', { name: one.name })).not.toBeInTheDocument())
  expect(screen.getByRole('link', { name: both.name })).toBeVisible()
  await input.keyboard('{Escape}')

  server.use(...categoryOptions([categorized(loginCase, payment), one], payment))
  visibilityRefetch()
  expect(await screen.findByText('삭제된 분류의 필터를 해제했습니다.')).toBeVisible()
  await waitFor(() => expect(searchParams(router).get('category')).toBe(payment.id))

  server.use(...categoryOptions([loginCase, logoutCase]))
  visibilityRefetch()
  expect(await screen.findByText('선택한 분류가 삭제되어 모든 분류로 돌아갔습니다.')).toBeVisible()
  await waitFor(() => expect(searchParams(router).has('category')).toBe(false))
  expect(screen.getByRole('button', { name: '분류 · 모든 분류' })).toBeVisible()
})

test('쓰는 TC가 없는 분류를 고른 빈 결과에서 조건을 풀면 분류 필터에 초점을 둔다', async () => {
  server.use(...categoryOptions([categorized(loginCase, payment), logoutCase], payment, unused))
  const { input } = show(`/tcs?project=QA&category=${unused.id}`)
  expect(await screen.findByText('이 분류를 쓰는 TC가 없습니다.')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '분류: 환불 조건 해제' }))
  expect(await screen.findByRole('link', { name: logoutCase.name })).toBeVisible()
  expect(screen.getByRole('button', { name: '분류 · 모든 분류' })).toHaveFocus()
})

test.each([true, false])('뒤로 간 뒤 재조회로 행이 사라지면 사용자가 옮긴 초점을 보존한다 (이동 %s)', async (moved) => {
  const { input, router } = show('/tcs?project=QA')
  await input.click(await screen.findByRole('link', { name: loginCase.name }))
  await screen.findByRole('heading', { name: loginCase.name, level: 1 })
  const hold = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), async () => {
      await hold.pending
      return HttpResponse.json([logoutCase])
    }),
  )
  act(() => router.history.back())
  const restored = await screen.findByRole('link', { name: loginCase.name })
  await waitFor(() => expect(restored).toHaveFocus())
  const other = screen.getByRole('link', { name: logoutCase.name })
  if (moved) other.focus()
  hold.release()
  await waitFor(() => expect(restored).not.toBeInTheDocument())
  expect(moved ? other : screen.getByLabelText('이름 · 키 검색')).toHaveFocus()
})

test('분류 조회가 거절되면 뒤이은 일시 오류에도 다시 확인할 때까지 이전 후보를 보이지 않는다', async () => {
  server.use(...categoryOptions([categorized(loginCase, payment), logoutCase], payment))
  const { input } = show(`/tcs?project=QA&category=${payment.id}`)
  await input.click(await screen.findByRole('button', { name: '분류 · 결제' }))
  expect(await screen.findByRole('checkbox', { name: '결제' })).toBeVisible()
  expect(screen.getByRole('button', { name: '결제 조건 해제' })).toBeVisible()

  let status = 403
  server.use(
    http.get(endpoint(`/projects/${project.id}/tc-categories`), () =>
      HttpResponse.json({ code: status === 403 ? 'FORBIDDEN' : 'UNAVAILABLE', retryable: false }, { status }),
    ),
  )
  visibilityRefetch()
  expect(await screen.findByText('분류를 불러오지 못했습니다.')).toBeVisible()
  expect(screen.queryByRole('checkbox', { name: '결제' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '결제 조건 해제' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '분류 · 결제' })).not.toBeInTheDocument()

  status = 503
  let requests = 0
  server.events.on('request:start', () => (requests += 1))
  visibilityRefetch()
  await waitFor(() => expect(requests).toBeGreaterThan(0))
  await screen.findByText('분류를 불러오지 못했습니다.')
  expect(screen.queryByRole('checkbox', { name: '결제' })).not.toBeInTheDocument()

  server.use(...categoryOptions([categorized(loginCase, payment), logoutCase], payment))
  visibilityRefetch()
  await waitFor(() => expect(screen.queryByText('분류를 불러오지 못했습니다.')).not.toBeInTheDocument())
  if (!screen.queryByRole('checkbox', { name: '결제' }))
    await input.click(screen.getByRole('button', { name: '분류 · 결제' }))
  expect(await screen.findByRole('checkbox', { name: '결제' })).toBeVisible()
})
