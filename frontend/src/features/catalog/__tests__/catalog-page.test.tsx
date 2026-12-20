import '@testing-library/jest-dom/vitest'

import { focusManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { catalogDetailQueryKey, testCases, tools } from '@/api/catalog'
import type {
  CaseDetail,
  CatalogItem,
  ContractError,
  CurrentUser,
  ProjectView,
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
const project: ProjectView = { id: 'ed2dedf8-825e-494c-a377-dbd662dd3739', key: 'QA', name: '프로젝트', tcCount: 0 }
const projectB: ProjectView = {
  id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  key: 'QB',
  name: '프로젝트 B',
  tcCount: 0,
}
const item: CatalogItem = {
  id: '11111111-1111-4111-8111-111111111111',
  key: 'QA-001',
  name: '로그인 검사',
  revision: 1,
  tools: [],
  updatedAt: '2026-12-16T04:00:00Z',
}
const tool: ToolListItem = {
  id: item.id,
  key: item.key,
  name: item.name,
  revision: item.revision,
  purpose: '화면 확인',
  requiresBrowserSession: false,
  bodyMarkdown: '사용 방법',
  usedByTcCount: 0,
}
const caseOutput: CaseDetail = {
  savedByEmail: user.email,
  savedAt: '2026-12-16T04:00:00Z',
  id: item.id,
  key: item.key,
  name: item.name,
  revision: item.revision,
  outlineMarkdown: '개요 내용',
  exclusiveRun: false,
  steps: [{ stepNo: 1, title: '첫 단계', bodyMarkdown: '단계 내용' }],
  toolIds: [],
}
function asToolDetail(entry: ToolListItem): ToolDetail {
  return {
    savedByEmail: user.email,
    savedAt: '2026-12-16T04:00:00Z',
    id: entry.id,
    key: entry.key,
    name: entry.name,
    revision: entry.revision,
    purpose: entry.purpose,
    requiresBrowserSession: entry.requiresBrowserSession,
    bodyMarkdown: entry.bodyMarkdown,
  }
}
const toolDetailOutput = asToolDetail(tool)
const server = setupServer(
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/projects'), () => HttpResponse.json([project])),
  http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([])),
  http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
  http.get(endpoint(`/projects/${project.id}/proposals`), () => HttpResponse.json({ items: [] })),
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

function refocus() {
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
}

function visibilityRefetch() {
  act(() => {
    window.dispatchEvent(new Event('visibilitychange'))
  })
}

function captureFocusoutOnRemoval() {
  const dispatch = (node: Node) => {
    const active = document.activeElement
    if (active instanceof HTMLElement && node.contains(active)) {
      active.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: null }))
    }
  }
  const removeChild = Object.getOwnPropertyDescriptor(Node.prototype, 'removeChild')?.value as
    ((this: Node, child: Node) => Node) | undefined
  const remove = Object.getOwnPropertyDescriptor(Element.prototype, 'remove')?.value as
    ((this: Element) => void) | undefined
  if (!removeChild || !remove) throw new Error('DOM 제거 메서드를 찾지 못했습니다.')
  const removeChildSpy = vi.spyOn(Node.prototype, 'removeChild').mockImplementation(function (this: Node, child: Node) {
    dispatch(child)
    return removeChild.call(this, child)
  })
  const removeSpy = vi.spyOn(Element.prototype, 'remove').mockImplementation(function (this: Element) {
    dispatch(this)
    return remove.call(this)
  })
  return () => {
    removeChildSpy.mockRestore()
    removeSpy.mockRestore()
  }
}

function show(path: string, queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  sessionStorage.setItem('qarness-web:tab-user', user.id)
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

const lists = [
  {
    kind: 'tc',
    path: '/tcs',
    newPath: '/tcs/new',
    listPath: `/projects/${project.id}/test-cases`,
    create: 'TC 만들기',
    newTitle: '새 TC',
    emptyTitle: '이 프로젝트에 TC가 없습니다.',
    emptyDescription: '계정 설정에서 작성 키를 발급하면 작성 Agent의 제안을 받을 수 있습니다.',
    failureDescription: '연결 상태를 확인한 뒤 TC 목록을 다시 불러오세요.',
    rows: [item],
    row: item,
  },
  {
    kind: 'tool',
    path: '/tools',
    newPath: '/tools/new',
    listPath: `/projects/${project.id}/tools`,
    create: 'Tool 만들기',
    newTitle: '새 Tool',
    emptyTitle: '등록된 Tool이 없습니다',
    emptyDescription: 'TC에서 참조할 Tool을 등록하세요.',
    failureDescription: '연결 상태를 확인한 뒤 목록을 다시 불러오세요.',
    rows: [tool],
    row: tool,
  },
] as const

test.each(lists)('$path 목록을 읽는 동안 로딩 안내만 보이고 만들기 링크는 없다', async (list) => {
  const requested = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(list.listPath), async () => {
      requested.release()
      await held.pending
      return HttpResponse.json([])
    }),
  )
  show(list.path)
  try {
    await requested.pending
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('불러오는 중')
    expect(status).toHaveTextContent('목록이 표시될 때까지 잠시 기다려 주세요.')
    expect(screen.getByRole('heading', { name: '불러오는 중', level: 2 })).toBeVisible()
    const main = within(screen.getByRole('main'))
    expect(main.queryByRole('link', { name: list.create })).not.toBeInTheDocument()
    expect(main.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
    expect(main.queryByRole('table')).not.toBeInTheDocument()
  } finally {
    held.release()
  }
  await screen.findByRole('heading', { name: list.emptyTitle, level: 2 })
})

test.each(lists)('$path 빈 목록은 만들기 링크가 하나뿐이고 결과 수가 없으며 새 화면과 취소를 오간다', async (list) => {
  const { input, router } = show(list.path)
  expect(await screen.findByRole('heading', { name: list.emptyTitle, level: 2 })).toBeVisible()
  expect(screen.getByText(list.emptyDescription)).toBeVisible()
  const main = within(screen.getByRole('main'))
  expect(main.getAllByRole('link', { name: list.create })).toHaveLength(1)
  expect(main.queryByText(/^\d+개$/)).not.toBeInTheDocument()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  await input.click(main.getByRole('link', { name: list.create }))
  expect(await screen.findByRole('heading', { name: list.newTitle, level: 1 })).toBeVisible()
  expect(router.state.location.pathname).toBe(list.newPath)
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '취소' }))
  expect(await screen.findByRole('heading', { name: list.emptyTitle, level: 2 })).toBeVisible()
  expect(router.state.location.pathname).toBe(list.path)
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
})

test.each(lists)('$path 실패 뒤 다시 시도는 요청을 한 번만 늘리고 성공하면 목록을 보여 준다', async (list) => {
  let requests = 0
  let held: ReturnType<typeof holdResponse> | null = null
  let phase: 'fail' | 'hold-fail' | 'success' = 'fail'
  server.use(
    http.get(endpoint(list.listPath), async () => {
      requests += 1
      if (phase === 'fail') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      if (phase === 'hold-fail') {
        await held?.pending
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }
      return HttpResponse.json(list.rows)
    }),
  )
  const { queryClient, input } = show(list.path, new QueryClient())
  await waitForProjects(queryClient, user.id)
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(alert).toHaveTextContent(list.failureDescription)
  expect(alert).not.toHaveTextContent('다시 시도')
  expect(requests).toBe(1)
  expect(screen.queryByRole('link', { name: list.create })).not.toBeInTheDocument()

  held = holdResponse()
  phase = 'hold-fail'
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(requests).toBe(2))
  expect(await screen.findByRole('status')).toHaveTextContent('불러오는 중')
  expect(screen.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(requests).toBe(2)

  phase = 'success'
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('link', { name: list.row.name })).toBeVisible()
  expect(requests).toBe(3)
})

test('즉시 503이면 다시 시도를 빠르게 두 번 눌러도 요청은 한 번만 늘고 키보드로도 다시 시도한다', async () => {
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => {
      requests += 1
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input } = show('/tcs')
  await waitForProjects(queryClient, user.id)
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

test('다시 시도가 성공해 목록이 나와도 초점이 감싸는 요소에 남고 Tab은 만들기 링크로 간다', async () => {
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => {
      requests += 1
      if (requests === 1) return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json([item])
    }),
  )
  const { queryClient, input } = show('/tcs')
  await waitForProjects(queryClient, user.id)
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  const wrapper = screen.getByRole('main').querySelector('[tabindex="-1"]')
  expect(wrapper).not.toBeNull()
  await input.click(retry)
  expect(await screen.findByRole('link', { name: item.name })).toBeVisible()
  expect(wrapper).toHaveFocus()
  await input.tab()
  expect(screen.getByRole('link', { name: 'TC 만들기' })).toHaveFocus()
  expect(requests).toBe(2)
})

test.each([
  { path: '/tcs', listPath: `/projects/${project.id}/test-cases`, code: 'FORBIDDEN', status: 403 },
  { path: '/tcs', listPath: `/projects/${project.id}/test-cases`, code: 'NOT_FOUND', status: 404 },
  { path: '/tools', listPath: `/projects/${project.id}/tools`, code: 'FORBIDDEN', status: 403 },
  { path: '/tools', listPath: `/projects/${project.id}/tools`, code: 'NOT_FOUND', status: 404 },
] as const)('$path $code 응답은 문의 안내만 보여 준다', async ({ path, listPath, code, status }) => {
  server.use(
    http.get(endpoint(listPath), () =>
      HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status }),
    ),
  )
  const { queryClient } = show(path)
  await waitForProjects(queryClient, user.id)
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent(
    code === 'FORBIDDEN' ? '접근 권한이 없습니다.' : '프로젝트 또는 항목을 찾을 수 없습니다.',
  )
  expect(alert).toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  const main = within(screen.getByRole('main'))
  expect(main.queryByRole('table')).not.toBeInTheDocument()
  expect(main.queryByRole('button')).not.toBeInTheDocument()
})

test('세션이 만료되면 로그인 만료 안내만 보여 준다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () =>
      HttpResponse.json<ContractError>(
        { code: 'SESSION_EXPIRED', reason: 'Session expired', retryable: false },
        { status: 401 },
      ),
    ),
  )
  const { queryClient } = show('/tcs')
  await waitForProjects(queryClient, user.id)
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('로그인 세션이 만료되었습니다.')
  expect(alert).not.toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  const main = within(screen.getByRole('main'))
  expect(main.queryByRole('table')).not.toBeInTheDocument()
  expect(main.queryByRole('button')).not.toBeInTheDocument()
})

test('TC 표는 각 열의 값을 보이고 이름 링크는 같은 프로젝트의 상세 화면을 연다', async () => {
  const updatedAt = new Date(new Date().getFullYear(), 11, 14, 12, 0, 0)
  const rowItem: CatalogItem = {
    ...item,
    tools: [{ id: tool.id, name: '주문 API 응답 확인' }],
    updatedAt: updatedAt.toISOString(),
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([rowItem])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input, router } = show('/tcs')
  await waitForProjects(queryClient, user.id)
  const link = await screen.findByRole('link', { name: rowItem.name })
  const row = link.closest('tr')
  expect(row).not.toBeNull()
  expect(link).toHaveAccessibleDescription(rowItem.key)
  const table = within(screen.getByRole('table', { name: 'TC 목록' }))
  for (const name of ['TC', '저장 버전', '참조 Tool', '수정']) {
    expect(table.getByRole('columnheader', { name })).toBeVisible()
  }
  expect(within(row!).getByText(rowItem.key)).toBeVisible()
  expect(within(row!).getByText('rev.1')).toBeVisible()
  const badge = within(row!).getByTitle('주문 API 응답 확인')
  expect(badge).toHaveTextContent('주문 API 응답 확인')
  expect(badge.closest('a')).toBeNull()
  const time = within(row!).getByText('12. 14.')
  expect(time.tagName).toBe('TIME')
  expect(time).toHaveAttribute('dateTime', rowItem.updatedAt)
  expect(time).toHaveAttribute('title', `${updatedAt.getFullYear()}. 12. 14. 12:00:00`)
  expect(screen.getByText('1개')).toBeVisible()

  await input.click(link)
  expect(await screen.findByRole('heading', { name: rowItem.name, level: 1 })).toBeVisible()
  expect(router.state.location.pathname).toBe(`/tcs/${rowItem.id}`)
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})

test('Tool 표는 각 열의 값을 보이고 이름 링크는 같은 프로젝트의 상세 화면을 연다', async () => {
  const rowTool: ToolListItem = {
    ...tool,
    name: '주문 API 확인',
    purpose: '주문 흐름의 응답을 확인한다.',
    usedByTcCount: 0,
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([rowTool])),
    http.get(endpoint(`/projects/${project.id}/tools/${rowTool.id}`), () => HttpResponse.json(asToolDetail(rowTool))),
  )
  const { queryClient, input, router } = show('/tools')
  await waitForProjects(queryClient, user.id)
  const link = await screen.findByRole('link', { name: rowTool.name })
  const row = link.closest('tr')
  expect(row).not.toBeNull()
  const table = within(screen.getByRole('table', { name: 'Tool 목록' }))
  for (const name of ['이름', '용도', '사용 중인 TC']) {
    expect(table.getByRole('columnheader', { name })).toBeVisible()
  }
  expect(within(row!).getByText(rowTool.purpose)).toBeVisible()
  expect(within(row!).getByText('0')).toBeVisible()
  expect(screen.getByText('1개')).toBeVisible()

  await input.click(link)
  expect(await screen.findByRole('heading', { name: rowTool.name, level: 1 })).toBeVisible()
  expect(router.state.location.pathname).toBe(`/tools/${rowTool.id}`)
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})

test('참조 Tool이 없는 TC와 여러 도구를 쓴 TC, 다른 해 수정일과 사용 TC 0개를 한 흐름에서 보여 준다', async () => {
  const year = new Date().getFullYear()
  const thisYear = new Date(year, 11, 14, 12, 0, 0).toISOString()
  const lastYear = new Date(year - 1, 11, 14, 12, 0, 0).toISOString()
  const longTool = { id: '22222222-2222-4222-8222-222222222222', name: `주문 ${'확인'.repeat(30)}` }
  const shortTool = { id: '33333333-3333-4333-8333-333333333333', name: '검색' }
  const bareItem: CatalogItem = {
    ...item,
    id: '44444444-4444-4444-8444-444444444444',
    key: 'QA-002',
    name: '참조 없는 검사',
    updatedAt: lastYear,
  }
  const linkedItem: CatalogItem = {
    ...item,
    tools: [longTool, shortTool],
    updatedAt: thisYear,
  }
  const unusedTool: ToolListItem = {
    ...tool,
    id: '55555555-5555-4555-8555-555555555555',
    name: '아직 쓰지 않는 Tool',
    usedByTcCount: 0,
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([bareItem, linkedItem])),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([unusedTool])),
  )
  const { queryClient, input } = show('/tcs')
  await waitForProjects(queryClient, user.id)

  const bareRow = (await screen.findByRole('link', { name: bareItem.name })).closest('tr')
  expect(bareRow).not.toBeNull()
  expect(within(bareRow!).getByText('—')).toBeVisible()
  expect(within(bareRow!).getByText(`${year - 1}. 12. 14.`)).toBeVisible()

  const linkedRow = screen.getByRole('link', { name: linkedItem.name }).closest('tr')
  expect(linkedRow).not.toBeNull()
  const longBadge = within(linkedRow!).getByTitle(longTool.name)
  expect(longBadge).toHaveTextContent(longTool.name)
  expect(longBadge.closest('a')).toBeNull()
  const shortBadge = within(linkedRow!).getByText(shortTool.name)
  expect(longBadge.compareDocumentPosition(shortBadge) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(within(linkedRow!).getByText('12. 14.')).toBeVisible()
  expect(screen.getByText('2개')).toBeVisible()

  const nav = screen.getByRole('navigation', { name: '사이드바' })
  await input.click(within(nav).getByRole('link', { name: 'Tool' }))
  const toolRow = (await screen.findByRole('link', { name: unusedTool.name })).closest('tr')
  expect(toolRow).not.toBeNull()
  expect(within(toolRow!).getByText('0')).toBeVisible()
})

test('편집 중 일반 재조회 실패는 입력값을 유지하고 취소하면 실패 안내를 보여 준다', async () => {
  let requests = 0
  let failure = false
  let listFailure = false
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      if (!listFailure) return HttpResponse.json([tool])
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), async () => {
      requests += 1
      if (!failure) return HttpResponse.json(toolDetailOutput)
      await held.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input, router } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  expect(name).toHaveValue('변경한 이름')

  failure = true
  refocus()
  await waitFor(() => expect(requests).toBe(2))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  held.release()
  await waitFor(() => expect(queryClient.getQueryState(['tool', user.id, project.id, tool.id])?.status).toBe('error'))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()

  listFailure = true
  await input.click(screen.getByRole('button', { name: '취소' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(screen.queryByRole('link', { name: tool.name })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: `${tool.name} 편집`, level: 1 })).not.toBeInTheDocument()
})

const rev2Tool: ToolListItem = {
  ...tool,
  revision: 2,
  name: '브라우저 2',
  purpose: '새 용도',
  requiresBrowserSession: true,
  bodyMarkdown: '새 방법',
}
const rev2ToolDetail: ToolDetail = asToolDetail(rev2Tool)
const rev2Case: CaseDetail = {
  ...caseOutput,
  revision: 2,
  name: '리비전 2 검사',
  outlineMarkdown: '새 개요',
  steps: [{ stepNo: 1, title: '새 단계', bodyMarkdown: '새 단계 내용' }],
}
const conflictSavedBy = 'reviewer@example.org'
const conflictSavedAt = new Date(new Date().getFullYear(), 11, 15, 14, 20).toISOString()
const conflictCase: CaseDetail = { ...rev2Case, savedByEmail: conflictSavedBy, savedAt: conflictSavedAt }
const conflictToolDetail: ToolDetail = { ...rev2ToolDetail, savedByEmail: conflictSavedBy, savedAt: conflictSavedAt }
const rev3Case: CaseDetail = { ...conflictCase, revision: 3, name: '리비전 3 검사' }
const rev3ToolDetail: ToolDetail = { ...conflictToolDetail, revision: 3, name: '브라우저 3' }
const staleTargets = [
  {
    kind: 'TC',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    heading: `${item.key} ${item.name} 편집`,
    listPath: `/projects/${project.id}/test-cases`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    listRoute: '/tcs',
    latestName: conflictCase.name,
    latestListItem: { ...item, revision: 2, name: conflictCase.name },
    detailQueryKey: ['test-case', user.id, project.id, item.id],
  },
  {
    kind: 'Tool',
    path: `/tools/${tool.id}/edit?project=${project.key}`,
    heading: `${tool.name} 편집`,
    listPath: `/projects/${project.id}/tools`,
    putPath: `/projects/${project.id}/tools/${tool.id}`,
    detailPath: `/projects/${project.id}/tools/${tool.id}`,
    listRoute: '/tools',
    latestName: rev2Tool.name,
    latestListItem: rev2Tool,
    detailQueryKey: ['tool', user.id, project.id, tool.id],
  },
] as const

function staleNotice(kind: (typeof staleTargets)[number]['kind']) {
  return kind === 'TC' ? '편집하는 동안 이 TC가 바뀌었습니다' : '편집하는 동안 이 Tool이 바뀌었습니다'
}

function initialDetail(target: (typeof staleTargets)[number]) {
  return target.kind === 'TC' ? caseOutput : toolDetailOutput
}

function latestDetail(target: (typeof staleTargets)[number]) {
  return target.kind === 'TC' ? conflictCase : conflictToolDetail
}

function thirdDetail(target: (typeof staleTargets)[number]) {
  return target.kind === 'TC'
    ? { ...rev3Case, savedByEmail: 'second@example.org' }
    : { ...rev3ToolDetail, savedByEmail: 'second@example.org' }
}

function detailItemId(target: (typeof staleTargets)[number]) {
  return target.kind === 'TC' ? item.id : tool.id
}

function detailPagePath(target: (typeof staleTargets)[number]) {
  return target.kind === 'TC' ? `/tcs/${item.id}?project=${project.key}` : `/tools/${tool.id}?project=${project.key}`
}

function firePointerClick(element: Element, detail: number, pointerId: number) {
  fireEvent(element, new PointerEvent('click', { bubbles: true, cancelable: true, detail, pointerId }))
}

test.each(staleTargets)(
  '$kind 편집 저장이 STALE_REVISION으로 거절되면 최신 상세의 저장자와 시각을 안내하고 저장을 잠근다',
  async (target) => {
    let phase: 'initial' | 'current' = 'initial'
    let putRequests = 0
    let detailRequests = 0
    let detailRev: string | null = null
    let listRequests = 0
    let saved: unknown
    const detailHeld = holdResponse()
    const listHeld = holdResponse()
    server.use(
      http.get(endpoint(target.listPath), async () => {
        listRequests += 1
        if (target.kind === 'Tool' && phase === 'current') await listHeld.pending
        return HttpResponse.json(
          phase === 'initial' ? (target.kind === 'TC' ? [item] : [tool]) : [target.latestListItem],
        )
      }),
      ...(target.kind === 'TC'
        ? [
            http.get(endpoint(target.detailPath), async ({ request }) => {
              if (phase === 'initial') return HttpResponse.json(caseOutput)
              detailRequests += 1
              detailRev = new URL(request.url).searchParams.get('rev')
              await detailHeld.pending
              return HttpResponse.json(conflictCase)
            }),
          ]
        : [
            http.get(endpoint(target.detailPath), async ({ request }) => {
              if (phase === 'initial') return HttpResponse.json(toolDetailOutput)
              detailRequests += 1
              detailRev = new URL(request.url).searchParams.get('rev')
              await detailHeld.pending
              return HttpResponse.json(conflictToolDetail)
            }),
          ]),
      http.put(endpoint(target.putPath), async ({ request }) => {
        putRequests += 1
        saved = await request.json()
        if (putRequests === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(target.kind === 'TC' ? conflictCase : conflictToolDetail)
      }),
    )
    const { queryClient, input, router } = show(
      target.kind === 'Tool' ? `${target.listRoute}?project=${project.key}` : target.path,
    )
    await waitForProjects(queryClient, user.id)
    if (target.kind === 'Tool') {
      await input.click(await screen.findByRole('link', { name: tool.name }))
      expect(await screen.findByRole('heading', { name: tool.name, level: 1 })).toBeVisible()
      await input.click(screen.getByRole('link', { name: '편집' }))
    }
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    expect(screen.getByText('기준 rev.1')).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const stepTitle = target.kind === 'TC' ? screen.getByLabelText('제목') : null
    const fallback = '다른 저장이 먼저 반영되었습니다. 입력한 내용은 그대로 남아 있습니다.'
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(staleNotice(target.kind))
    expect(alert).toHaveTextContent(fallback)
    expect(alert).toHaveAccessibleName(staleNotice(target.kind))
    expect(alert).toHaveAccessibleDescription(fallback)
    expect(alert).toHaveFocus()
    expect(detailRequests).toBe(1)
    expect(detailRev).toBeNull()
    expect(putRequests).toBe(1)
    expect(saved).toMatchObject({ expectedRevision: 1, name: '변경한 이름' })
    expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()
    expect(save).toHaveAttribute('aria-disabled', 'true')
    expect(save).toHaveAttribute('aria-describedby', alert.id)
    expect(
      screen.queryByText('다른 곳에서 변경했습니다. 입력을 확인하고 최신 내용을 불러오세요.'),
    ).not.toBeInTheDocument()

    await input.click(name)
    await input.type(name, ' 계속')
    expect(name).toHaveValue('변경한 이름 계속')
    if (stepTitle) {
      await input.click(stepTitle)
      await input.type(stepTitle, ' 고침')
      expect(stepTitle).toHaveValue('첫 단계 고침')
      await input.click(name)
    }
    detailHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    expect(alert).toHaveAccessibleDescription(resolved)
    expect(name).toHaveFocus()

    refocus()
    await waitFor(() => expect(queryClient.getQueryData<{ revision: number }>(target.detailQueryKey)?.revision).toBe(2))
    expect(screen.getByText('기준 rev.1')).toBeVisible()
    expect(name).toHaveValue('변경한 이름 계속')
    expect(alert).toHaveTextContent(resolved)

    await input.click(save)
    await input.click(name)
    await input.keyboard('{Enter}')
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(putRequests).toBe(1)
    expect(name).toHaveValue('변경한 이름 계속')

    await input.click(screen.getByRole('button', { name: '취소' }))
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
    if (target.kind === 'Tool') {
      await waitFor(() => expect(listRequests).toBe(3))
      await input.click(screen.getByRole('link', { name: tool.name }))
    } else {
      await input.click(await screen.findByRole('link', { name: target.latestName }))
    }
    expect(await screen.findByRole('heading', { name: target.latestName, level: 1 })).toBeVisible()
    await input.click(screen.getByRole('link', { name: '편집' }))
    expect(
      await screen.findByRole('heading', {
        name: target.kind === 'TC' ? `${item.key} ${target.latestName} 편집` : `${target.latestName} 편집`,
        level: 1,
      }),
    ).toBeVisible()
    expect(screen.getByText('기준 rev.2')).toBeVisible()
    expect(screen.getByLabelText('이름')).toHaveValue(target.latestName)
    if (target.kind === 'Tool') {
      expect(screen.getByLabelText('용도')).toHaveValue(rev2Tool.purpose)
      expect(screen.getByLabelText('사용법')).toHaveValue(rev2Tool.bodyMarkdown)
      listHeld.release()
    }
    expect(screen.queryByText('저장 버전 충돌을 해결하세요.')).not.toBeInTheDocument()
    const reopenedSave = screen.getByRole('button', { name: '저장' })
    expect(reopenedSave).not.toHaveAttribute('aria-disabled')
    expect(reopenedSave).not.toHaveAttribute('aria-describedby')
    await input.click(reopenedSave)
    await waitFor(() => expect(putRequests).toBe(2))
    expect(saved).toMatchObject({ expectedRevision: 2, name: target.latestName })
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)(
  '$kind 편집 저장이 STALE_REVISION으로 거절되고 최신 상세 조회가 실패해도 안내 상자와 저장 잠금을 보인다',
  async (target) => {
    let phase: 'initial' | 'current' = 'initial'
    let putRequests = 0
    let detailRequests = 0
    server.use(
      http.get(endpoint(target.listPath), () => HttpResponse.json(target.kind === 'TC' ? [item] : [tool])),
      ...(target.kind === 'TC'
        ? [
            http.get(endpoint(target.detailPath), () => {
              if (phase === 'initial') return HttpResponse.json(caseOutput)
              detailRequests += 1
              return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
            }),
          ]
        : [
            http.get(endpoint(target.detailPath), () => {
              if (phase === 'initial') return HttpResponse.json(toolDetailOutput)
              detailRequests += 1
              return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
            }),
          ]),
      http.put(endpoint(target.putPath), () => {
        putRequests += 1
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const fallback = '다른 저장이 먼저 반영되었습니다. 입력한 내용은 그대로 남아 있습니다.'

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(detailRequests).toBe(1))
    expect(alert).toHaveTextContent(staleNotice(target.kind))
    expect(alert).toHaveTextContent(fallback)
    expect(alert).toHaveAccessibleName(staleNotice(target.kind))
    expect(alert).toHaveAccessibleDescription(fallback)
    expect(alert).toHaveFocus()
    expect(save).toHaveAttribute('aria-disabled', 'true')
    expect(save).toHaveAttribute('aria-describedby', alert.id)
    expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()

    await input.click(save)
    await input.click(name)
    await input.keyboard('{Enter}')
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(putRequests).toBe(1)
    expect(name).toHaveValue('변경한 이름')
  },
)

test.each(staleTargets)(
  '$kind 편집 경합 안내에서 바뀐 내용을 비교하고 닫으면 입력과 초점을 유지한다',
  async (target) => {
    let phase: 'initial' | 'held' = 'initial'
    let detailReads = 0
    let putRequests = 0
    const readStarted = holdResponse()
    const readHeld = holdResponse()
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        detailReads += 1
        readStarted.release()
        await readHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), () => {
        putRequests += 1
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '초안 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'held'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await readStarted.pending
    expect(alert).toHaveFocus()
    const compare = within(alert).getByRole('button', { name: '바뀐 내용 보기' })
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    const discard = within(alert).getByRole('button', { name: '내 수정 버리기' })
    expect(compare).toHaveAttribute('aria-disabled', 'true')
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    expect(discard).not.toHaveAttribute('aria-disabled')
    await input.click(compare)
    await input.click(overwrite)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(putRequests).toBe(1)
    expect(detailReads).toBe(1)

    readHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    expect(compare).not.toHaveAttribute('aria-disabled')
    expect(overwrite).not.toHaveAttribute('aria-disabled')
    expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()

    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    try {
      await input.click(compare)
      const dialog = await screen.findByRole('dialog')
      expect(within(dialog).getByRole('heading', { name: '바뀐 내용 보기' })).toBeVisible()
      expect(within(dialog).getByText('기준 저장 버전 rev.1 ↔ 현재 저장 버전 rev.2')).toBeVisible()
      expect(within(dialog).getByRole('heading', { name: '이름', level: 3 })).toBeVisible()
      expect(
        within(dialog).getByRole('heading', { name: target.kind === 'TC' ? '단계' : '용도', level: 3 }),
      ).toBeVisible()
      expect(within(dialog).queryByText('초안 이름')).not.toBeInTheDocument()
      expect(putRequests).toBe(1)
      expect(detailReads).toBe(1)
      await input.click(within(dialog).getByRole('button', { name: '닫기' }))
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
      expect(compare).toHaveFocus()
      expect(name).toHaveValue('초안 이름')
      expect(fetchSpy).not.toHaveBeenCalled()
    } finally {
      fetchSpy.mockRestore()
    }
  },
)

test.each(staleTargets)(
  '$kind 편집 덮어쓰기는 화면의 값과 안내의 최신 버전을 보내고 요청 중 세 버튼과 입력을 잠근다',
  async (target) => {
    let phase: 'initial' | 'current' = 'initial'
    const putHeld = holdResponse()
    const savedBodies: Record<string, unknown>[] = []
    server.use(
      http.get(endpoint(target.detailPath), () =>
        HttpResponse.json(phase === 'initial' ? initialDetail(target) : latestDetail(target)),
      ),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as Record<string, unknown>)
        if (savedBodies.length === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        await putHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
    )
    const { queryClient, input, router } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    if (target.kind === 'TC') {
      const outline = screen.getByLabelText('개요')
      await input.clear(outline)
      await input.type(outline, '고친 개요')
      await input.click(screen.getByRole('checkbox', { name: '단독 실행' }))
      const stepTitle = screen.getByLabelText('제목')
      await input.clear(stepTitle)
      await input.type(stepTitle, '고친 단계')
    } else {
      const purpose = screen.getByLabelText('용도')
      await input.clear(purpose)
      await input.type(purpose, '고친 용도')
      const body = screen.getByLabelText('사용법')
      await input.clear(body)
      await input.type(body, '고친 사용법')
      await input.click(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }))
      await input.click(await screen.findByRole('option', { name: '필요' }))
    }
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))

    await input.dblClick(overwrite)
    await waitFor(() => expect(savedBodies).toHaveLength(2))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await waitFor(() => expect(name).toHaveAttribute('readonly'))
    for (const label of ['바뀐 내용 보기', '내 수정으로 덮어쓰기', '내 수정 버리기']) {
      expect(within(alert).getByRole('button', { name: label })).toHaveAttribute('aria-disabled', 'true')
    }
    expect(save).toHaveAttribute('aria-disabled', 'true')
    if (target.kind === 'TC') {
      expect(screen.getByLabelText('개요')).toHaveAttribute('readonly')
      expect(screen.getByLabelText('제목')).toHaveAttribute('readonly')
    } else {
      expect(screen.getByLabelText('용도')).toHaveAttribute('readonly')
      expect(screen.getByLabelText('사용법')).toHaveAttribute('readonly')
    }
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies).toHaveLength(2)

    putHeld.release()
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
    expect(savedBodies[1]).toMatchObject({ expectedRevision: 2, name: '변경한 이름' })
    if (target.kind === 'TC') {
      expect(savedBodies[1]).toMatchObject({
        outlineMarkdown: '고친 개요',
        exclusiveRun: true,
        steps: [{ title: '고친 단계', bodyMarkdown: '단계 내용', stepNo: 1 }],
      })
    } else {
      expect(savedBodies[1]).toMatchObject({
        purpose: '고친 용도',
        requiresBrowserSession: true,
        bodyMarkdown: '고친 사용법',
      })
    }
  },
)

test.each(staleTargets)('$kind 편집 덮어쓰기 중 다시 경합하면 새로 읽은 버전으로만 저장한다', async (target) => {
  type Phase = 'initial' | 'rev2' | 'rev3'
  let phase: Phase = 'initial'
  let holdNextRead = false
  let detailReads = 0
  const read3Started = holdResponse()
  const read3Held = holdResponse()
  const savedBodies: Record<string, unknown>[] = []
  const rev3 = target.kind === 'TC' ? rev3Case : rev3ToolDetail
  const rev2 = target.kind === 'TC' ? conflictCase : conflictToolDetail
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      detailReads += 1
      if (phase === 'rev3' && holdNextRead) {
        read3Started.release()
        await read3Held.pending
        return HttpResponse.json(rev3)
      }
      return HttpResponse.json(phase === 'rev2' ? rev2 : rev3)
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as Record<string, unknown>)
      if (savedBodies.length <= 2) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(rev3)
    }),
  )
  const { queryClient, input, router } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'rev2'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  phase = 'rev3'
  refocus()
  await waitFor(() => expect(queryClient.getQueryData<{ revision: number }>(target.detailQueryKey)?.revision).toBe(3))
  await input.click(within(alert).getByRole('button', { name: '바뀐 내용 보기' }))
  const firstDialog = await screen.findByRole('dialog')
  expect(within(firstDialog).getByText('기준 저장 버전 rev.1 ↔ 현재 저장 버전 rev.2')).toBeVisible()
  await input.click(within(firstDialog).getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(within(alert).getByRole('button', { name: '바뀐 내용 보기' })).toHaveFocus()

  holdNextRead = true
  await input.click(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' }))
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies[1]).toMatchObject({ expectedRevision: 2 })
  await read3Started.pending
  await waitFor(() => expect(alert).toHaveFocus())
  const compareAfterStale = within(alert).getByRole('button', { name: '바뀐 내용 보기' })
  const overwriteAfterStale = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  expect(compareAfterStale).toHaveAttribute('aria-disabled', 'true')
  expect(overwriteAfterStale).toHaveAttribute('aria-disabled', 'true')
  await input.click(compareAfterStale)
  await input.click(overwriteAfterStale)
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(savedBodies).toHaveLength(2)

  read3Held.release()
  await waitFor(() => expect(compareAfterStale).not.toHaveAttribute('aria-disabled'))
  await input.click(compareAfterStale)
  const secondDialog = await screen.findByRole('dialog')
  expect(within(secondDialog).getByText('기준 저장 버전 rev.1 ↔ 현재 저장 버전 rev.3')).toBeVisible()
  await input.click(within(secondDialog).getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(detailReads).toBeGreaterThanOrEqual(3)

  await input.click(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' }))
  await waitFor(() => expect(savedBodies).toHaveLength(3))
  expect(savedBodies[2]).toMatchObject({ expectedRevision: 3, name: '변경한 이름' })
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2, 3])
})

test('TC 덮어쓰기는 최신 버전에 없는 단계의 stepNo를 빼고 나머지는 유지한다', async () => {
  const initial: CaseDetail = {
    ...caseOutput,
    steps: [
      { stepNo: 1, title: '첫 단계', bodyMarkdown: '본문1' },
      { stepNo: 2, title: '둘째 단계', bodyMarkdown: '본문2' },
    ],
  }
  const latest: CaseDetail = {
    ...conflictCase,
    steps: [
      { stepNo: 1, title: '새 단계', bodyMarkdown: '새 단계 내용' },
      { stepNo: 3, title: '셋째 단계', bodyMarkdown: '본문3' },
    ],
  }
  let phase: 'initial' | 'current' = 'initial'
  const savedBodies: { expectedRevision: number; steps: Record<string, unknown>[] }[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json(phase === 'initial' ? initial : latest),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number; steps: Record<string, unknown>[] })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(latest)
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  expect(await screen.findByRole('button', { name: '둘째 단계' })).toBeVisible()
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  phase = 'current'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies[1]?.expectedRevision).toBe(2)
  expect(savedBodies[1]?.steps).toEqual([
    { title: '첫 단계', bodyMarkdown: '본문1', stepNo: 1 },
    { title: '둘째 단계', bodyMarkdown: '본문2' },
  ])
  expect(savedBodies[1]?.steps[1]).not.toHaveProperty('stepNo')
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('TC 덮어쓰기 요청은 화면의 참조 Tool 칩 ID만 담고 저장 중에는 선택을 잠근다', async () => {
  const otherTool: ToolListItem = {
    ...tool,
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    key: 'QA-009',
    name: '결제 확인',
  }
  const thirdTool: ToolListItem = {
    ...tool,
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
    key: 'QA-010',
    name: '주문 조회',
  }
  const initial: CaseDetail = { ...caseOutput, toolIds: [tool.id] }
  const latest: CaseDetail = { ...conflictCase, toolIds: [tool.id] }
  let phase: 'initial' | 'current' = 'initial'
  const putHeld = holdResponse()
  const savedBodies: { expectedRevision: number; toolIds?: string[] }[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool, otherTool, thirdTool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json(phase === 'initial' ? initial : latest),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number; toolIds?: string[] })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      await putHeld.pending
      return HttpResponse.json(latest)
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  expect(await screen.findByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  await input.click(screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  await input.click(await screen.findByRole('option', { name: new RegExp(otherTool.name) }))
  await input.keyboard('{Escape}')
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherTool.name} 빼기` })).toBeVisible()
  expect(screen.queryByRole('button', { name: `${thirdTool.name} 빼기` })).not.toBeInTheDocument()
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  phase = 'current'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies[1]).toMatchObject({ expectedRevision: 2 })
  expect(savedBodies[1]?.toolIds).toEqual([tool.id, otherTool.id])

  const trigger = screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' })
  const chip = screen.getByRole('button', { name: `${tool.name} 빼기` })
  const otherChip = screen.getByRole('button', { name: `${otherTool.name} 빼기` })
  await waitFor(() => expect(trigger).toHaveAttribute('aria-disabled', 'true'))
  expect(chip).toHaveAttribute('aria-disabled', 'true')
  expect(otherChip).toHaveAttribute('aria-disabled', 'true')
  await input.click(trigger)
  await input.click(chip)
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherTool.name} 빼기` })).toBeVisible()

  putHeld.release()
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test.each(staleTargets)('$kind 편집은 더블클릭의 두 번째 클릭으로 새로 읽은 버전을 덮어쓰지 않는다', async (target) => {
  type Phase = 'initial' | 'rev2' | 'rev3'
  let phase: Phase = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const third = thirdDetail(target)
  server.use(
    http.get(endpoint(target.detailPath), () =>
      HttpResponse.json(phase === 'initial' ? initialDetail(target) : phase === 'rev2' ? latestDetail(target) : third),
    ),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length <= 2) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(third)
    }),
  )
  const { queryClient, input, router } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const firstResolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  const secondResolved = `second@example.org 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'rev2'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await waitFor(() => expect(alert).toHaveTextContent(firstResolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  phase = 'rev3'
  await input.click(overwrite)
  await waitFor(() => expect(alert).toHaveTextContent(secondResolved))
  await waitFor(() =>
    expect(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })).not.toHaveAttribute('aria-disabled'),
  )
  fireEvent.click(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' }), { detail: 2 })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
  expect(alert).toHaveTextContent(secondResolved)
  expect(name).toHaveValue('변경한 이름')
  await input.click(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' }))
  await waitFor(() => expect(savedBodies).toHaveLength(3))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2, 3])
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

test.each(staleTargets)(
  '$kind 편집은 누르고 있는 Enter의 반복 입력으로 새로 읽은 버전을 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'rev2' | 'rev3'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const third = thirdDetail(target)
    server.use(
      http.get(endpoint(target.detailPath), () =>
        HttpResponse.json(
          phase === 'initial' ? initialDetail(target) : phase === 'rev2' ? latestDetail(target) : third,
        ),
      ),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length <= 2) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(third)
      }),
    )
    const { queryClient, input, router } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const firstResolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    const secondResolved = `second@example.org 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'rev2'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(firstResolved))
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    overwrite.focus()
    phase = 'rev3'
    fireEvent.keyDown(overwrite, { key: 'Enter' })
    fireEvent.click(overwrite)
    await waitFor(() => expect(alert).toHaveTextContent(secondResolved))
    await waitFor(() =>
      expect(within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })).not.toHaveAttribute('aria-disabled'),
    )
    const current = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    fireEvent.keyDown(current, { key: 'Enter', repeat: true })
    fireEvent.click(current)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    fireEvent.keyDown(current, { key: 'Enter' })
    fireEvent.click(current)
    await waitFor(() => expect(savedBodies).toHaveLength(3))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2, 3])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)(
  '$kind 편집은 기록 없이 반복되거나 누르고 있는 Enter의 클릭으로 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'current'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    server.use(
      http.get(endpoint(target.detailPath), () =>
        HttpResponse.json(phase === 'initial' ? initialDetail(target) : latestDetail(target)),
      ),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(latestDetail(target))
      }),
    )
    const { queryClient, input, router } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    overwrite.focus()
    fireEvent.keyDown(overwrite, { key: 'Enter', repeat: true })
    fireEvent.click(overwrite)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    expect(alert).toHaveTextContent(resolved)
    expect(name).toHaveValue('변경한 이름')
    fireEvent.keyDown(overwrite, { key: 'Enter' })
    fireEvent.keyDown(overwrite, { key: 'Enter', repeat: true })
    fireEvent.click(overwrite)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    expect(alert).toHaveTextContent(resolved)
    fireEvent.keyDown(overwrite, { key: 'Enter' })
    fireEvent.click(overwrite)
    await waitFor(() => expect(savedBodies).toHaveLength(2))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

const mouseHeldCases = staleTargets.flatMap((target) =>
  [
    { interrupt: 'none', interruptLabel: '추가 입력 없이' },
    { interrupt: 'tab', interruptLabel: 'Tab을 누른 뒤' },
    { interrupt: 'space', interruptLabel: 'Space를 누른 뒤' },
    { interrupt: 'enter', interruptLabel: 'Enter를 누른 뒤' },
    { interrupt: 'escape', interruptLabel: 'Escape를 누른 뒤' },
  ].map(({ interrupt, interruptLabel }) => ({ ...target, interrupt, interruptLabel })),
)

test.each(mouseHeldCases)(
  '$kind 편집은 최신 버전을 읽는 동안 마우스를 누른 채 $interruptLabel 놓아도 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'current'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const readStarted = holdResponse()
    const readHeld = holdResponse()
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        readStarted.release()
        await readHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(latestDetail(target))
      }),
    )
    const { queryClient, input, router } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await readStarted.pending
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    overwrite.focus()
    fireEvent.pointerDown(overwrite, { pointerId: 1, pointerType: 'mouse', button: 0 })
    if (target.interrupt === 'tab') {
      fireEvent.keyDown(overwrite, { key: 'Tab' })
      screen.getByLabelText('이름').focus()
    } else if (target.interrupt === 'space') {
      fireEvent.keyDown(overwrite, { key: ' ' })
      fireEvent.keyUp(overwrite, { key: ' ' })
      fireEvent.click(overwrite)
    } else if (target.interrupt === 'enter') {
      fireEvent.keyDown(overwrite, { key: 'Enter' })
      fireEvent.click(overwrite)
      fireEvent.keyUp(overwrite, { key: 'Enter' })
    } else if (target.interrupt === 'escape') {
      fireEvent.keyDown(overwrite, { key: 'Escape' })
      fireEvent.keyUp(overwrite, { key: 'Escape' })
    }
    readHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    fireEvent.pointerUp(overwrite, { pointerType: 'mouse', button: 0 })
    fireEvent.click(overwrite, { detail: 1 })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    expect(alert).toHaveTextContent(resolved)
    expect(name).toHaveValue('변경한 이름')
    await input.click(overwrite)
    await waitFor(() => expect(savedBodies).toHaveLength(2))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)('$kind 편집은 최신 버전을 읽는 동안 누르고 있던 Space로 덮어쓰지 않는다', async (target) => {
  type Phase = 'initial' | 'current'
  let phase: Phase = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const readStarted = holdResponse()
  const readHeld = holdResponse()
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      readStarted.release()
      await readHeld.pending
      return HttpResponse.json(latestDetail(target))
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(latestDetail(target))
    }),
  )
  const { queryClient, input, router } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'current'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await readStarted.pending
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  expect(overwrite).toHaveAttribute('aria-disabled', 'true')
  overwrite.focus()
  fireEvent.keyDown(overwrite, { key: ' ' })
  readHeld.release()
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  fireEvent.keyUp(overwrite, { key: ' ' })
  await Promise.resolve()
  fireEvent.click(overwrite)
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  expect(alert).toHaveTextContent(resolved)
  expect(name).toHaveValue('변경한 이름')
  fireEvent.keyDown(overwrite, { key: ' ' })
  fireEvent.keyUp(overwrite, { key: ' ' })
  fireEvent.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

test.each(staleTargets)('$kind 편집은 pointerdown과 keydown 없이 click만 보낸 조작으로 덮어쓴다', async (target) => {
  type Phase = 'initial' | 'current'
  let phase: Phase = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const readStarted = holdResponse()
  const readHeld = holdResponse()
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      readStarted.release()
      await readHeld.pending
      return HttpResponse.json(latestDetail(target))
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(latestDetail(target))
    }),
  )
  const { queryClient, input, router } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'current'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await readStarted.pending
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  fireEvent.pointerDown(overwrite, { pointerId: 1 })
  readHeld.release()
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  fireEvent.pointerUp(overwrite)
  fireEvent.click(overwrite, { detail: 1 })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  fireEvent.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

test.each(staleTargets)(
  '$kind 편집은 새 pointerdown 없이 온 두 번째 포인터 click으로 새로 읽은 버전을 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'rev2' | 'rev3'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const readStarted = holdResponse()
    const readHeld = holdResponse()
    const third = thirdDetail(target)
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        if (phase === 'rev2') return HttpResponse.json(latestDetail(target))
        readStarted.release()
        await readHeld.pending
        return HttpResponse.json(third)
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          phase = 'rev2'
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        if (savedBodies.length === 2) {
          phase = 'rev3'
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(third)
      }),
    )
    const { queryClient, input, router } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const firstResolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    const secondResolved = `second@example.org 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(firstResolved))
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    await input.click(overwrite)
    await readStarted.pending
    const locked = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(locked).toHaveAttribute('aria-disabled', 'true'))
    fireEvent.pointerDown(locked, { pointerId: 1, pointerType: 'mouse', button: 1 })
    firePointerClick(locked, 1, 1)
    readHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(secondResolved))
    await waitFor(() => expect(locked).not.toHaveAttribute('aria-disabled'))
    firePointerClick(locked, 1, 1)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    expect(alert).toHaveTextContent(secondResolved)
    expect(name).toHaveValue('변경한 이름')
    await input.click(locked)
    await waitFor(() => expect(savedBodies).toHaveLength(3))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2, 3])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)(
  '$kind 편집은 터치를 누른 채 안내 다른 곳을 마우스로 클릭해도 터치를 놓을 때 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'current'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const readStarted = holdResponse()
    const readHeld = holdResponse()
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        readStarted.release()
        await readHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(latestDetail(target))
      }),
    )
    const { queryClient, input, router } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await readStarted.pending
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    fireEvent.pointerDown(overwrite, { pointerId: 2, pointerType: 'touch', button: 0 })
    fireEvent.pointerDown(alert, { pointerId: 1, pointerType: 'mouse', button: 0 })
    fireEvent.pointerUp(alert, { pointerId: 1, pointerType: 'mouse', button: 0 })
    fireEvent.click(alert, { detail: 1 })
    readHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    fireEvent.pointerUp(overwrite, { pointerId: 2, pointerType: 'touch', button: 0 })
    firePointerClick(overwrite, 1, 2)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    expect(alert).toHaveTextContent(resolved)
    expect(name).toHaveValue('변경한 이름')
    await input.click(overwrite)
    await waitFor(() => expect(savedBodies).toHaveLength(2))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)(
  '$kind 편집은 마우스를 누른 채 조회가 끝난 뒤 안내 다른 곳에 터치를 시작해도 마우스를 놓을 때 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'current'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const readStarted = holdResponse()
    const readHeld = holdResponse()
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        readStarted.release()
        await readHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(latestDetail(target))
      }),
    )
    const { queryClient, input, router } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'current'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await readStarted.pending
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    fireEvent.pointerDown(overwrite, { pointerId: 1, pointerType: 'mouse', button: 0 })
    readHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    fireEvent.pointerDown(alert, { pointerId: 2, pointerType: 'touch', button: 0 })
    fireEvent.pointerUp(overwrite, { pointerId: 1, pointerType: 'mouse', button: 0 })
    firePointerClick(overwrite, 1, 1)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    expect(alert).toHaveTextContent(resolved)
    expect(name).toHaveValue('변경한 이름')
    await input.click(overwrite)
    await waitFor(() => expect(savedBodies).toHaveLength(2))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

test.each(staleTargets)('$kind 편집은 pointercancel과 blur가 누르기 기록을 지우지 않는다', async (target) => {
  type Phase = 'initial' | 'current'
  let phase: Phase = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const readStarted = holdResponse()
  const readHeld = holdResponse()
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      readStarted.release()
      await readHeld.pending
      return HttpResponse.json(latestDetail(target))
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(latestDetail(target))
    }),
  )
  const { queryClient, input, router } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'current'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await readStarted.pending
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  expect(overwrite).toHaveAttribute('aria-disabled', 'true')
  fireEvent.pointerDown(overwrite, { pointerId: 1, pointerType: 'mouse', button: 0 })
  fireEvent.pointerCancel(overwrite, { pointerType: 'mouse' })
  fireEvent.blur(overwrite)
  readHeld.release()
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  fireEvent.click(overwrite, { detail: 1 })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  expect(alert).toHaveTextContent(resolved)
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

const pendingPressCases = staleTargets.flatMap((target) =>
  [
    { pointerLabel: '마우스로', pointerType: 'mouse' },
    { pointerLabel: '터치로', pointerType: 'touch' },
  ].map(({ pointerLabel, pointerType }) => ({ ...target, pointerLabel, pointerType })),
)

test.each(pendingPressCases)(
  '$kind 편집은 덮어쓰기 요청 중 잠긴 버튼을 $pointerLabel 누른 채 놓아도 보지 못한 버전을 덮어쓰지 않는다',
  async (target) => {
    type Phase = 'initial' | 'rev2' | 'rev3'
    let phase: Phase = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    const put2Started = holdResponse()
    const put2Held = holdResponse()
    const third = thirdDetail(target)
    server.use(
      http.get(endpoint(target.detailPath), () =>
        HttpResponse.json(
          phase === 'initial' ? initialDetail(target) : phase === 'rev2' ? latestDetail(target) : third,
        ),
      ),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        if (savedBodies.length === 1) {
          phase = 'rev2'
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        if (savedBodies.length === 2) {
          phase = 'rev3'
          put2Started.release()
          await put2Held.pending
          return HttpResponse.json<ContractError>(
            { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(third)
      }),
    )
    const { queryClient, input, router } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const firstResolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    const secondResolved = `second@example.org 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(firstResolved))
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
    await input.click(overwrite)
    await put2Started.pending
    const locked = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(locked).toHaveAttribute('aria-disabled', 'true')
    locked.focus()
    fireEvent.pointerDown(locked, { pointerType: target.pointerType, button: 0, pointerId: 1 })
    put2Held.release()
    await waitFor(() => expect(alert).toHaveTextContent(secondResolved))
    await waitFor(() => expect(alert).toHaveFocus())
    fireEvent.blur(locked)
    await waitFor(() => expect(locked).not.toHaveAttribute('aria-disabled'))
    fireEvent.pointerUp(locked, { pointerType: target.pointerType, button: 0, pointerId: 1 })
    fireEvent.click(locked, { detail: 1 })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
    expect(alert).toHaveTextContent(secondResolved)
    expect(name).toHaveValue('변경한 이름')
    await input.click(locked)
    await waitFor(() => expect(savedBodies).toHaveLength(3))
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2, 3])
    await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
  },
)

const lockedClickOnlyCases = staleTargets.flatMap((target) =>
  [
    { mode: 'mouse', modeLabel: '마우스 누르기를 끝낸 뒤' },
    { mode: 'touch', modeLabel: '터치 누르기를 끝낸 뒤' },
    { mode: 'space', modeLabel: 'Space를 누른 뒤' },
    { mode: 'enter', modeLabel: 'Enter를 누른 뒤' },
    { mode: 'right', modeLabel: '우클릭한 뒤' },
    { mode: 'middle', modeLabel: '가운데 클릭한 뒤' },
    { mode: 'focus', modeLabel: 'Space keyup을 놓친 창으로 돌아온 뒤' },
    { mode: 'focus-enter', modeLabel: 'Enter keyup을 놓친 창으로 돌아온 뒤' },
  ].map(({ mode, modeLabel }) => ({ ...target, mode, modeLabel })),
)

test.each(lockedClickOnlyCases)('$kind 편집은 잠긴 동안 $modeLabel click만 보내면 한 번에 저장한다', async (target) => {
  type Phase = 'initial' | 'current'
  let phase: Phase = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const readStarted = holdResponse()
  const readHeld = holdResponse()
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      readStarted.release()
      await readHeld.pending
      return HttpResponse.json(latestDetail(target))
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(latestDetail(target))
    }),
  )
  const { queryClient, input, router } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

  phase = 'current'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await readStarted.pending
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  expect(overwrite).toHaveAttribute('aria-disabled', 'true')
  overwrite.focus()
  if (target.mode === 'mouse' || target.mode === 'touch') {
    const pointerType = target.mode === 'touch' ? 'touch' : 'mouse'
    fireEvent.pointerDown(overwrite, { pointerType, button: 0, pointerId: 1 })
    fireEvent.pointerUp(overwrite, { pointerType, button: 0, pointerId: 1 })
  } else if (target.mode === 'space') {
    fireEvent.keyDown(overwrite, { key: ' ' })
    fireEvent.keyUp(overwrite, { key: ' ' })
  } else if (target.mode === 'enter') {
    fireEvent.keyDown(overwrite, { key: 'Enter' })
    fireEvent.keyUp(overwrite, { key: 'Enter' })
  } else if (target.mode === 'right') {
    fireEvent.pointerDown(overwrite, { pointerId: 1, button: 2 })
    fireEvent.pointerUp(overwrite, { button: 2 })
  } else if (target.mode === 'focus') {
    fireEvent.keyDown(overwrite, { key: ' ' })
    fireEvent(window, new Event('focus'))
  } else if (target.mode === 'focus-enter') {
    fireEvent.keyDown(overwrite, { key: 'Enter' })
    fireEvent(window, new Event('focus'))
  } else {
    fireEvent.pointerDown(overwrite, { pointerId: 1, button: 1 })
    fireEvent.pointerUp(overwrite, { button: 1 })
  }
  readHeld.release()
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  fireEvent.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1, 2])
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

const discardReadCases = staleTargets.flatMap((target) =>
  [
    { outcome: '성공', readFailed: false },
    { outcome: '실패', readFailed: true },
  ].map(({ outcome, readFailed }) => ({ ...target, outcome, readFailed })),
)

test.each(discardReadCases)(
  '$kind 내 수정 버리기는 상세 캐시의 최신 버전을 보여 다시 읽기 $outcome 뒤에도 남기고 다시 편집하면 최신 값과 기준으로 채운다',
  async (target) => {
    type Phase = 'initial' | 'conflict' | 'after-discard' | 'recovered'
    let phase: Phase = 'initial'
    const afterDiscardStarted = holdResponse()
    const afterDiscardHeld = holdResponse()
    const savedBodies: { expectedRevision: number }[] = []
    server.use(
      http.get(endpoint(target.detailPath), async ({ request }) => {
        const rev = new URL(request.url).searchParams.get('rev')
        if (rev === '1') return HttpResponse.json(initialDetail(target))
        if (rev === '2') return HttpResponse.json(latestDetail(target))
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        if (phase === 'conflict') return HttpResponse.json(latestDetail(target))
        if (phase === 'recovered') return HttpResponse.json(latestDetail(target))
        afterDiscardStarted.release()
        await afterDiscardHeld.pending
        if (target.readFailed) {
          return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
        }
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input, router } = show(detailPagePath(target))
    await waitForProjects(queryClient, user.id)
    const initialName = initialDetail(target).name
    expect(await screen.findByRole('heading', { name: initialName, level: 1 })).toBeVisible()
    await input.click(screen.getByRole('link', { name: '편집' }))
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '버릴 이름')
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
    phase = 'conflict'
    await input.click(screen.getByRole('button', { name: '저장' }))
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    phase = 'after-discard'
    const discard = within(alert).getByRole('button', { name: '내 수정 버리기' })
    expect(discard).not.toHaveAttribute('aria-disabled')
    await input.click(discard)
    const detailPathname = target.kind === 'TC' ? `/tcs/${item.id}` : `/tools/${tool.id}`
    await waitFor(() => expect(router.state.location.pathname).toBe(detailPathname))
    await afterDiscardStarted.pending
    const latestName = target.kind === 'TC' ? conflictCase.name : conflictToolDetail.name
    const detailKey = catalogDetailQueryKey(
      user.id,
      project.id,
      target.kind === 'TC' ? 'tc' : 'tool',
      detailItemId(target),
    )
    expect(queryClient.getQueryData<{ revision: number }>(detailKey)?.revision).toBe(2)
    expect(await screen.findByRole('heading', { name: latestName, level: 1 })).toBeVisible()
    expect(new URLSearchParams(router.state.location.searchStr).get('rev')).toBeNull()
    expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    afterDiscardHeld.release()
    await waitFor(() =>
      expect(queryClient.getQueryState(detailKey)?.status).toBe(target.readFailed ? 'error' : 'success'),
    )
    expect(await screen.findByRole('heading', { name: latestName, level: 1 })).toBeVisible()
    expect(screen.getByText(/rev\.2 · 저장/)).toBeVisible()
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
    phase = 'recovered'
    await input.click(screen.getByRole('link', { name: '편집' }))
    const editHeading = target.kind === 'TC' ? `${item.key} ${latestName} 편집` : `${latestName} 편집`
    expect(await screen.findByRole('heading', { name: editHeading, level: 1 })).toBeVisible()
    expect(screen.getByText('기준 rev.2')).toBeVisible()
    expect(screen.getByLabelText('이름')).toHaveValue(latestName)
    if (target.kind === 'TC') {
      expect(screen.getByLabelText('개요')).toHaveValue(conflictCase.outlineMarkdown)
    } else {
      expect(screen.getByLabelText('용도')).toHaveValue(conflictToolDetail.purpose)
      expect(screen.getByLabelText('사용법')).toHaveValue(conflictToolDetail.bodyMarkdown)
    }
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  },
)

test.each(staleTargets)('$kind 내 수정 버리기는 최신 버전을 읽지 못했으면 예전 상세 캐시를 지운다', async (target) => {
  type Phase = 'initial' | 'conflict' | 'after-discard'
  let phase: Phase = 'initial'
  const afterDiscardStarted = holdResponse()
  const afterDiscardHeld = holdResponse()
  const savedBodies: { expectedRevision: number }[] = []
  server.use(
    http.get(endpoint(target.detailPath), async ({ request }) => {
      const rev = new URL(request.url).searchParams.get('rev')
      if (rev === '1') return HttpResponse.json(initialDetail(target))
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      if (phase === 'conflict') {
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }
      afterDiscardStarted.release()
      await afterDiscardHeld.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
        { status: 409 },
      )
    }),
  )
  const { queryClient, input, router } = show(detailPagePath(target))
  await waitForProjects(queryClient, user.id)
  const initialName = initialDetail(target).name
  expect(await screen.findByRole('heading', { name: initialName, level: 1 })).toBeVisible()
  await input.click(screen.getByRole('link', { name: '편집' }))
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '버릴 이름')
  phase = 'conflict'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  expect(await screen.findByText('최신 저장 버전을 불러오지 못했습니다.')).toBeVisible()
  phase = 'after-discard'
  await input.click(within(alert).getByRole('button', { name: '내 수정 버리기' }))
  await afterDiscardStarted.pending
  const detailKey = catalogDetailQueryKey(
    user.id,
    project.id,
    target.kind === 'TC' ? 'tc' : 'tool',
    detailItemId(target),
  )
  expect(queryClient.getQueryData(detailKey)).toBeUndefined()
  expect(await screen.findByText('불러오는 중')).toBeVisible()
  expect(screen.queryByText(/rev\.1/)).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: initialName, level: 1 })).not.toBeInTheDocument()
  afterDiscardHeld.release()
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  expect(screen.queryByText(/rev\.1/)).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: initialName, level: 1 })).not.toBeInTheDocument()
  expect(queryClient.getQueryData(detailKey)).toBeUndefined()
  expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  expect(new URLSearchParams(router.state.location.searchStr).get('rev')).toBeNull()
})

test.each(staleTargets)(
  '$kind 편집은 최신 버전 읽기 실패 뒤 다시 시도로 읽고 읽는 동안 덮어쓰기를 막는다',
  async (target) => {
    let phase: 'initial' | 'fail' | 'retry' = 'initial'
    let reads = 0
    let putRequests = 0
    const retryStarted = holdResponse()
    const retryHeld = holdResponse()
    server.use(
      http.get(endpoint(target.detailPath), async () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        reads += 1
        if (phase === 'fail') {
          return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
        }
        retryStarted.release()
        await retryHeld.pending
        return HttpResponse.json(latestDetail(target))
      }),
      http.put(endpoint(target.putPath), () => {
        putRequests += 1
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    const fallback = '다른 저장이 먼저 반영되었습니다. 입력한 내용은 그대로 남아 있습니다.'
    const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`

    phase = 'fail'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(reads).toBe(1))
    expect(alert).toHaveTextContent(fallback)
    expect(alert).toHaveAccessibleDescription(fallback)
    expect(alert).toHaveFocus()
    expect(await screen.findByText('최신 저장 버전을 불러오지 못했습니다.')).toBeVisible()
    expect(within(alert).queryByRole('button', { name: '바뀐 내용 보기' })).not.toBeInTheDocument()
    const retry = within(alert).getByRole('button', { name: '다시 시도' })
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    expect(within(alert).getByRole('button', { name: '내 수정 버리기' })).not.toHaveAttribute('aria-disabled')
    await input.click(overwrite)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(putRequests).toBe(1)

    phase = 'retry'
    await input.click(retry)
    await retryStarted.pending
    expect(reads).toBe(2)
    await waitFor(() => expect(retry).toHaveAttribute('aria-disabled', 'true'))
    await input.click(retry)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(reads).toBe(2)
    retryHeld.release()
    await waitFor(() => expect(alert).toHaveTextContent(resolved))
    expect(screen.queryByText('최신 저장 버전을 불러오지 못했습니다.')).not.toBeInTheDocument()
    expect(within(alert).getByRole('button', { name: '바뀐 내용 보기' })).not.toHaveAttribute('aria-disabled')
    expect(overwrite).not.toHaveAttribute('aria-disabled')
  },
)

const refusalCases = staleTargets.flatMap((target) =>
  [
    { status: 403, code: 'FORBIDDEN', message: '이 화면에 접근할 권한이 없습니다.' },
    { status: 404, code: 'NOT_FOUND', message: '프로젝트 또는 항목을 찾을 수 없습니다.' },
  ].map((refusal) => ({ ...target, ...refusal })),
)

test.each(refusalCases)(
  '$kind 편집의 최신 버전 읽기 $status 응답은 권한 안내만 보이고 다시 시도와 덮어쓰기를 막는다',
  async (target) => {
    let phase: 'initial' | 'refused' = 'initial'
    let reads = 0
    let putRequests = 0
    server.use(
      http.get(endpoint(target.detailPath), () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        reads += 1
        return HttpResponse.json<ContractError>(
          { code: target.code, reason: target.code, retryable: false },
          { status: target.status },
        )
      }),
      http.put(endpoint(target.putPath), () => {
        putRequests += 1
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))

    phase = 'refused'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    await waitFor(() => expect(reads).toBe(1))
    expect(await within(alert).findByText(target.message)).toBeVisible()
    expect(within(alert).queryByText('최신 저장 버전을 불러오지 못했습니다.')).not.toBeInTheDocument()
    expect(within(alert).queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
    expect(within(alert).queryByRole('button', { name: '바뀐 내용 보기' })).not.toBeInTheDocument()
    const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
    expect(overwrite).toHaveAttribute('aria-disabled', 'true')
    expect(within(alert).getByRole('button', { name: '내 수정 버리기' })).not.toHaveAttribute('aria-disabled')
    expect(save).toHaveAttribute('aria-disabled', 'true')
    await input.click(overwrite)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(putRequests).toBe(1)
    expect(name).toHaveValue('변경한 이름')
  },
)

test.each(refusalCases)(
  '$kind 편집의 다시 시도가 $status 응답으로 끝나면 초점이 경합 안내로 돌아온다',
  async (target) => {
    let phase: 'initial' | 'fail' | 'retry' = 'initial'
    const savedBodies: { expectedRevision: number }[] = []
    server.use(
      http.get(endpoint(target.detailPath), () => {
        if (phase === 'initial') return HttpResponse.json(initialDetail(target))
        if (phase === 'fail') {
          return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
        }
        return HttpResponse.json<ContractError>(
          { code: target.code, reason: target.code, retryable: false },
          { status: target.status },
        )
      }),
      http.put(endpoint(target.putPath), async ({ request }) => {
        savedBodies.push((await request.json()) as { expectedRevision: number })
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }),
    )
    const { queryClient, input } = show(target.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, '변경한 이름')
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))

    phase = 'fail'
    await input.click(save)
    const alert = await screen.findByRole('alert')
    expect(await screen.findByText('최신 저장 버전을 불러오지 못했습니다.')).toBeVisible()
    const retry = within(alert).getByRole('button', { name: '다시 시도' })
    retry.focus()
    expect(retry).toHaveFocus()
    phase = 'retry'
    await input.click(retry)
    expect(await within(alert).findByText(target.message)).toBeVisible()
    expect(within(alert).queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
    await waitFor(() => expect(alert).toHaveFocus())
    expect(save).toHaveAttribute('aria-disabled', 'true')
    expect(name).toHaveValue('변경한 이름')
    expect(savedBodies.map((body) => body.expectedRevision)).toEqual([1])
  },
)

test.each(staleTargets)('$kind 편집 덮어쓰기의 빈칸 검사는 요청하지 않고 안내와 다른 입력을 남긴다', async (target) => {
  let phase: 'initial' | 'current' = 'initial'
  const savedBodies: Record<string, unknown>[] = []
  server.use(
    http.get(endpoint(target.detailPath), () =>
      HttpResponse.json(phase === 'initial' ? initialDetail(target) : latestDetail(target)),
    ),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as Record<string, unknown>)
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(latestDetail(target))
    }),
  )
  const { queryClient, input } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  if (target.kind === 'TC') {
    await input.clear(screen.getByLabelText('개요'))
    await input.type(screen.getByLabelText('개요'), '고친 개요')
  } else {
    await input.clear(screen.getByLabelText('용도'))
    await input.type(screen.getByLabelText('용도'), '고친 용도')
  }
  phase = 'current'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  await input.clear(name)
  await input.click(overwrite)
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(savedBodies).toHaveLength(1)
  expect(name).toHaveFocus()
  expect(screen.getByText('이름을 입력하세요')).toBeVisible()
  expect(alert).toHaveTextContent(resolved)
  expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()
  expect(overwrite).not.toHaveAttribute('aria-disabled')
  if (target.kind === 'TC') {
    expect(screen.getByLabelText('개요')).toHaveValue('고친 개요')
  } else {
    expect(screen.getByLabelText('용도')).toHaveValue('고친 용도')
  }
})

test.each(staleTargets)('$kind 편집 덮어쓰기가 503이면 안내와 입력을 남기고 다시 누를 수 있다', async (target) => {
  let phase: 'initial' | 'current' = 'initial'
  const savedBodies: Record<string, unknown>[] = []
  server.use(
    http.get(endpoint(target.detailPath), () =>
      HttpResponse.json(phase === 'initial' ? initialDetail(target) : latestDetail(target)),
    ),
    http.put(endpoint(target.putPath), async ({ request }) => {
      savedBodies.push((await request.json()) as Record<string, unknown>)
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      if (savedBodies.length === 2) {
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }
      return HttpResponse.json(latestDetail(target))
    }),
  )
  const { queryClient, input, router } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  phase = 'current'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(await screen.findByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(alert).toHaveTextContent(resolved)
  expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()
  expect(name).toHaveValue('변경한 이름')
  expect(savedBodies[1]).toMatchObject({ expectedRevision: 2, name: '변경한 이름' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(3))
  expect(savedBodies[2]).toMatchObject({ expectedRevision: 2, name: '변경한 이름' })
  await waitFor(() => expect(router.state.location.pathname).toBe(target.listRoute))
})

test('Tool 편집 덮어쓰기의 이름 중복은 이름 칸에 붙이고 안내를 남긴 채 다시 누를 수 있다', async () => {
  let phase: 'initial' | 'current' = 'initial'
  const savedBodies: Record<string, unknown>[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), () =>
      HttpResponse.json(phase === 'initial' ? toolDetailOutput : conflictToolDetail),
    ),
    http.put(endpoint(`/projects/${project.id}/tools/${tool.id}`), async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>
      savedBodies.push(body)
      if (savedBodies.length === 1) {
        return HttpResponse.json<ContractError>(
          { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
          { status: 409 },
        )
      }
      if (body.name === '이미 있는 이름') {
        return HttpResponse.json<ContractError>(
          { code: 'TOOL_NAME_TAKEN', reason: 'Tool name taken', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(conflictToolDetail)
    }),
  )
  const { queryClient, input, router } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '이미 있는 이름')
  phase = 'current'
  await input.click(screen.getByRole('button', { name: '저장' }))
  const alert = await screen.findByRole('alert')
  const resolved = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
  await waitFor(() => expect(alert).toHaveTextContent(resolved))
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  await waitFor(() => expect(overwrite).not.toHaveAttribute('aria-disabled'))

  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(2))
  expect(await screen.findByText('이 프로젝트에 같은 이름의 Tool 정의가 있습니다.')).toBeVisible()
  expect(name).toHaveAttribute('aria-invalid', 'true')
  expect(name).toHaveAttribute('aria-describedby', 'tool-name-error')
  await waitFor(() => expect(name).toHaveFocus())
  expect(alert).toHaveTextContent(resolved)
  expect(screen.getByText('저장 버전 충돌을 해결하세요.')).toBeVisible()
  expect(screen.queryByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).not.toBeInTheDocument()
  expect(overwrite).not.toHaveAttribute('aria-disabled')

  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(3))
  expect(savedBodies[2]).toMatchObject({ expectedRevision: 2, name: '이미 있는 이름' })
  await input.clear(name)
  await input.type(name, '고친 이름')
  await input.click(overwrite)
  await waitFor(() => expect(savedBodies).toHaveLength(4))
  expect(savedBodies[3]).toMatchObject({ expectedRevision: 2, name: '고친 이름' })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
})

test('TC 편집은 연 시점 리비전과 기준 표시로 저장한다', async () => {
  let revision = 1
  let listRequests = 0
  let detailRequests = 0
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => {
      listRequests += 1
      return HttpResponse.json([revision === 1 ? item : { ...item, revision: 2, name: rev2Case.name }])
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => {
      detailRequests += 1
      return HttpResponse.json(revision === 1 ? caseOutput : rev2Case)
    }),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(rev2Case)
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  expect(screen.getByText('기준 rev.1')).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  revision = 2
  refocus()
  await waitFor(() => expect(detailRequests).toBe(2))
  await waitFor(() =>
    expect(queryClient.getQueryData<CaseDetail>(['test-case', user.id, project.id, item.id])?.revision).toBe(2),
  )
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByText('기준 rev.1')).toBeVisible()
  expect(listRequests).toBe(0)
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ expectedRevision: 1, name: '변경한 이름' })
})

test('TC 편집 중 상세 일반 재조회 실패는 입력을 유지하고 취소하면 목록을 다시 읽는다', async () => {
  let failure = false
  let listFailure = false
  let detailRequests = 0
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => {
      if (!listFailure) return HttpResponse.json([item])
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async () => {
      detailRequests += 1
      if (!failure) return HttpResponse.json(caseOutput)
      await held.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  failure = true
  refocus()
  await waitFor(() => expect(detailRequests).toBe(2))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  held.release()
  await waitFor(() =>
    expect(queryClient.getQueryState(['test-case', user.id, project.id, item.id])?.status).toBe('error'),
  )
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  listFailure = true
  await input.click(screen.getByRole('button', { name: '취소' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
  expect(await screen.findByRole('alert')).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(screen.queryByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).not.toBeInTheDocument()
})

test('TC 상세 재조회가 접근 거절이면 편집 폼을 숨기고 목록과 같은 오류를 보여 준다', async () => {
  let forbidden = false
  let detailRequests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => {
      detailRequests += 1
      if (!forbidden) return HttpResponse.json(caseOutput)
      return HttpResponse.json<ContractError>(
        { code: 'FORBIDDEN', reason: 'Forbidden', retryable: false },
        { status: 403 },
      )
    }),
  )
  const { queryClient } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  forbidden = true
  refocus()
  await waitFor(() => expect(detailRequests).toBe(2))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('접근 권한이 없습니다.')
  expect(alert).toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  expect(screen.queryByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).not.toBeInTheDocument()
  expect(screen.queryByLabelText('이름')).not.toBeInTheDocument()
})

test('Tool의 네 칸이 비면 문구 네 개와 첫 오류 초점을 보이고 요청하지 않으며 고친 칸의 오류만 지운다', async () => {
  const { queryClient, input } = show(`/tools/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByLabelText('이름')
  expect(screen.getByRole('heading', { name: '새 Tool', level: 1 })).toBeVisible()
  const requests: string[] = []
  server.use(
    http.post(endpoint(`/projects/${project.id}/tools`), () => {
      requests.push('create')
      return HttpResponse.json({}, { status: 201 })
    }),
  )
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByText('이름을 입력하세요')).toBeVisible()
  expect(screen.getByText('용도를 입력하세요')).toBeVisible()
  expect(screen.getByText('브라우저가 필요한지 선택하세요')).toBeVisible()
  expect(screen.getByText('사용법을 입력하세요')).toBeVisible()
  expect(screen.getByLabelText('이름')).toHaveFocus()
  expect(screen.getByLabelText('이름')).toHaveAttribute('aria-invalid', 'true')
  expect(screen.getByLabelText('이름')).toHaveAttribute('aria-describedby', 'tool-name-error')
  expect(screen.getByText('이름을 입력하세요')).toHaveAttribute('id', 'tool-name-error')
  expect(screen.getByLabelText('용도')).toHaveAttribute('aria-describedby', 'tool-purpose-error')
  expect(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' })).toHaveAttribute(
    'aria-describedby',
    'tool-browser-error',
  )
  expect(screen.getByLabelText('사용법')).toHaveAttribute('aria-describedby', 'tool-body-error')
  expect(requests).toEqual([])

  await input.type(screen.getByLabelText('이름'), '이름')
  expect(screen.queryByText('이름을 입력하세요')).not.toBeInTheDocument()
  expect(screen.getByText('용도를 입력하세요')).toBeVisible()
  expect(screen.getByText('브라우저가 필요한지 선택하세요')).toBeVisible()
  expect(screen.getByText('사용법을 입력하세요')).toBeVisible()
})

test('Tool에서 사용법만 공백이면 사용법에 초점을 두고 요청하지 않는다', async () => {
  const requests: string[] = []
  server.use(
    http.post(endpoint(`/projects/${project.id}/tools`), () => {
      requests.push('create')
      return HttpResponse.json({}, { status: 201 })
    }),
  )
  const { queryClient, input } = show(`/tools/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 Tool', level: 1 })
  await input.type(screen.getByLabelText('이름'), '이름')
  await input.type(screen.getByLabelText('용도'), '용도')
  await input.click(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }))
  await input.click(await screen.findByRole('option', { name: '불필요' }))
  await input.type(screen.getByLabelText('사용법'), '   ')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByText('사용법을 입력하세요')).toBeVisible()
  expect(screen.getByLabelText('사용법')).toHaveFocus()
  expect(screen.queryByText('이름을 입력하세요')).not.toBeInTheDocument()
  expect(requests).toEqual([])
})

test('사용법이 빈 기존 Tool을 열어 채운 뒤 저장하면 요청을 한 번만 보낸다', async () => {
  const emptyBodyTool: ToolListItem = { ...tool, bodyMarkdown: '' }
  let requests = 0
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${emptyBodyTool.id}`), () =>
      HttpResponse.json(asToolDetail(emptyBodyTool)),
    ),
    http.put(endpoint(`/projects/${project.id}/tools/${emptyBodyTool.id}`), async ({ request }) => {
      requests += 1
      saved = await request.json()
      return HttpResponse.json({ ...asToolDetail(emptyBodyTool), bodyMarkdown: '채운 사용법', revision: 2 })
    }),
  )
  const { queryClient, input, router } = show(`/tools/${emptyBodyTool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${emptyBodyTool.name} 편집`, level: 1 })).toBeVisible()
  expect(screen.getByLabelText('사용법')).toHaveValue('')
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '이름만 고침')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByText('사용법을 입력하세요')).toBeVisible()
  expect(screen.getByLabelText('사용법')).toHaveFocus()
  expect(requests).toBe(0)
  await input.type(screen.getByLabelText('사용법'), '채운 사용법')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(requests).toBe(1))
  expect(saved).toMatchObject({ bodyMarkdown: '채운 사용법', expectedRevision: 1 })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
})

test('Tool 이름이 겹치면 이름 칸 아래에 오류를 보이고 입력을 남긴 채 이름에 초점을 둔다', async () => {
  server.use(
    http.post(endpoint(`/projects/${project.id}/tools`), () =>
      HttpResponse.json<ContractError>({ code: 'TOOL_NAME_TAKEN', reason: 'Taken', retryable: false }, { status: 409 }),
    ),
  )
  const { queryClient, input } = show(`/tools/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 Tool', level: 1 })
  await input.type(screen.getByLabelText('이름'), '주문 확인')
  await input.type(screen.getByLabelText('용도'), '용도')
  await input.click(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }))
  await input.click(await screen.findByRole('option', { name: '필요' }))
  await input.type(screen.getByLabelText('사용법'), '사용법')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  const name = screen.getByLabelText('이름')
  expect(await screen.findByText('이 프로젝트에 같은 이름의 Tool 정의가 있습니다.')).toBeVisible()
  expect(name).toHaveValue('주문 확인')
  expect(name).toHaveAttribute('aria-invalid', 'true')
  expect(name).toHaveAttribute('aria-describedby', 'tool-name-error')
  expect(name).toHaveFocus()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  await input.type(name, ' 2')
  expect(screen.queryByText('이 프로젝트에 같은 이름의 Tool 정의가 있습니다.')).not.toBeInTheDocument()
  expect(name).not.toHaveAttribute('aria-invalid')
  expect(name).toHaveValue('주문 확인 2')
})

test('저장 응답을 붙잡은 동안 다른 화면으로 가면 응답 뒤에도 그 화면에 머물고 목록은 무효화한다', async () => {
  const held = holdResponse()
  const put = holdResponse()
  let sawRequest = false
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([item])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async () => {
      sawRequest = true
      put.release()
      await held.pending
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await input.click(await screen.findByRole('link', { name: item.name }))
  expect(await screen.findByRole('heading', { name: item.name, level: 1 })).toBeVisible()
  await input.click(screen.getByRole('link', { name: '편집' }))
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(screen.getByRole('button', { name: '저장' }))
  await put.pending
  expect(sawRequest).toBe(true)
  const nav = screen.getByRole('navigation', { name: '사이드바' })
  await input.click(within(nav).getByRole('link', { name: '받은 일' }))
  expect(await screen.findByRole('heading', { name: '받은 일', level: 1 })).toBeVisible()
  held.release()
  await waitFor(() =>
    expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.isInvalidated).toBe(true),
  )
  expect(router.state.location.pathname).toBe('/inbox')
  expect(screen.getByRole('heading', { name: '받은 일', level: 1 })).toBeVisible()
})

test.each([
  {
    label: 'Tool',
    path: `/tools/${tool.id}/edit?project=QB`,
    title: `${tool.name} 편집`,
    handlers: [
      http.get(endpoint(`/projects/${projectB.id}/tools/${tool.id}`), () => HttpResponse.json(toolDetailOutput)),
    ],
  },
  {
    label: 'TC',
    path: `/tcs/${item.id}/edit?project=QB`,
    title: `${item.key} ${item.name} 편집`,
    handlers: [
      http.get(endpoint(`/projects/${projectB.id}/tools`), () => HttpResponse.json([])),
      http.get(endpoint(`/projects/${projectB.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    ],
  },
])('$label 편집 주소를 새로 그려도 같은 항목과 프로젝트가 열린다', async ({ path, title, handlers }) => {
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])),
    ...handlers,
  )
  const first = show(path)
  await waitForProjects(first.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: title, level: 1 })).toBeVisible()
  expect(screen.getByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  expect(screen.getByLabelText('이름')).toBeVisible()
  first.view.unmount()
  cleanup()

  localStorage.setItem(`qarness-web:project:${user.id}`, project.id)
  const second = show(path)
  await waitForProjects(second.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: title, level: 1 })).toBeVisible()
  expect(screen.getByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  expect(screen.getByLabelText('이름')).toBeVisible()
})

test('저장 중에는 같은 순간 두 번 눌러도 요청이 하나이고 버튼 초점을 유지한다', async () => {
  const held = holdResponse()
  const started = holdResponse()
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async () => {
      requests += 1
      held.release()
      await started.pending
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  const { queryClient, router } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  save.focus()
  const form = save.closest('form')
  expect(form).not.toBeNull()
  act(() => {
    form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
  await held.pending
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(save).toHaveFocus()
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20))
  })
  expect(requests).toBe(1)
  started.release()
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('편집 화면에서 다른 프로젝트를 고르면 그 프로젝트의 목록으로 가고 같은 프로젝트는 그대로 남는다', async () => {
  const requested: string[] = []
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), () => HttpResponse.json(toolDetailOutput)),
    http.get(endpoint(`/projects/${projectB.id}/tools`), () => {
      requested.push('B tools')
      return HttpResponse.json([])
    }),
  )
  const { queryClient, input, router } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  await input.click(screen.getByRole('button', { name: `${project.name} · 프로젝트 선택` }))
  const menu = await screen.findByRole('menu')
  await input.click(within(menu).getByRole('menuitemradio', { name: project.name }))
  expect(router.state.location.pathname).toBe(`/tools/${tool.id}/edit`)
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
  expect(screen.getByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()

  await input.click(screen.getByRole('button', { name: `${project.name} · 프로젝트 선택` }))
  const nextMenu = await screen.findByRole('menu')
  await input.click(within(nextMenu).getByRole('menuitemradio', { name: projectB.name }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(projectB.key)
  expect(await screen.findByRole('heading', { name: '등록된 Tool이 없습니다', level: 2 })).toBeVisible()
  expect(requested).toEqual(['B tools'])
})

test.each([
  { kind: 'tool', path: '/tools/new' },
  { kind: 'tc', path: '/tcs/new' },
  { kind: 'tool', path: `/tools/${tool.id}/edit` },
  { kind: 'tc', path: `/tcs/${item.id}/edit` },
])('$path 주소의 프로젝트에 접근할 수 없으면 목록과 같은 프로젝트 없음 안내를 보인다', async ({ path }) => {
  const { queryClient } = show(`${path}?project=NOACCESS`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
  expect(screen.getByText('사이드바에서 다른 프로젝트를 선택하세요.')).toBeVisible()
  expect(screen.queryByLabelText('이름')).not.toBeInTheDocument()
})

test('편집 첫 읽기는 불러오는 중만 보이고 실패하면 다시 시도로 폼을 연다', async () => {
  const requested = holdResponse()
  const held = holdResponse()
  let succeed = false
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), async () => {
      requested.release()
      if (succeed) return HttpResponse.json(toolDetailOutput)
      await held.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await requested.pending
  const status = await screen.findByRole('status')
  expect(status).toHaveTextContent('불러오는 중')
  expect(screen.queryByText('목록이 표시될 때까지 잠시 기다려 주세요.')).not.toBeInTheDocument()
  held.release()
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('불러오지 못했습니다.')
  expect(screen.queryByText('목록을 불러오지 못했습니다.')).not.toBeInTheDocument()
  succeed = true
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  expect(screen.getByLabelText('이름')).toHaveValue(tool.name)
})

test('Tool 편집은 불러오는 중을 보이고 없는 항목은 안내를 보인다', async () => {
  const started = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), async () => {
      started.release()
      await held.pending
      return HttpResponse.json(toolDetailOutput)
    }),
  )
  const first = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(first.queryClient, user.id)
  await started.pending
  expect(await screen.findByRole('status')).toHaveTextContent('불러오는 중')
  expect(screen.queryByText('프로젝트 또는 항목을 찾을 수 없습니다.')).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  first.view.unmount()
  cleanup()

  const missingId = 'ffffffff-ffff-4fff-8fff-ffffffffffff'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${missingId}`), () =>
      HttpResponse.json<ContractError>({ code: 'NOT_FOUND', reason: 'Not found', retryable: false }, { status: 404 }),
    ),
  )
  const second = show(`/tools/${missingId}/edit?project=${project.key}`)
  await waitForProjects(second.queryClient, user.id)
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('프로젝트 또는 항목을 찾을 수 없습니다.')
  expect(alert).toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  expect(screen.queryByLabelText('이름')).not.toBeInTheDocument()
})

test('재조회가 503 뒤 새 리비전으로 성공해도 입력과 기준 리비전을 유지하고 그 기준으로 저장한다', async () => {
  let detailRequests = 0
  let phase: 'rev1' | 'unavailable' | 'rev2' = 'rev1'
  const started = holdResponse()
  const held = holdResponse()
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), async () => {
      detailRequests += 1
      if (phase === 'unavailable') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      if (phase === 'rev2') {
        started.release()
        await held.pending
      }
      return HttpResponse.json(phase === 'rev1' ? toolDetailOutput : rev2ToolDetail)
    }),
    http.put(endpoint(`/projects/${project.id}/tools/${tool.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(rev2ToolDetail)
    }),
  )
  const { queryClient, input, router } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')

  phase = 'unavailable'
  visibilityRefetch()
  await waitFor(() => expect(detailRequests).toBe(2))
  await waitFor(() => expect(queryClient.getQueryState(['tool', user.id, project.id, tool.id])?.status).toBe('error'))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByText('기준 rev.1')).toBeVisible()
  expect(screen.getByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()

  phase = 'rev2'
  visibilityRefetch()
  await started.pending
  await waitFor(() => expect(detailRequests).toBe(3))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByText('기준 rev.1')).toBeVisible()
  expect(screen.getByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  held.release()
  await waitFor(() =>
    expect(queryClient.getQueryData<ToolDetail>(['tool', user.id, project.id, tool.id])?.revision).toBe(2),
  )
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByText('기준 rev.1')).toBeVisible()

  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ expectedRevision: 1, name: '변경한 이름' })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
})

test('TC 폼이 참조 Tool 목록을 처음 읽지 못하면 참조 Tool 자리에 오류와 다시 시도를 보이고 저장을 막는다', async () => {
  let phase: 'initial' | 'retry-fail' | 'success' = 'initial'
  const started = holdResponse()
  const held = holdResponse()
  let savedCase: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), async () => {
      if (phase === 'initial') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      if (phase === 'retry-fail') {
        started.release()
        await held.pending
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }
      return HttpResponse.json([tool])
    }),
    http.post(endpoint(`/projects/${project.id}/test-cases`), async ({ request }) => {
      savedCase = await request.json()
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await input.type(screen.getByLabelText('이름'), '새 검사')
  await input.type(screen.getByLabelText('제목'), '단계 제목')
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  expect(screen.getByRole('button', { name: '만들기' })).toHaveAttribute('aria-disabled', 'true')
  expect(screen.queryByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).not.toBeInTheDocument()

  const area = screen.getByText('참조 Tool').closest('fieldset')
  expect(area).not.toBeNull()
  phase = 'retry-fail'
  const retry = screen.getByRole('button', { name: '다시 시도' })
  retry.focus()
  await input.keyboard('{Enter}')
  await started.pending
  expect(area).toHaveFocus()
  expect(screen.getByRole('status')).toHaveTextContent('불러오는 중')
  expect(screen.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  expect(area).toHaveFocus()
  expect(document.activeElement).not.toBe(document.body)

  phase = 'success'
  const retryAgain = screen.getByRole('button', { name: '다시 시도' })
  retryAgain.focus()
  await input.keyboard('{Enter}')
  expect(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' })).toBeVisible()
  expect(area).toHaveFocus()
  expect(document.activeElement).not.toBe(document.body)
  expect(screen.getByLabelText('이름')).toHaveValue('새 검사')
  expect(screen.getByLabelText('제목')).toHaveValue('단계 제목')
  expect(screen.getByRole('button', { name: '만들기' })).not.toHaveAttribute('aria-disabled')
  await input.click(screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const option = await screen.findByRole('option', { name: new RegExp(tool.name) })
  await input.click(option)
  expect(option).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(savedCase).toBeDefined())
  expect(savedCase).toMatchObject({ name: '새 검사', steps: [{ title: '단계 제목' }], toolIds: [tool.id] })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('TC 폼 참조 Tool 다시 시도가 빈 목록으로 성공하면 영역이 사라지고 초점이 폼 안에 남는다', async () => {
  let phase: 'fail' | 'empty' | 'other-empty' = 'fail'
  const started = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), async () => {
      if (phase === 'fail') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      if (phase === 'other-empty') {
        started.release()
        await held.pending
      }
      return HttpResponse.json([])
    }),
  )
  const first = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(first.queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  phase = 'empty'
  const retry = screen.getByRole('button', { name: '다시 시도' })
  retry.focus()
  await first.input.keyboard('{Enter}')
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  const form = screen.getByRole('button', { name: '만들기' }).closest('form')
  expect(form).not.toBeNull()
  expect(screen.getByLabelText('이름')).toHaveFocus()
  expect(form?.contains(document.activeElement)).toBe(true)
  first.view.unmount()
  cleanup()

  phase = 'fail'
  const second = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(second.queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  phase = 'other-empty'
  const retryAgain = screen.getByRole('button', { name: '다시 시도' })
  retryAgain.focus()
  await second.input.keyboard('{Enter}')
  await started.pending
  await second.input.click(screen.getByRole('button', { name: '개요 (선택)' }))
  const outline = screen.getByLabelText('개요')
  await second.input.click(outline)
  await second.input.type(outline, '작성 중')
  held.release()
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  expect(outline).toHaveFocus()
  expect(outline).toHaveValue('작성 중')
})

test('첫 조회 실패 뒤 다시 시도가 빈 목록이면 지워진 카드의 초점을 이름 입력으로 옮긴다', async () => {
  let calls = 0
  const started = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), async () => {
      calls += 1
      if (calls === 1) return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      started.release()
      await held.pending
      return HttpResponse.json([])
    }),
  )
  const { queryClient, input } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  const retry = screen.getByRole('button', { name: '다시 시도' })
  retry.focus()
  await input.keyboard('{Enter}')
  await started.pending
  const area = screen.getByText('참조 Tool').closest('fieldset')
  if (!area) throw new Error('참조 Tool 영역을 찾지 못했습니다.')
  expect(area).toHaveFocus()
  const restore = captureFocusoutOnRemoval()
  act(() => {
    queryClient.setQueryData(tools(user.id, project.id).queryKey, [])
  })
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  restore()
  held.release()
  await waitFor(() => expect(queryClient.getQueryState(tools(user.id, project.id).queryKey)?.status).toBe('success'))
  expect(screen.getByLabelText('이름')).toHaveFocus()
})

test('TC 폼은 참조 Tool 목록을 한 번 읽었으면 뒤의 재조회 실패에도 저장을 막지 않는다', async () => {
  let phase: 'ok' | 'fail' = 'ok'
  let savedCase: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      if (phase === 'fail') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json([tool])
    }),
    http.post(endpoint(`/projects/${project.id}/test-cases`), async ({ request }) => {
      savedCase = await request.json()
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  expect(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' })).toBeVisible()
  phase = 'fail'
  visibilityRefetch()
  await waitFor(() => expect(queryClient.getQueryState(tools(user.id, project.id).queryKey)?.status).toBe('error'))
  expect(screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' })).toBeVisible()
  expect(screen.queryByText('불러오지 못했습니다.')).not.toBeInTheDocument()
  const save = screen.getByRole('button', { name: '만들기' })
  expect(save).not.toHaveAttribute('aria-disabled')
  await input.click(screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const option = await screen.findByRole('option', { name: new RegExp(tool.name) })
  await input.click(option)
  expect(option).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await input.type(screen.getByLabelText('이름'), '새 검사')
  await input.type(screen.getByLabelText('제목'), '단계 제목')
  await input.click(save)
  await waitFor(() => expect(savedCase).toBeDefined())
  expect(savedCase).toMatchObject({ name: '새 검사', steps: [{ title: '단계 제목' }], toolIds: [tool.id] })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('이름으로 찾아 마우스와 키보드로 각각 참조 Tool을 더하고 저장하면 그 ID들이 요청에 있다', async () => {
  const orderTool: ToolListItem = {
    ...tool,
    id: '33333333-3333-4333-8333-333333333333',
    key: 'QA-003',
    name: '주문 API 응답 확인',
  }
  const paymentTool: ToolListItem = {
    ...tool,
    id: '44444444-4444-4444-8444-444444444444',
    key: 'QA-004',
    name: '결제 확인',
  }
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([orderTool, paymentTool])),
    http.post(endpoint(`/projects/${project.id}/test-cases`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  await input.type(screen.getByLabelText('이름'), '도구 검사')
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '첫 단계')

  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  expect(search).toHaveFocus()
  expect(search).toHaveValue('')
  await input.type(search, ' api ')
  const orderOption = await screen.findByRole('option', { name: new RegExp(orderTool.name) })
  expect(screen.getAllByRole('option')).toHaveLength(1)
  await input.click(orderOption)
  expect(orderOption).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${orderTool.name} 빼기` })).toBeVisible()
  expect(search).toHaveFocus()
  expect(search).toHaveValue(' api ')
  expect(search).toHaveAttribute('aria-activedescendant', orderOption.id)

  await input.clear(search)
  await input.type(search, '결제')
  const paymentOption = await screen.findByRole('option', { name: new RegExp(paymentTool.name) })
  expect(screen.getAllByRole('option')).toHaveLength(1)
  expect(search).toHaveAttribute('aria-activedescendant', paymentOption.id)
  await input.keyboard('{Enter}')
  expect(paymentOption).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${paymentTool.name} 빼기` })).toBeVisible()
  expect(search).toHaveFocus()

  await input.keyboard('{Escape}')
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([orderTool.id, paymentTool.id])
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('저장된 TC에서 참조 Tool 칩을 빼고 저장하면 남은 ID만 요청에 있다', async () => {
  const otherTool: ToolListItem = {
    ...tool,
    id: '55555555-5555-4555-8555-555555555555',
    key: 'QA-005',
    name: '결제 확인',
  }
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool, otherTool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [tool.id, otherTool.id] }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [tool.id] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const secondChip = await screen.findByRole('button', { name: `${otherTool.name} 빼기` })
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  await input.click(secondChip)
  expect(screen.queryByRole('button', { name: `${otherTool.name} 빼기` })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' })).toHaveFocus()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([tool.id])
})

test('같은 Tool을 여러 번 골라도 칩이 하나이고 저장 요청에 ID가 겹치지 않는다', async () => {
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [tool.id] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const option = await screen.findByRole('option', { name: new RegExp(tool.name) })
  await input.keyboard('{Enter}')
  expect(option).toHaveAttribute('aria-selected', 'true')
  expect(screen.getAllByRole('button', { name: `${tool.name} 빼기` })).toHaveLength(1)
  await input.keyboard('{Enter}')
  expect(option).toHaveAttribute('aria-selected', 'false')
  expect(screen.queryByRole('button', { name: `${tool.name} 빼기` })).not.toBeInTheDocument()
  await input.keyboard('{Enter}')
  expect(option).toHaveAttribute('aria-selected', 'true')
  expect(screen.getAllByRole('button', { name: `${tool.name} 빼기` })).toHaveLength(1)
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([tool.id])
})

test('참조 Tool 검색 칸의 Enter와 저장 단축키로 저장 요청이 나가지 않는다', async () => {
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => {
      requests += 1
      return HttpResponse.json(caseOutput)
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  await input.type(search, '로그인')
  expect(fireEvent.keyDown(search, { key: 'Enter', ctrlKey: true })).toBe(false)
  expect(fireEvent.keyDown(search, { key: 'Enter', metaKey: true })).toBe(false)
  expect(fireEvent.keyDown(search, { key: 'Enter' })).toBe(false)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await input.keyboard('{Meta>}{Enter}{/Meta}')
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(requests).toBe(0)
  expect(await screen.findByRole('option', { name: new RegExp(tool.name) })).toHaveAttribute('aria-selected', 'true')
})

test('참조 Tool 목록에 없는 저장 ID는 칩에 그대로 보이고 저장 요청에서 사라지지 않는다', async () => {
  const unknownId = '99999999-9999-4999-8999-999999999999'
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [tool.id, unknownId] }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [tool.id, unknownId] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(await screen.findByRole('button', { name: `${unknownId} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([tool.id, unknownId])
})

test('참조 Tool 검색과 방향키는 목록을 따르고 Esc·바깥 클릭의 초점 규칙을 지킨다', async () => {
  const orderTool: ToolListItem = {
    ...tool,
    id: '66666666-6666-4666-8666-666666666666',
    key: 'QA-006',
    name: '주문 확인',
    purpose: '주문을 확인한다\n두 번째 줄',
  }
  const cancelTool: ToolListItem = {
    ...tool,
    id: '77777777-7777-4777-8777-777777777777',
    key: 'QA-007',
    name: '주문 취소',
    purpose: '주문을 취소한다',
  }
  const paymentTool: ToolListItem = {
    ...tool,
    id: '88888888-8888-4888-8888-888888888888',
    key: 'QA-008',
    name: '결제 확인',
    purpose: '결제 결과를 확인한다',
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([orderTool, cancelTool, paymentTool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const trigger = await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' })
  await input.click(trigger)
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  expect(search).toHaveFocus()
  expect(search).toHaveValue('')
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  expect(listbox).toHaveAttribute('aria-multiselectable', 'true')
  expect(within(listbox).getAllByRole('option')).toHaveLength(3)
  const orderOption = within(listbox).getByRole('option', { name: new RegExp(orderTool.name) })
  const cancelOption = within(listbox).getByRole('option', { name: new RegExp(cancelTool.name) })
  expect(orderOption).toHaveAttribute('aria-selected', 'false')
  expect(orderOption).toHaveTextContent('주문을 확인한다')
  expect(orderOption).not.toHaveTextContent('두 번째 줄')
  expect(search).toHaveAttribute('aria-activedescendant', orderOption.id)

  await input.type(search, '주')
  expect(within(listbox).getAllByRole('option')).toHaveLength(2)
  listbox.scrollTop = 0
  const listRect = vi.spyOn(listbox, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 100,
    top: 100,
    left: 0,
    right: 200,
    bottom: 300,
    width: 200,
    height: 200,
    toJSON: () => ({}),
  })
  const optionRect = vi.spyOn(cancelOption, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 350,
    top: 350,
    left: 0,
    right: 200,
    bottom: 390,
    width: 200,
    height: 40,
    toJSON: () => ({}),
  })
  await input.keyboard('{ArrowDown}')
  expect(search).toHaveAttribute('aria-activedescendant', cancelOption.id)
  expect(listbox.scrollTop).toBe(90)
  listRect.mockRestore()
  optionRect.mockRestore()
  await input.type(search, '문')
  expect(search).toHaveAttribute('aria-activedescendant', orderOption.id)

  await input.keyboard('{Enter}')
  expect(orderOption).toHaveAttribute('aria-selected', 'true')
  expect(search).toHaveAttribute('aria-activedescendant', orderOption.id)
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(1)
  await input.keyboard('{ArrowDown}')
  await input.keyboard('{Enter}')
  expect(cancelOption).toHaveAttribute('aria-selected', 'true')
  expect(search).toHaveAttribute('aria-activedescendant', cancelOption.id)
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(2)

  await input.clear(search)
  await input.type(search, '주문 ')
  expect(search).toHaveValue('주문 ')
  expect(within(listbox).getAllByRole('option')).toHaveLength(2)
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(2)

  await input.clear(search)
  await input.type(search, '없는 이름')
  expect(screen.getByText('이름이 맞는 Tool이 없습니다.')).toBeVisible()
  expect(within(listbox).queryAllByRole('option')).toHaveLength(0)
  expect(search).not.toHaveAttribute('aria-activedescendant')

  fireEvent.change(search, { target: { value: '결' } })
  const paymentOption = within(listbox).getByRole('option', { name: new RegExp(paymentTool.name) })
  expect(paymentOption).toBeVisible()
  fireEvent.keyDown(search, { key: 'Enter', isComposing: true })
  expect(paymentOption).toHaveAttribute('aria-selected', 'false')
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(2)
  fireEvent.keyDown(search, { key: 'Enter', keyCode: 229 })
  expect(paymentOption).toHaveAttribute('aria-selected', 'false')
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(2)

  await input.keyboard('{Escape}')
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  expect(trigger).toHaveFocus()
  await input.click(trigger)
  expect(screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })).toHaveFocus()
  const outside = screen.getByRole('button', { name: '개요 (선택)' })
  await input.click(outside)
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  expect(outside).toHaveFocus()
})

test('검색어가 바뀌면 같은 첫 항목을 가리켜도 목록 안에서 보이게 스크롤한다', async () => {
  const loginTool: ToolListItem = {
    ...tool,
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1',
    key: 'QA-010',
    name: '로그인 확인',
  }
  const logoutTool: ToolListItem = {
    ...tool,
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2',
    key: 'QA-011',
    name: '로그아웃 확인',
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([loginTool, logoutTool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  const loginOption = within(listbox).getByRole('option', { name: new RegExp(loginTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', loginOption.id)
  listbox.scrollTop = 100
  const listRect = vi.spyOn(listbox, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 100,
    top: 100,
    left: 0,
    right: 200,
    bottom: 300,
    width: 200,
    height: 200,
    toJSON: () => ({}),
  })
  const optionRect = vi.spyOn(loginOption, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 350,
    top: 350,
    left: 0,
    right: 200,
    bottom: 390,
    width: 200,
    height: 40,
    toJSON: () => ({}),
  })
  const scroll = vi.spyOn(Element.prototype, 'scrollIntoView')

  await input.type(search, '로')
  expect(within(listbox).getAllByRole('option')).toHaveLength(2)
  expect(search).toHaveAttribute('aria-activedescendant', loginOption.id)
  expect(listbox.scrollTop).toBe(190)
  expect(scroll).not.toHaveBeenCalled()
  scroll.mockRestore()
  listRect.mockRestore()
  optionRect.mockRestore()
})

test('목록보다 키가 큰 항목은 검색해도 위쪽에 맞추고 유지한다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  const option = within(listbox).getByRole('option', { name: new RegExp(tool.name) })
  let scrollTop = 0
  Object.defineProperty(listbox, 'scrollTop', {
    configurable: true,
    get: () => scrollTop,
    set: (value: number) => {
      scrollTop = value
    },
  })
  const listRect = vi.spyOn(listbox, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 100,
    top: 100,
    left: 0,
    right: 200,
    bottom: 200,
    width: 200,
    height: 100,
    toJSON: () => ({}),
  })
  const optionRect = vi.spyOn(option, 'getBoundingClientRect').mockImplementation(() => ({
    x: 0,
    y: 130 - scrollTop,
    top: 130 - scrollTop,
    left: 0,
    right: 200,
    bottom: 290 - scrollTop,
    width: 200,
    height: 160,
    toJSON: () => ({}),
  }))

  await input.type(search, ' ')
  expect(scrollTop).toBe(30)
  await input.type(search, '  ')
  expect(scrollTop).toBe(30)
  await input.type(search, '   ')
  expect(scrollTop).toBe(30)
  listRect.mockRestore()
  optionRect.mockRestore()
})

test('목록을 다시 읽어 순서와 이름이 바뀌어도 가리킨 Tool을 유지하고 없어지면 첫 항목을 가리킨다', async () => {
  const firstTool: ToolListItem = {
    ...tool,
    id: 'cccccccc-cccc-4ccc-8ccc-ccccccccccc1',
    key: 'QA-012',
    name: '첫 도구',
  }
  const secondTool: ToolListItem = {
    ...tool,
    id: 'cccccccc-cccc-4ccc-8ccc-ccccccccccc2',
    key: 'QA-013',
    name: '둘째 도구',
  }
  const thirdTool: ToolListItem = {
    ...tool,
    id: 'cccccccc-cccc-4ccc-8ccc-ccccccccccc3',
    key: 'QA-014',
    name: '셋째 도구',
  }
  let phase: 'initial' | 'reordered' | 'removed' = 'initial'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      if (phase === 'initial') return HttpResponse.json([firstTool, secondTool, thirdTool])
      if (phase === 'reordered') {
        return HttpResponse.json([{ ...secondTool, name: '둘째 도구 고침' }, thirdTool, firstTool])
      }
      return HttpResponse.json([thirdTool, firstTool])
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  const secondOption = within(listbox).getByRole('option', { name: new RegExp(secondTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', within(listbox).getByRole('option', { name: /첫 도구/ }).id)
  await input.keyboard('{ArrowDown}')
  expect(search).toHaveAttribute('aria-activedescendant', secondOption.id)

  phase = 'reordered'
  visibilityRefetch()
  const renamed = await within(listbox).findByRole('option', { name: /둘째 도구 고침/ })
  expect(search).toHaveAttribute('aria-activedescendant', renamed.id)
  expect(within(listbox).getAllByRole('option')[0]).toHaveAccessibleName(/둘째 도구 고침/)

  phase = 'removed'
  visibilityRefetch()
  await waitFor(() => expect(within(listbox).queryByRole('option', { name: /둘째 도구 고침/ })).not.toBeInTheDocument())
  const firstRemaining = within(listbox).getByRole('option', { name: new RegExp(thirdTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', firstRemaining.id)
})

test('다시 읽은 Tool 목록이 비어도 고른 ID가 있으면 카드와 칩을 보이고 뺄 수 있다', async () => {
  const savedId = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd1'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [savedId] }),
    ),
  )
  const { queryClient } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const chip = await screen.findByRole('button', { name: `${savedId} 빼기` })
  expect(chip).toBeVisible()
  expect(screen.getByText('참조 Tool')).toBeVisible()
  expect(screen.getByText(savedId)).toBeVisible()

  chip.focus()
  const restore = captureFocusoutOnRemoval()
  act(() => {
    fireEvent.click(chip)
  })
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  restore()
  expect(screen.queryByRole('button', { name: `${savedId} 빼기` })).not.toBeInTheDocument()
  const form = screen.getByRole('button', { name: '저장' }).closest('form')
  expect(form?.contains(document.activeElement)).toBe(true)
  expect(screen.getByLabelText('이름')).toHaveFocus()
})

test('다시 읽은 Tool 목록이 비어도 저장 요청에 고른 ID가 남는다', async () => {
  const savedId = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1'
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [savedId] }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [savedId] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(await screen.findByRole('button', { name: `${savedId} 빼기` })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([savedId])
})

test('열려 있던 참조 Tool 목록이 목록 비움으로 사라져도 초점이 문서로 빠지지 않는다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  expect(search).toHaveFocus()
  expect(screen.getByRole('listbox', { name: '참조 Tool' })).toBeVisible()

  const restore = captureFocusoutOnRemoval()
  act(() => {
    queryClient.setQueryData(tools(user.id, project.id).queryKey, [])
  })
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  restore()
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  expect(screen.getByLabelText('이름')).toHaveFocus()
  expect(document.activeElement).not.toBe(document.body)
})

test('방향키 없이 열었던 첫 항목이 두 번째로 밀려도 Enter는 그 항목을 고르고 저장한다', async () => {
  const firstTool: ToolListItem = {
    ...tool,
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1',
    key: 'QA-020',
    name: '첫 도구',
  }
  const secondTool: ToolListItem = {
    ...tool,
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2',
    key: 'QA-021',
    name: '둘째 도구',
  }
  let phase: 'initial' | 'reordered' = 'initial'
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () =>
      HttpResponse.json(phase === 'initial' ? [firstTool, secondTool] : [secondTool, firstTool]),
    ),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [firstTool.id] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  expect(search).toHaveAttribute(
    'aria-activedescendant',
    within(listbox).getByRole('option', { name: new RegExp(firstTool.name) }).id,
  )

  phase = 'reordered'
  visibilityRefetch()
  await waitFor(() =>
    expect(within(listbox).getAllByRole('option')[1]).toHaveAccessibleName(new RegExp(firstTool.name)),
  )
  const movedOption = within(listbox).getByRole('option', { name: new RegExp(firstTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', movedOption.id)
  await input.keyboard('{Enter}')
  expect(movedOption).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${firstTool.name} 빼기` })).toBeVisible()
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([firstTool.id])
})

test('가리킨 Tool이 사라졌다가 다시 나타나도 Enter는 대신 가리킨 첫 항목을 고르고 저장한다', async () => {
  const firstTool: ToolListItem = {
    ...tool,
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1',
    key: 'QA-022',
    name: '첫 도구',
  }
  const secondTool: ToolListItem = {
    ...tool,
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2',
    key: 'QA-023',
    name: '둘째 도구',
  }
  let phase: 'initial' | 'removed' | 'restored' = 'initial'
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      if (phase === 'initial') return HttpResponse.json([firstTool, secondTool])
      if (phase === 'removed') return HttpResponse.json([secondTool])
      return HttpResponse.json([firstTool, secondTool])
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [secondTool.id] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  expect(search).toHaveAttribute(
    'aria-activedescendant',
    within(listbox).getByRole('option', { name: new RegExp(firstTool.name) }).id,
  )

  phase = 'removed'
  visibilityRefetch()
  await waitFor(() =>
    expect(within(listbox).queryByRole('option', { name: new RegExp(firstTool.name) })).not.toBeInTheDocument(),
  )
  const fallbackOption = within(listbox).getByRole('option', { name: new RegExp(secondTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', fallbackOption.id)

  phase = 'restored'
  visibilityRefetch()
  const restoredOption = await within(listbox).findByRole('option', { name: new RegExp(firstTool.name) })
  expect(within(listbox).getAllByRole('option')[0]).toBe(restoredOption)
  const stillActive = within(listbox).getByRole('option', { name: new RegExp(secondTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', stillActive.id)
  await input.keyboard('{Enter}')
  expect(stillActive).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${secondTool.name} 빼기` })).toBeVisible()
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([secondTool.id])
})

test('고른 Tool이 있는 채로 목록이 비었다가 다시 채워지면 칩과 저장 ID가 유지된다', async () => {
  const savedTool: ToolListItem = {
    ...tool,
    id: 'cccccccc-cccc-4ccc-8ccc-ccccccccccc4',
    key: 'QA-024',
    name: '처음 이름',
  }
  const renamedTool: ToolListItem = { ...savedTool, name: '다시 채운 이름' }
  let phase: 'filled' | 'empty' | 'refilled' = 'filled'
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      if (phase === 'filled') return HttpResponse.json([savedTool])
      if (phase === 'empty') return HttpResponse.json([])
      return HttpResponse.json([renamedTool])
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [savedTool.id] }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [savedTool.id] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(await screen.findByRole('button', { name: `${savedTool.name} 빼기` })).toBeVisible()

  phase = 'empty'
  visibilityRefetch()
  expect(await screen.findByRole('button', { name: `${savedTool.id} 빼기` })).toBeVisible()
  expect(screen.getByText('참조 Tool')).toBeVisible()

  phase = 'refilled'
  visibilityRefetch()
  expect(await screen.findByRole('button', { name: `${renamedTool.name} 빼기` })).toBeVisible()
  expect(screen.queryByRole('button', { name: `${savedTool.id} 빼기` })).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([savedTool.id])
})

test('초점이 없던 채로 Tool 카드가 사라지면 이름 입력으로 초점을 옮기지 않는다', async () => {
  let phase: 'initial' | 'empty' = 'initial'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json(phase === 'initial' ? [tool] : [])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' })).toBeVisible()
  expect(document.activeElement).toBe(document.body)

  phase = 'empty'
  visibilityRefetch()
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  expect(document.activeElement).toBe(document.body)
  expect(screen.getByLabelText('이름')).not.toHaveFocus()
})

test('카드 안을 눌렀다가 빈 곳으로 초점을 뺀 뒤 Tool 카드가 사라지면 초점을 옮기지 않는다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const trigger = await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' })
  trigger.focus()
  fireEvent.focusOut(trigger, { relatedTarget: null })
  await act(async () => {
    await Promise.resolve()
  })
  act(() => {
    queryClient.setQueryData(tools(user.id, project.id).queryKey, [])
  })
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  expect(document.activeElement).toBe(document.body)
  expect(screen.getByLabelText('이름')).not.toHaveFocus()
})

test('TC 저장 실패와 저장 충돌 뒤에도 고른 참조 Tool이 남는다', async () => {
  const otherTool: ToolListItem = {
    ...tool,
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    key: 'QA-009',
    name: '결제 확인',
  }
  let phase: 'fail' | 'conflict' = 'fail'
  const savedCases: { toolIds?: string[] }[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool, otherTool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [tool.id] }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      savedCases.push((await request.json()) as { toolIds?: string[] })
      if (phase === 'fail') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
        { status: 409 },
      )
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  await input.click(await screen.findByRole('option', { name: new RegExp(otherTool.name) }))
  await input.keyboard('{Escape}')
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherTool.name} 빼기` })).toBeVisible()

  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(savedCases).toHaveLength(1))
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherTool.name} 빼기` })).toBeVisible()

  phase = 'conflict'
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(savedCases).toHaveLength(2))
  expect(savedCases[1]?.toolIds).toEqual([tool.id, otherTool.id])
  expect(await screen.findByText('편집하는 동안 이 TC가 바뀌었습니다')).toBeVisible()
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherTool.name} 빼기` })).toBeVisible()
})

test('저장 실패 뒤 입력을 유지해 다시 저장하고 입력 검사에 막히면 이전 서버 오류를 지운다', async () => {
  let requests = 0
  server.use(
    http.post(endpoint(`/projects/${project.id}/tools`), () => {
      requests += 1
      if (requests === 1) return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json({ ...tool, revision: 2 }, { status: 201 })
    }),
  )
  const { queryClient, input, router } = show(`/tools/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByLabelText('이름')
  const name = screen.getByLabelText('이름')
  await input.type(name, '주문 확인')
  await input.type(screen.getByLabelText('용도'), '용도')
  await input.click(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }))
  await input.click(await screen.findByRole('option', { name: '필요' }))
  await input.type(screen.getByLabelText('사용법'), '사용법')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(name).toHaveValue('주문 확인')
  expect(screen.getByLabelText('용도')).toHaveValue('용도')
  expect(screen.getByLabelText('사용법')).toHaveValue('사용법')

  await input.clear(name)
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByText('이름을 입력하세요')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(name).toHaveFocus()
  await input.type(name, '주문 확인')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(requests).toBe(2))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
})

const threeStepsCase: CaseDetail = {
  ...caseOutput,
  steps: [
    { stepNo: 1, title: '첫 단계', bodyMarkdown: '본문1' },
    { stepNo: 2, title: '둘째 단계', bodyMarkdown: '본문2' },
    { stepNo: 3, title: '셋째 단계', bodyMarkdown: '본문3' },
  ],
}

function stepRow(title: string) {
  const row = screen.getByRole('button', { name: title }).closest('li')
  expect(row).not.toBeNull()
  return row as HTMLElement
}

function stepTitles() {
  return within(screen.getByRole('main'))
    .getAllByRole('listitem')
    .map((row) => within(row).getAllByRole('button')[0]?.textContent ?? '')
}

function fireDrag(target: Element, type: string, dataTransfer: unknown, clientY = 0) {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientY, button: 0 })
  Object.defineProperty(event, 'dataTransfer', { value: dataTransfer })
  fireEvent(target, event)
}

function dropLines() {
  return [...document.querySelectorAll('ol > li')].flatMap((row) => [
    ...row.querySelectorAll(':scope > div[aria-hidden="true"]'),
  ])
}

function dragStep(from: string, to: string, position: 'before' | 'after') {
  const handle = stepRow(from).querySelector('[draggable="true"]')
  expect(handle).not.toBeNull()
  const target = stepRow(to)
  const dataTransfer = {
    effectAllowed: '',
    dropEffect: '',
    setData: vi.fn(),
    getData: vi.fn(() => ''),
  }
  target.getBoundingClientRect = () => ({
    top: 100,
    height: 48,
    left: 0,
    right: 300,
    bottom: 148,
    width: 300,
    x: 0,
    y: 100,
    toJSON: () => ({}),
  })
  const clientY = position === 'before' ? 110 : 140
  fireDrag(handle!, 'dragstart', dataTransfer, clientY)
  fireDrag(target, 'dragover', dataTransfer, clientY)
  fireDrag(target, 'drop', dataTransfer, clientY)
  fireDrag(handle!, 'dragend', dataTransfer, clientY)
}

test('새 TC는 단계 0개로 시작하고 이름·단계·제목 오류를 보이며 초점을 앞의 것부터 옮기고 요청하지 않는다', async () => {
  const requests: string[] = []
  server.use(
    http.post(endpoint(`/projects/${project.id}/test-cases`), () => {
      requests.push('create')
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  expect(screen.getByRole('heading', { name: '단계 0', level: 2 })).toBeVisible()
  expect(within(screen.getByRole('main')).queryAllByRole('listitem')).toHaveLength(0)
  expect(screen.queryByLabelText('제목')).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: /편집$/, level: 2 })).not.toBeInTheDocument()

  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByText('이름을 입력하세요')).toBeVisible()
  expect(screen.getByRole('alert')).toHaveTextContent('단계를 하나 이상 추가하세요')
  expect(screen.getByLabelText('이름')).toHaveFocus()
  expect(requests).toEqual([])

  await input.type(screen.getByLabelText('이름'), '새 검사')
  expect(screen.queryByText('이름을 입력하세요')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(screen.getByRole('alert')).toHaveTextContent('단계를 하나 이상 추가하세요')
  expect(screen.getByRole('button', { name: '+ 단계 추가' })).toHaveFocus()
  expect(requests).toEqual([])

  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  expect(screen.queryByText('단계를 하나 이상 추가하세요')).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { name: '단계 1', level: 2 })).toBeVisible()
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveFocus()

  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  expect(screen.getByRole('heading', { name: '단계 2', level: 2 })).toBeVisible()
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveFocus()
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(screen.getAllByText('오류')).toHaveLength(2)
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveFocus()
  expect(screen.getByText('S1 제목을 입력하세요.')).toBeVisible()
  expect(screen.getAllByRole('button', { name: '제목 없음' })[0]).toHaveAccessibleDescription(/오류.*편집 중/)
  expect(requests).toEqual([])

  await input.type(screen.getByLabelText('제목'), '첫 제목')
  expect(screen.getAllByText('오류')).toHaveLength(1)
  expect(screen.queryByText('S1 제목을 입력하세요.')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: 'S2 펼치기' }))
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveFocus()
  expect(screen.getByText('S2 제목을 입력하세요.')).toBeVisible()
  await input.type(screen.getByLabelText('제목'), '둘째 제목')
  expect(screen.queryByText('오류')).not.toBeInTheDocument()
})

test('이름과 제목 오류가 함께 있으면 모두 보이고 Enter도 만들어 두 번째 오류에 초점을 두지 않는다', async () => {
  const requests: string[] = []
  server.use(
    http.post(endpoint(`/projects/${project.id}/test-cases`), () => {
      requests.push('create')
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  const name = screen.getByLabelText('이름')
  await input.click(name)
  await input.keyboard('{Enter}')
  expect(await screen.findByText('이름을 입력하세요')).toBeVisible()
  expect(screen.getByText('S1 제목을 입력하세요.')).toBeVisible()
  expect(screen.getByText('오류')).toBeVisible()
  expect(name).toHaveFocus()
  expect(requests).toEqual([])
})

test('단계를 열고 접고 다시 펼쳐도 입력이 남고 저장 요청에는 내부 키와 stepNo가 없다', async () => {
  const savedCases: unknown[] = []
  server.use(
    http.post(endpoint(`/projects/${project.id}/test-cases`), async ({ request }) => {
      savedCases.push(await request.json())
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  await input.type(screen.getByLabelText('이름'), '순서 검사')

  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '첫')
  await input.type(screen.getByLabelText('S1 본문'), '본문1')
  await input.click(screen.getByRole('button', { name: '+ 맨 아래에 단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '둘')
  await input.type(screen.getByLabelText('S2 본문'), '본문2')
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '셋')
  await input.type(screen.getByLabelText('S3 본문'), '본문3')

  await input.click(screen.getByRole('button', { name: '둘' }))
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘')
  expect(screen.getByLabelText('S2 본문')).toHaveValue('본문2')
  expect(screen.getByLabelText('제목')).toHaveFocus()
  await input.type(screen.getByLabelText('제목'), ' 고침')

  await input.click(screen.getByRole('button', { name: '첫' }))
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('S1 본문')).toHaveValue('본문1')
  await input.click(screen.getByRole('button', { name: '첫' }))
  expect(screen.queryByRole('heading', { name: /편집$/, level: 2 })).not.toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: /^S\d 펼치기$/ })).toHaveLength(3)
  expect(screen.queryByText('편집 중')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '첫' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S2 펼치기' }))
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘 고침')
  expect(screen.getByLabelText('S2 본문')).toHaveValue('본문2')
  expect(screen.getByLabelText('제목')).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S2 위로' }))
  expect(stepTitles()).toEqual(['둘 고침', '첫', '셋'])
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘 고침')
  expect(screen.getByRole('button', { name: '둘 고침' })).toHaveFocus()
  expect(screen.getByRole('button', { name: 'S1 위로' })).toHaveAttribute('aria-disabled', 'true')
  expect(screen.getByRole('button', { name: 'S3 아래로' })).toHaveAttribute('aria-disabled', 'true')

  await input.click(screen.getByRole('button', { name: 'S1 아래로' }))
  expect(stepTitles()).toEqual(['첫', '둘 고침', '셋'])
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByRole('button', { name: '둘 고침' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  expect(stepTitles()).toEqual(['둘 고침', '셋'])
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘 고침')
  expect(screen.getByRole('button', { name: '둘 고침' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S2 삭제' }))
  expect(stepTitles()).toEqual(['둘 고침'])
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(savedCases).toHaveLength(1))
  expect(savedCases[0]).toMatchObject({ name: '순서 검사', steps: [{ title: '둘 고침', bodyMarkdown: '본문2' }] })
  const steps = (savedCases[0] as { steps: Record<string, unknown>[] }).steps
  expect(Object.keys(steps[0] ?? {}).sort()).toEqual(['bodyMarkdown', 'title'])
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('편집의 단계 순서를 바꾸면 선택·입력·stepNo가 따라가고 새 단계에는 stepNo가 없다', async () => {
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(threeStepsCase)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(threeStepsCase)
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])

  await input.click(screen.getByRole('button', { name: 'S2 위로' }))
  expect(stepTitles()).toEqual(['둘째 단계', '첫 단계', '셋째 단계'])
  expect(within(stepRow('둘째 단계')).getByText('S1')).toBeVisible()
  expect(within(stepRow('첫 단계')).getByText('S2')).toBeVisible()
  expect(within(stepRow('첫 단계')).getByText('편집 중')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('첫 단계')
  expect(screen.getByRole('button', { name: '둘째 단계' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S1 펼치기' }))
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘째 단계')
  expect(screen.getByLabelText('제목')).toHaveFocus()
  await input.type(screen.getByLabelText('S1 본문'), ' 고침')

  dragStep('셋째 단계', '첫 단계', 'before')
  expect(stepTitles()).toEqual(['둘째 단계', '셋째 단계', '첫 단계'])
  expect(within(stepRow('둘째 단계')).getByText('S1')).toBeVisible()
  expect(within(stepRow('둘째 단계')).getByText('편집 중')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('S1 본문')).toHaveValue('본문2 고침')
  expect(screen.getByRole('button', { name: '셋째 단계' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: '+ 맨 아래에 단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '새 단계')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({
    expectedRevision: 1,
    steps: [
      { stepNo: 2, title: '둘째 단계', bodyMarkdown: '본문2 고침' },
      { stepNo: 3, title: '셋째 단계', bodyMarkdown: '본문3' },
      { stepNo: 1, title: '첫 단계', bodyMarkdown: '본문1' },
      { title: '새 단계', bodyMarkdown: '' },
    ],
  })
  const savedSteps = (saved as { steps: Record<string, unknown>[] }).steps
  expect(Object.keys(savedSteps[3] ?? {}).sort()).toEqual(['bodyMarkdown', 'title'])
})

test('단계 삭제는 선택하지 않은 행의 선택을 유지하고 선택한 행은 다음·이전 행을 선택하며 초점을 옮긴다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(threeStepsCase)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })

  await input.click(screen.getByRole('button', { name: 'S2 펼치기' }))
  expect(screen.getByLabelText('제목')).toHaveValue('둘째 단계')
  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  expect(stepTitles()).toEqual(['둘째 단계', '셋째 단계'])
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘째 단계')
  expect(within(stepRow('둘째 단계')).getByText('편집 중')).toBeVisible()
  expect(screen.getByRole('button', { name: '둘째 단계' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  expect(stepTitles()).toEqual(['셋째 단계'])
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('셋째 단계')
  expect(screen.getByRole('button', { name: '셋째 단계' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  expect(screen.getByRole('heading', { name: '단계 0', level: 2 })).toBeVisible()
  expect(screen.queryByRole('heading', { name: /편집$/, level: 2 })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '+ 단계 추가' })).toHaveFocus()
})

test('끌기 취소, 목록 밖 놓기, 파일 끌어놓기는 단계 순서와 값을 바꾸지 않는다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(threeStepsCase)),
  )
  const { queryClient } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })

  const handle = stepRow('첫 단계').querySelector('[draggable="true"]')
  expect(handle).not.toBeNull()
  const target = stepRow('셋째 단계')
  const dataTransfer = {
    effectAllowed: '',
    dropEffect: '',
    setData: vi.fn(),
    getData: vi.fn(() => ''),
  }
  target.getBoundingClientRect = () => ({
    top: 100,
    height: 48,
    left: 0,
    right: 300,
    bottom: 148,
    width: 300,
    x: 0,
    y: 100,
    toJSON: () => ({}),
  })
  fireDrag(handle!, 'dragstart', dataTransfer, 110)
  fireDrag(target, 'dragover', dataTransfer, 110)
  fireEvent.keyDown(window, { key: 'Escape' })
  fireDrag(target, 'drop', dataTransfer, 110)
  fireDrag(handle!, 'dragend', dataTransfer, 110)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])

  const outsideHandle = stepRow('첫 단계').querySelector('[draggable="true"]')
  fireDrag(outsideHandle!, 'dragstart', dataTransfer, 110)
  fireDrag(document.body, 'drop', dataTransfer, 110)
  fireDrag(outsideHandle!, 'dragend', dataTransfer, 110)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])

  const files = { types: ['Files'], effectAllowed: '', dropEffect: '', setData: vi.fn(), getData: vi.fn(() => '') }
  fireDrag(stepRow('둘째 단계'), 'dragover', files, 110)
  fireDrag(stepRow('둘째 단계'), 'drop', files, 110)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])
  expect(screen.getByLabelText('제목')).toHaveValue('첫 단계')
  expect(screen.getByLabelText('S1 본문')).toHaveValue('본문1')
})

test('목록 간격에 놓아도 포인터 위치로 놓을 자리를 다시 계산해 선 자리로 옮긴다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(threeStepsCase)),
  )
  const { queryClient } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })

  const handle = stepRow('첫 단계').querySelector('[draggable="true"]')
  expect(handle).not.toBeNull()
  const target = stepRow('셋째 단계')
  const list = stepRow('첫 단계').closest('ol')
  expect(list).not.toBeNull()
  const dataTransfer = {
    effectAllowed: '',
    dropEffect: '',
    setData: vi.fn(),
    getData: vi.fn(() => ''),
  }
  const rect = (top: number) => ({
    top,
    height: 48,
    left: 0,
    right: 300,
    bottom: top + 48,
    width: 300,
    x: 0,
    y: top,
    toJSON: () => ({}),
  })
  stepRow('첫 단계').getBoundingClientRect = () => rect(100)
  stepRow('둘째 단계').getBoundingClientRect = () => rect(156)
  stepRow('셋째 단계').getBoundingClientRect = () => rect(212)

  fireDrag(handle!, 'dragstart', dataTransfer, 250)
  fireDrag(target, 'dragover', dataTransfer, 250)
  expect(dropLines()).toHaveLength(1)
  fireDrag(list!, 'dragover', dataTransfer, 208)
  fireDrag(list!, 'drop', dataTransfer, 208)
  fireDrag(handle!, 'dragend', dataTransfer, 208)
  expect(stepTitles()).toEqual(['둘째 단계', '첫 단계', '셋째 단계'])
})

test('저장 응답을 기다리는 동안 단계 이동과 입력·선택을 막고 실패하면 다시 편집할 수 있다', async () => {
  const started = holdResponse()
  const finish = holdResponse()
  const detailWithTool: CaseDetail = { ...threeStepsCase, toolIds: [tool.id] }
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(detailWithTool)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async () => {
      started.release()
      await finish.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await screen.findByRole('button', { name: `${tool.name} 빼기` })
  const titleInput = screen.getByLabelText('제목')
  const form = titleInput.closest('form')
  expect(form).not.toBeNull()
  titleInput.focus()
  fireEvent.submit(form!)
  await started.pending
  const up = screen.getByRole('button', { name: 'S2 위로' })
  const firstUp = screen.getByRole('button', { name: 'S1 위로' })
  const lastDown = screen.getByRole('button', { name: 'S3 아래로' })
  await waitFor(() => expect(up).toHaveAttribute('aria-disabled', 'true'))
  expect(screen.getByRole('button', { name: '+ 단계 추가' })).toHaveAttribute('aria-disabled', 'true')
  expect(screen.getByRole('button', { name: 'S1 삭제' })).toHaveAttribute('aria-disabled', 'true')
  expect(firstUp).toHaveAttribute('aria-disabled', 'true')
  expect(lastDown).toHaveAttribute('aria-disabled', 'true')
  expect(firstUp).not.toBeDisabled()
  expect(lastDown).not.toBeDisabled()
  expect(titleInput).toHaveProperty('readOnly', true)
  expect(titleInput).toHaveFocus()
  await input.type(titleInput, ' 변경')
  expect(titleInput).toHaveValue('첫 단계')
  await input.click(up)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])
  expect(up).toHaveFocus()
  const exclusive = screen.getByRole('checkbox', { name: '단독 실행' })
  const chip = screen.getByRole('button', { name: `${tool.name} 빼기` })
  expect(exclusive).toHaveAttribute('aria-disabled', 'true')
  expect(chip).toHaveAttribute('aria-disabled', 'true')
  await input.click(exclusive)
  await input.click(chip)
  expect(exclusive).not.toBeChecked()
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(chip).toHaveFocus()
  const trigger = screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' })
  expect(trigger).toHaveAttribute('aria-disabled', 'true')
  await input.click(trigger)
  expect(trigger).toHaveFocus()
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  firstUp.focus()
  expect(firstUp).toHaveFocus()

  finish.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  await waitFor(() => expect(up).not.toHaveAttribute('aria-disabled'))
  expect(titleInput).toHaveProperty('readOnly', false)
  expect(firstUp).toHaveFocus()
  expect(firstUp).toHaveAttribute('aria-disabled', 'true')
  expect(firstUp).not.toBeDisabled()
  expect(lastDown).toHaveAttribute('aria-disabled', 'true')
  expect(lastDown).not.toBeDisabled()
  await input.click(firstUp)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])
  expect(firstUp).toHaveFocus()
  await input.click(up)
  expect(stepTitles()).toEqual(['둘째 단계', '첫 단계', '셋째 단계'])
  await input.click(exclusive)
  expect(exclusive).toBeChecked()
  const editableChip = screen.getByRole('button', { name: `${tool.name} 빼기` })
  await input.click(editableChip)
  expect(screen.queryByRole('button', { name: `${tool.name} 빼기` })).not.toBeInTheDocument()
  expect(trigger).toHaveFocus()
  await input.click(trigger)
  const editableOption = await screen.findByRole('option', { name: new RegExp(tool.name) })
  expect(editableOption).toHaveAttribute('aria-selected', 'false')
  await input.click(editableOption)
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(editableOption).toHaveAttribute('aria-selected', 'true')
  await input.keyboard('{Escape}')
  titleInput.focus()
  await input.type(titleInput, ' 고침')
  expect(titleInput).toHaveValue('첫 단계 고침')
})

test('Tool 저장 응답을 기다리는 동안 입력과 브라우저 선택을 막고 실패하면 다시 편집할 수 있다', async () => {
  const started = holdResponse()
  const finish = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), () => HttpResponse.json(toolDetailOutput)),
    http.put(endpoint(`/projects/${project.id}/tools/${tool.id}`), async () => {
      started.release()
      await finish.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })
  const name = screen.getByLabelText('이름')
  const trigger = screen.getByRole('combobox', { name: '실행에 필요한 브라우저' })
  const form = name.closest('form')
  expect(form).not.toBeNull()
  name.focus()
  fireEvent.submit(form!)
  await started.pending
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).toHaveAttribute('aria-disabled', 'true'))
  expect(name).toHaveProperty('readOnly', true)
  expect(screen.getByLabelText('용도')).toHaveProperty('readOnly', true)
  expect(screen.getByLabelText('사용법')).toHaveProperty('readOnly', true)
  expect(trigger).toHaveAttribute('aria-disabled', 'true')
  expect(name).toHaveFocus()
  await input.type(name, ' 변경')
  expect(name).toHaveValue(tool.name)
  await input.click(trigger)
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()

  finish.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  expect(name).toHaveProperty('readOnly', false)
  expect(trigger).not.toHaveAttribute('aria-disabled')
  await input.click(trigger)
  expect(await screen.findByRole('listbox')).toBeVisible()
})

test('끌던 행으로 돌아오거나 끄는 도중 단계를 삭제하면 놓기 선과 끌기 상태를 지운다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(threeStepsCase)),
  )
  const { queryClient } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })

  const handle = stepRow('첫 단계').querySelector('[draggable="true"]')
  expect(handle).not.toBeNull()
  const dataTransfer = {
    effectAllowed: '',
    dropEffect: '',
    setData: vi.fn(),
    getData: vi.fn(() => ''),
  }
  fireDrag(handle!, 'dragstart', dataTransfer, 110)
  fireDrag(stepRow('둘째 단계'), 'dragover', dataTransfer, 110)
  expect(dropLines()).toHaveLength(1)
  fireDrag(stepRow('첫 단계'), 'dragover', dataTransfer, 110)
  expect(dropLines()).toHaveLength(0)

  fireDrag(stepRow('둘째 단계'), 'dragover', dataTransfer, 110)
  expect(dropLines()).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: 'S3 삭제' }))
  expect(dropLines()).toHaveLength(0)
  const files = { types: ['Files'], effectAllowed: '', dropEffect: '', setData: vi.fn(), getData: vi.fn(() => '') }
  fireDrag(stepRow('둘째 단계'), 'dragover', files, 110)
  expect(dropLines()).toHaveLength(0)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계'])
})

test('편집에서 단계를 바꾸면 미저장 배지와 이름 버튼 설명이 바뀌고 새 TC에는 미저장이 보이지 않는다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(threeStepsCase)),
  )
  const first = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(first.queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(screen.queryByText('미저장')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '첫 단계' })).toHaveAccessibleDescription('편집 중')
  await first.input.type(screen.getByLabelText('제목'), ' 고침')
  expect(within(stepRow('첫 단계 고침')).getByText('미저장')).toBeVisible()
  expect(screen.getByRole('button', { name: '첫 단계 고침' })).toHaveAccessibleDescription('미저장 편집 중')
  first.view.unmount()
  cleanup()

  const second = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(second.queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  await second.input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await second.input.type(screen.getByLabelText('제목'), '단계')
  expect(screen.queryByText('미저장')).not.toBeInTheDocument()
})

test('도움말을 연 채 다른 칸을 누르면 초점이 그곳에 남고 Esc로 닫으면 버튼으로 돌아간다', async () => {
  const { queryClient, input } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  const name = screen.getByLabelText('이름')
  const checkbox = screen.getByRole('checkbox', { name: '단독 실행' })
  await input.click(checkbox)
  expect(checkbox).toBeChecked()
  const help = screen.getByRole('button', { name: '단독 실행 도움말' })
  const firstParagraph =
    '이 TC를 실행하는 사람의 다른 실행이 모두 끝나면 이 TC만 시작합니다. 이 TC가 끝날 때까지 그 사람의 다음 실행은 기다립니다.'
  const secondParagraph = '실행 한도를 시험하거나 공용 데이터를 바꿔 다른 실행과 겹치면 결과가 달라지는 TC에 켜세요.'

  await input.click(help)
  expect(await screen.findByText(firstParagraph)).toBeVisible()
  expect(screen.getByText(secondParagraph)).toBeVisible()
  await input.click(help)
  await waitFor(() => expect(screen.queryByText(firstParagraph)).not.toBeInTheDocument())
  await waitFor(() => expect(help).toHaveFocus())

  await input.click(help)
  await screen.findByText(firstParagraph)
  await input.click(name)
  await waitFor(() => expect(screen.queryByText(firstParagraph)).not.toBeInTheDocument())
  expect(name).toHaveFocus()
  await input.keyboard('도움말 검사')
  expect(name).toHaveValue('도움말 검사')
  expect(checkbox).toBeChecked()

  await input.click(help)
  await screen.findByText(firstParagraph)
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByText(firstParagraph)).not.toBeInTheDocument())
  await waitFor(() => expect(help).toHaveFocus())
  expect(name).toHaveValue('도움말 검사')
  expect(checkbox).toBeChecked()

  await input.click(help)
  await screen.findByText(firstParagraph)
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await waitFor(() => expect(screen.queryByText(firstParagraph)).not.toBeInTheDocument())
  expect(screen.getByLabelText('제목')).toHaveFocus()

  await input.click(help)
  await screen.findByText(firstParagraph)
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(screen.queryByText(firstParagraph)).not.toBeInTheDocument())
  await waitFor(() => expect(screen.getByLabelText('제목')).toHaveFocus())
  expect(screen.getByText('S1 제목을 입력하세요.')).toBeVisible()
  expect(name).toHaveValue('도움말 검사')
})

test('처음 개요가 비었거나 공백뿐이면 접고 내용이 있으면 펼치며 접은 개요의 값도 저장 요청에 들어간다', async () => {
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, outlineMarkdown: '개요 내용' }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(caseOutput)
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const toggle = screen.getByRole('button', { name: '개요 (선택)' })
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  expect(toggle).toHaveAttribute('aria-controls', 'tc-outline-panel')
  const outline = screen.getByLabelText('개요')
  expect(outline).toHaveValue('개요 내용')
  await input.clear(outline)
  await input.type(outline, '접힌 개요')
  await input.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByLabelText('개요')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ outlineMarkdown: '접힌 개요' })
})

test('공백뿐인 개요는 처음에 접혀 있고 펼쳐서 고친 값도 저장 요청에 들어간다', async () => {
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, outlineMarkdown: '   ' }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(caseOutput)
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const toggle = screen.getByRole('button', { name: '개요 (선택)' })
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByLabelText('개요')).not.toBeInTheDocument()
  await input.click(toggle)
  const outline = screen.getByLabelText('개요')
  expect(outline).toHaveValue('   ')
  await input.type(outline, '내용')
  await input.click(toggle)
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ outlineMarkdown: '   내용' })
})

const previewContent = (name: string) =>
  `# ${name} 제목\n\n- ${name} 목록\n\n<script>alert('${name}')</script>\n\n<strong>${name} 태그</strong>\n\n![사진](data:image/png;base64,AAAA)`

const previewFields = [
  {
    fieldName: '개요',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    heading: `${item.key} ${item.name} 편집`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    listRoute: '/tcs',
    group: '개요 보기',
    region: '개요 미리 보기',
    label: '개요',
    detail: (content: string): CaseDetail => ({ ...caseOutput, outlineMarkdown: content }),
    savedContent: (saved: unknown) => (saved as CaseDetail).outlineMarkdown,
  },
  {
    fieldName: '단계 본문',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    heading: `${item.key} ${item.name} 편집`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    listRoute: '/tcs',
    group: 'S1 본문 보기',
    region: 'S1 본문 미리 보기',
    label: 'S1 본문',
    detail: (content: string): CaseDetail => ({
      ...caseOutput,
      steps: [{ stepNo: 1, title: '첫 단계', bodyMarkdown: content }],
    }),
    savedContent: (saved: unknown) => (saved as CaseDetail).steps[0]?.bodyMarkdown ?? '',
  },
  {
    fieldName: '사용법',
    path: `/tools/${tool.id}/edit?project=${project.key}`,
    heading: `${tool.name} 편집`,
    detailPath: `/projects/${project.id}/tools/${tool.id}`,
    putPath: `/projects/${project.id}/tools/${tool.id}`,
    listRoute: '/tools',
    group: '사용법 보기',
    region: '사용법 미리 보기',
    label: '사용법',
    detail: (content: string): ToolDetail => asToolDetail({ ...tool, bodyMarkdown: content }),
    savedContent: (saved: unknown) => (saved as ToolDetail).bodyMarkdown,
  },
]

test.each(previewFields)(
  '$fieldName 미리 보기로 바꾸면 Markdown 결과를 안전하게 보이고 돌아와도 입력을 유지하며 미리 보기에서 저장한다',
  async (field) => {
    const content = previewContent(field.fieldName)
    const detail = field.detail(content)
    let saved: unknown
    server.use(
      http.get(endpoint(field.detailPath), () => HttpResponse.json(detail)),
      http.put(endpoint(field.putPath), async ({ request }) => {
        saved = await request.json()
        return HttpResponse.json({ ...detail, revision: 2 })
      }),
    )
    const { queryClient, input, router } = show(field.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: field.heading, level: 1 })).toBeVisible()
    const group = screen.getByRole('group', { name: field.group })
    const editButton = within(group).getByRole('button', { name: '편집' })
    const previewButton = within(group).getByRole('button', { name: '미리 보기' })
    expect(editButton).toHaveAttribute('aria-pressed', 'true')
    expect(previewButton).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByLabelText(field.label)).toHaveValue(content)

    await input.click(previewButton)
    const region = screen.getByRole('region', { name: field.region })
    expect(within(region).getByRole('heading', { name: `${field.fieldName} 제목` })).toBeVisible()
    expect(within(region).getByRole('listitem')).toHaveTextContent(`${field.fieldName} 목록`)
    expect(region.querySelector('script, img, strong')).toBeNull()
    expect(region).not.toHaveTextContent('alert(')
    expect(screen.getByText(field.label, { selector: 'label' })).toBeVisible()
    expect(screen.queryByLabelText(field.label)).not.toBeInTheDocument()
    expect(previewButton).toHaveFocus()
    expect(previewButton).toHaveAttribute('aria-pressed', 'true')
    expect(editButton).toHaveAttribute('aria-pressed', 'false')

    await input.click(editButton)
    expect(editButton).toHaveFocus()
    expect(screen.getByLabelText(field.label)).toHaveValue(content)

    await input.click(previewButton)
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    await input.click(save)
    await waitFor(() => expect(saved).toBeDefined())
    expect(field.savedContent(saved)).toBe(content)
    await waitFor(() => expect(router.state.location.pathname).toBe(field.listRoute))
  },
)

test('빈 사용법 미리 보기에서 저장하면 편집으로 바꾸고 입력 칸에 초점을 두며 요청하지 않는다', async () => {
  const emptyBodyTool: ToolListItem = { ...tool, bodyMarkdown: '' }
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${emptyBodyTool.id}`), () =>
      HttpResponse.json(asToolDetail(emptyBodyTool)),
    ),
    http.put(endpoint(`/projects/${project.id}/tools/${emptyBodyTool.id}`), () => {
      requests += 1
      return HttpResponse.json(asToolDetail({ ...emptyBodyTool, bodyMarkdown: '채운 사용법', revision: 2 }))
    }),
  )
  const { queryClient, input } = show(`/tools/${emptyBodyTool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${emptyBodyTool.name} 편집`, level: 1 })).toBeVisible()
  const group = screen.getByRole('group', { name: '사용법 보기' })
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  const region = screen.getByRole('region', { name: '사용법 미리 보기' })
  expect(region).toHaveTextContent('내용이 없습니다.')
  expect(screen.queryByLabelText('사용법')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByText('사용법을 입력하세요')).toBeVisible()
  const bodyInput = screen.getByLabelText('사용법')
  expect(bodyInput).toHaveFocus()
  expect(bodyInput).toHaveValue('')
  expect(bodyInput).toHaveAttribute('aria-describedby', 'tool-body-error')
  expect(screen.queryByRole('region', { name: '사용법 미리 보기' })).not.toBeInTheDocument()
  expect(requests).toBe(0)
})

const shortcutFields = [
  {
    fieldName: 'TC 이름',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    heading: `${item.key} ${item.name} 편집`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    listRoute: '/tcs',
    label: '이름',
    initialValue: item.name,
    detail: caseOutput,
    response: { ...caseOutput, revision: 2 },
    assertSaved: (saved: unknown) => expect(saved).toMatchObject({ name: item.name, expectedRevision: 1 }),
  },
  {
    fieldName: '단계 제목',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    heading: `${item.key} ${item.name} 편집`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    listRoute: '/tcs',
    label: '제목',
    initialValue: '첫 단계',
    detail: caseOutput,
    response: { ...caseOutput, revision: 2 },
    assertSaved: (saved: unknown) =>
      expect(saved).toMatchObject({ steps: [{ title: '첫 단계', bodyMarkdown: '단계 내용' }] }),
  },
  {
    fieldName: 'Tool 이름',
    path: `/tools/${tool.id}/edit?project=${project.key}`,
    heading: `${tool.name} 편집`,
    detailPath: `/projects/${project.id}/tools/${tool.id}`,
    putPath: `/projects/${project.id}/tools/${tool.id}`,
    listRoute: '/tools',
    label: '이름',
    initialValue: tool.name,
    detail: toolDetailOutput,
    response: { ...toolDetailOutput, revision: 2 },
    assertSaved: (saved: unknown) => expect(saved).toMatchObject({ name: tool.name, expectedRevision: 1 }),
  },
]

const shortcutModifiers = [
  { name: 'Ctrl', keys: '{Control>}{Enter}{/Control}' },
  { name: 'Meta', keys: '{Meta>}{Enter}{/Meta}' },
]

test.each(
  shortcutFields.flatMap((field) =>
    shortcutModifiers.map((modifier) => ({ ...field, modifier: modifier.name, keys: modifier.keys })),
  ),
)('$fieldName $modifier+Enter로 저장을 한 번 요청한다', async (field) => {
  let requests = 0
  let saved: unknown
  server.use(
    http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
    http.put(endpoint(field.putPath), async ({ request }) => {
      requests += 1
      saved = await request.json()
      return HttpResponse.json(field.response)
    }),
  )
  const { queryClient, input, router } = show(field.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: field.heading, level: 1 })).toBeVisible()
  const target = screen.getByLabelText(field.label)
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  expect(save).toHaveAttribute('aria-keyshortcuts', 'Control+Enter Meta+Enter')
  expect(screen.getByText('Ctrl').closest('[aria-hidden="true"]')).not.toBeNull()
  await input.click(target)
  await input.keyboard(field.keys)
  await waitFor(() => expect(requests).toBe(1))
  await waitFor(() => expect(saved).toBeDefined())
  field.assertSaved(saved)
  await waitFor(() => expect(router.state.location.pathname).toBe(field.listRoute))
  expect(requests).toBe(1)
})

test.each(shortcutFields)('$fieldName 저장 단축키가 검증에 막히면 요청하지 않는다', async (field) => {
  let requests = 0
  server.use(
    http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
    http.put(endpoint(field.putPath), () => {
      requests += 1
      return HttpResponse.json(field.response)
    }),
  )
  const { queryClient, input } = show(field.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: field.heading, level: 1 })).toBeVisible()
  const target = screen.getByLabelText(field.label)
  await input.clear(target)
  await input.click(target)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(requests).toBe(0)
  await waitFor(() => expect(target).toHaveFocus())
  expect(target).toHaveAttribute('aria-invalid', 'true')
})

test.each(shortcutFields)(
  '$fieldName 한글 조합 중이거나 반복 입력인 저장 단축키는 무시하고 끝난 뒤 한 번에 저장한다',
  async (field) => {
    let requests = 0
    let saved: unknown
    server.use(
      http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
      http.put(endpoint(field.putPath), async ({ request }) => {
        requests += 1
        saved = await request.json()
        return HttpResponse.json(field.response)
      }),
    )
    const { queryClient, input, router } = show(field.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: field.heading, level: 1 })).toBeVisible()
    const target = screen.getByLabelText(field.label)
    await input.click(target)
    fireEvent.keyDown(target, { key: 'Enter', ctrlKey: true, isComposing: true })
    fireEvent.keyDown(target, { key: 'Enter', ctrlKey: true, keyCode: 229 })
    fireEvent.keyDown(target, { key: 'Enter', ctrlKey: true, repeat: true })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(requests).toBe(0)
    expect(target).toHaveValue(field.initialValue)
    fireEvent.keyDown(target, { key: 'Enter', metaKey: true })
    await waitFor(() => expect(requests).toBe(1))
    await waitFor(() => expect(saved).toBeDefined())
    field.assertSaved(saved)
    await waitFor(() => expect(router.state.location.pathname).toBe(field.listRoute))
    expect(requests).toBe(1)
  },
)

test.each(shortcutFields)('$fieldName 저장 요청 중에는 저장 단축키로 다시 요청하지 않는다', async (field) => {
  const held = holdResponse()
  let requests = 0
  server.use(
    http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
    http.put(endpoint(field.putPath), async () => {
      requests += 1
      await held.pending
      return HttpResponse.json(field.response)
    }),
  )
  const { queryClient, input, router } = show(field.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: field.heading, level: 1 })).toBeVisible()
  const target = screen.getByLabelText(field.label)
  await input.click(target)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await waitFor(() => expect(requests).toBe(1))
  const save = screen.getByRole('button', { name: '저장' })
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(screen.getByText('Ctrl').closest('[aria-hidden="true"]')).not.toBeNull()
  fireEvent.keyDown(target, { key: 'Enter', ctrlKey: true })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(requests).toBe(1)
  held.release()
  await waitFor(() => expect(router.state.location.pathname).toBe(field.listRoute))
  expect(requests).toBe(1)
})

test.each(staleTargets)('$kind 편집에서 저장 충돌 뒤에는 저장 단축키로 요청하지 않는다', async (target) => {
  let phase: 'initial' | 'current' = 'initial'
  let putRequests = 0
  server.use(
    http.get(endpoint(target.listPath), () => HttpResponse.json(target.kind === 'TC' ? [item] : [tool])),
    http.get(endpoint(target.detailPath), () => {
      if (target.kind === 'TC') {
        return HttpResponse.json(phase === 'initial' ? caseOutput : conflictCase)
      }
      return HttpResponse.json(phase === 'initial' ? toolDetailOutput : conflictToolDetail)
    }),
    http.put(endpoint(target.putPath), () => {
      putRequests += 1
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
        { status: 409 },
      )
    }),
  )
  const { queryClient, input } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  phase = 'current'
  const name = screen.getByLabelText('이름')
  await input.click(name)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await waitFor(() => expect(putRequests).toBe(1))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent(staleNotice(target.kind))
  const save = screen.getByRole('button', { name: '저장' })
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(screen.getByText('Ctrl').closest('[aria-hidden="true"]')).not.toBeNull()
  await input.click(name)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(putRequests).toBe(1)
})

test('참조 Tool 목록을 받기 전에는 저장 단축키 글자를 숨기고 단축키로 요청하지 않는다', async () => {
  const held = holdResponse()
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.get(endpoint(`/projects/${project.id}/tools`), async () => {
      await held.pending
      return HttpResponse.json([])
    }),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => {
      requests += 1
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  const save = screen.getByRole('button', { name: '저장' })
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(save).toHaveAttribute('aria-keyshortcuts', 'Control+Enter Meta+Enter')
  expect(screen.getByText('Ctrl').closest('[aria-hidden="true"]')).not.toBeNull()
  const name = screen.getByLabelText('이름')
  await input.click(name)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(requests).toBe(0)
  held.release()
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
})

const excludedShortcutControls = [
  {
    controlName: 'TC 개요 입력',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    detail: caseOutput,
    control: () => screen.getByLabelText('개요'),
  },
  {
    controlName: 'TC 단계 본문 입력',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    detail: caseOutput,
    control: () => screen.getByLabelText('S1 본문'),
  },
  {
    controlName: 'Tool 사용법 입력',
    path: `/tools/${tool.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/tools/${tool.id}`,
    putPath: `/projects/${project.id}/tools/${tool.id}`,
    detail: toolDetailOutput,
    control: () => screen.getByLabelText('사용법'),
  },
  {
    controlName: 'Tool 브라우저 선택',
    path: `/tools/${tool.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/tools/${tool.id}`,
    putPath: `/projects/${project.id}/tools/${tool.id}`,
    detail: toolDetailOutput,
    control: () => screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }),
  },
  {
    controlName: 'TC 단독 실행 체크 상자',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    detail: caseOutput,
    control: () => screen.getByRole('checkbox', { name: '단독 실행' }),
  },
  {
    controlName: 'TC 도움말 버튼',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    detail: caseOutput,
    control: () => screen.getByRole('button', { name: '단독 실행 도움말' }),
  },
]

test.each(excludedShortcutControls)('$controlName 저장 단축키로 저장하지 않는다', async (field) => {
  let requests = 0
  server.use(
    http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
    http.put(endpoint(field.putPath), () => {
      requests += 1
      return HttpResponse.json(field.detail)
    }),
  )
  const { queryClient, input } = show(field.path)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: /편집$/, level: 1 })
  const control = field.control()
  await input.click(control)
  fireEvent.keyDown(control, { key: 'Enter', ctrlKey: true })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(requests).toBe(0)
})

test('개요를 접었다 펴도 미리 보기 상태를 유지한다', async () => {
  server.use(http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)))
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const group = screen.getByRole('group', { name: '개요 보기' })
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  expect(screen.getByRole('region', { name: '개요 미리 보기' })).toBeVisible()
  const toggle = screen.getByRole('button', { name: '개요 (선택)' })
  await input.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('region', { name: '개요 미리 보기' })).not.toBeInTheDocument()
  await input.click(toggle)
  expect(screen.getByRole('region', { name: '개요 미리 보기' })).toBeVisible()
})

test('다른 단계를 고르면 본문은 편집으로 시작하고 순서만 바꾸면 보던 상태를 유지한다', async () => {
  const twoSteps: CaseDetail = {
    ...caseOutput,
    steps: [
      { stepNo: 1, title: '첫 단계', bodyMarkdown: '첫 본문' },
      { stepNo: 2, title: '둘째 단계', bodyMarkdown: '둘째 본문' },
    ],
  }
  server.use(http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(twoSteps)))
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(
    within(screen.getByRole('group', { name: 'S1 본문 보기' })).getByRole('button', { name: '미리 보기' }),
  )
  expect(screen.getByRole('region', { name: 'S1 본문 미리 보기' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: 'S1 아래로' }))
  const movedGroup = screen.getByRole('group', { name: 'S2 본문 보기' })
  expect(within(movedGroup).getByRole('button', { name: '미리 보기' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('region', { name: 'S2 본문 미리 보기' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '둘째 단계' }))
  const otherGroup = screen.getByRole('group', { name: 'S1 본문 보기' })
  expect(within(otherGroup).getByRole('button', { name: '편집' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.queryByRole('region', { name: /미리 보기$/ })).not.toBeInTheDocument()
  expect(screen.getByLabelText('S1 본문')).toHaveValue('둘째 본문')
})

test('저장 요청 중에도 미리 보기와 편집을 전환한다', async () => {
  const held = holdResponse()
  let requests = 0
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      requests += 1
      saved = await request.json()
      await held.pending
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const group = screen.getByRole('group', { name: '개요 보기' })
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  expect(screen.getByRole('region', { name: '개요 미리 보기' })).toBeVisible()
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  await input.click(save)
  await waitFor(() => expect(requests).toBe(1))
  await input.click(within(group).getByRole('button', { name: '편집' }))
  const outline = screen.getByLabelText('개요')
  expect(outline).toHaveValue('개요 내용')
  expect(outline).toHaveAttribute('readonly')
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  expect(screen.getByRole('region', { name: '개요 미리 보기' })).toBeVisible()
  held.release()
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ outlineMarkdown: '개요 내용' })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('미리 보기의 일반 링크는 새 탭으로 열고 # 링크와 각주는 화면 안에서 이동한다', async () => {
  const body = '[문서](https://example.org/doc) [개요](#overview) [^1]\n\n[^1]: 설명'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), () =>
      HttpResponse.json(asToolDetail({ ...tool, bodyMarkdown: body })),
    ),
  )
  const { queryClient, input } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  await input.click(
    within(screen.getByRole('group', { name: '사용법 보기' })).getByRole('button', { name: '미리 보기' }),
  )
  const region = screen.getByRole('region', { name: '사용법 미리 보기' })
  const link = within(region).getByRole('link', { name: '문서' })
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  const hash = within(region).getByRole('link', { name: '개요' })
  expect(hash).not.toHaveAttribute('target')
  expect(hash).not.toHaveAttribute('rel')
  for (const anchor of [...region.querySelectorAll<HTMLAnchorElement>('a[href^="#"]')]) {
    expect(anchor).not.toHaveAttribute('target')
  }
  expect(region.querySelector('a[data-footnote-ref]')).not.toBeNull()
  expect(region.querySelector('a[data-footnote-backref]')).not.toBeNull()
})

test('미리 보기로 바꿨다가 돌아와도 같은 입력 칸과 선택 범위가 남는다', async () => {
  server.use(http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)))
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  const textarea = screen.getByLabelText<HTMLTextAreaElement>('개요')
  textarea.focus()
  textarea.setSelectionRange(1, 3)
  const group = screen.getByRole('group', { name: '개요 보기' })
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  expect(textarea.isConnected).toBe(true)
  expect(textarea).not.toBeVisible()
  expect(textarea.selectionStart).toBe(1)
  expect(textarea.selectionEnd).toBe(3)
  expect(screen.queryByLabelText('개요')).not.toBeInTheDocument()
  await input.click(within(group).getByRole('button', { name: '편집' }))
  expect(screen.getByLabelText('개요')).toBe(textarea)
  expect(textarea.selectionStart).toBe(1)
  expect(textarea.selectionEnd).toBe(3)
})

test('미리 보기의 주소가 빈 링크는 href 없이 그리고 # 링크는 그대로 둔다', async () => {
  const body = '[빈]() [위험](javascript:alert(1)) [해시](#overview)'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), () =>
      HttpResponse.json(asToolDetail({ ...tool, bodyMarkdown: body })),
    ),
  )
  const { queryClient, input } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  await input.click(
    within(screen.getByRole('group', { name: '사용법 보기' })).getByRole('button', { name: '미리 보기' }),
  )
  const region = screen.getByRole('region', { name: '사용법 미리 보기' })
  for (const name of ['빈', '위험']) {
    const link = within(region).getByText(name)
    expect(link.tagName).toBe('A')
    expect(link).not.toHaveAttribute('href')
  }
  const hash = within(region).getByRole('link', { name: '해시' })
  expect(hash).toHaveAttribute('href', '#overview')
  expect(hash).not.toHaveAttribute('target')
})

test('단계 제목을 비운 채 본문 미리 보기에서 저장하면 제목에 초점을 두고 미리 보기를 유지한다', async () => {
  server.use(http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)))
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  await input.clear(screen.getByLabelText('제목'))
  const group = screen.getByRole('group', { name: 'S1 본문 보기' })
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  expect(screen.getByRole('region', { name: 'S1 본문 미리 보기' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByText('S1 제목을 입력하세요.')).toBeVisible()
  await waitFor(() => expect(screen.getByLabelText('제목')).toHaveFocus())
  expect(screen.getByRole('region', { name: 'S1 본문 미리 보기' })).toBeVisible()
  expect(within(group).getByRole('button', { name: '미리 보기' })).toHaveAttribute('aria-pressed', 'true')
})
