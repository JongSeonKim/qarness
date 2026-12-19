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
import type { CaseOutput, CatalogItem, ContractError, CurrentUser, ProjectView, ToolListItem } from '@/api/schema.gen'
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
const caseOutput: CaseOutput = {
  id: item.id,
  key: item.key,
  name: item.name,
  revision: item.revision,
  outlineMarkdown: '개요 내용',
  exclusiveRun: false,
  steps: [{ stepNo: 1, title: '첫 단계', bodyMarkdown: '단계 내용' }],
  toolIds: [],
}
const server = setupServer(
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/projects'), () => HttpResponse.json([project])),
  http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([])),
  http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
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

function show(path: string, queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  sessionStorage.setItem('qarness-web:tab-user', user.id)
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

const lists = [
  {
    kind: 'tc',
    path: '/tcs',
    listPath: `/projects/${project.id}/test-cases`,
    create: 'TC 만들기',
    emptyTitle: '이 프로젝트에 TC가 없습니다.',
    emptyDescription: '계정 설정에서 작성 키를 발급하면 작성 Agent의 제안을 받을 수 있습니다.',
    formTitle: 'TC 만들기',
    formField: '개요',
    failureDescription: '연결 상태를 확인한 뒤 TC 목록을 다시 불러오세요.',
    rows: [item],
    row: item,
  },
  {
    kind: 'tool',
    path: '/tools',
    listPath: `/projects/${project.id}/tools`,
    create: 'Tool 만들기',
    emptyTitle: '등록된 Tool이 없습니다',
    emptyDescription: 'TC에서 참조할 Tool을 등록하세요.',
    formTitle: 'Tool 정의 만들기',
    formField: '용도',
    failureDescription: '연결 상태를 확인한 뒤 목록을 다시 불러오세요.',
    rows: [tool],
    row: tool,
  },
] as const

test.each(lists)('$path 목록을 읽는 동안 로딩 안내만 보이고 버튼은 없다', async (list) => {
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
    expect(screen.queryByRole('button', { name: list.create })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
    expect(screen.queryByRole('list')).not.toBeInTheDocument()
  } finally {
    held.release()
  }
  await screen.findByRole('heading', { name: list.emptyTitle, level: 2 })
})

test.each(lists)('$path 빈 목록은 안내와 만들기 버튼 하나를 보여 주고 폼을 연다', async (list) => {
  const { input } = show(list.path)
  expect(await screen.findByRole('heading', { name: list.emptyTitle, level: 2 })).toBeVisible()
  expect(screen.getByText(list.emptyDescription)).toBeVisible()
  const main = within(screen.getByRole('main'))
  expect(main.getAllByRole('button', { name: list.create })).toHaveLength(1)
  expect(screen.queryByRole('list')).not.toBeInTheDocument()
  await input.click(main.getByRole('button', { name: list.create }))
  expect(await screen.findByRole('heading', { name: list.formTitle, level: 2 })).toBeVisible()
  expect(screen.getByText(list.formField)).toBeVisible()
  expect(screen.queryByRole('button', { name: list.create })).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '취소' }))
  expect(await screen.findByRole('heading', { name: list.emptyTitle, level: 2 })).toBeVisible()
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
  expect(screen.queryByRole('button', { name: list.create })).not.toBeInTheDocument()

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
  expect(await screen.findByRole('button', { name: list.row.name })).toBeVisible()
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

test('다시 시도가 성공해 목록이 나와도 초점이 감싸는 요소에 남고 Tab은 만들기 버튼으로 간다', async () => {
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
  expect(await screen.findByRole('button', { name: item.name })).toBeVisible()
  expect(wrapper).toHaveFocus()
  await input.tab()
  expect(screen.getByRole('button', { name: 'TC 만들기' })).toHaveFocus()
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
  expect(main.queryByRole('list')).not.toBeInTheDocument()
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
  expect(main.queryByRole('list')).not.toBeInTheDocument()
  expect(main.queryByRole('button')).not.toBeInTheDocument()
})

test('편집 중 일반 재조회 실패는 입력값을 유지하고 폼을 닫으면 실패 안내를 보여 준다', async () => {
  let requests = 0
  let failure = false
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), async () => {
      requests += 1
      if (!failure) return HttpResponse.json([tool])
      await held.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input } = show('/tools')
  await waitForProjects(queryClient, user.id)
  await input.click(await screen.findByRole('button', { name: tool.name }))
  expect(await screen.findByRole('heading', { name: 'Tool 정의 편집', level: 2 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  expect(name).toHaveValue('변경한 이름')

  failure = true
  refocus()
  await waitFor(() => expect(requests).toBe(2))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByRole('heading', { name: 'Tool 정의 편집', level: 2 })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  held.release()
  await waitFor(() => expect(queryClient.getQueryState(tools(user.id, project.id).queryKey)?.status).toBe('error'))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()

  await input.click(screen.getByRole('button', { name: '취소' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(screen.queryByRole('button', { name: tool.name })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Tool 정의 편집', level: 2 })).not.toBeInTheDocument()
})

test('편집 중 접근 거절은 편집을 닫고 다음 조회 실패에서도 이전 폼과 목록을 보이지 않는다', async () => {
  let requests = 0
  let state: 'list' | 'forbidden' | 'unavailable' = 'list'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      requests += 1
      if (state === 'list') return HttpResponse.json([tool])
      if (state === 'forbidden')
        return HttpResponse.json<ContractError>(
          { code: 'FORBIDDEN', reason: 'Forbidden', retryable: false },
          { status: 403 },
        )
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input } = show('/tools')
  await waitForProjects(queryClient, user.id)
  await input.click(await screen.findByRole('button', { name: tool.name }))
  expect(await screen.findByRole('heading', { name: 'Tool 정의 편집', level: 2 })).toBeVisible()
  state = 'forbidden'
  refocus()
  await waitFor(() => expect(requests).toBe(2))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('접근 권한이 없습니다.')
  expect(screen.queryByRole('heading', { name: 'Tool 정의 편집', level: 2 })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: tool.name })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()

  state = 'unavailable'
  refocus()
  await waitFor(() => expect(requests).toBe(3))
  const failure = await screen.findByRole('alert')
  expect(failure).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(screen.queryByRole('heading', { name: 'Tool 정의 편집', level: 2 })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: tool.name })).not.toBeInTheDocument()
})

const rev2Tool: ToolListItem = {
  ...tool,
  revision: 2,
  name: '브라우저 2',
  purpose: '새 용도',
  requiresBrowserSession: true,
  bodyMarkdown: '새 방법',
}
const rev2Case: CaseOutput = {
  ...caseOutput,
  revision: 2,
  name: '리비전 2 검사',
  outlineMarkdown: '새 개요',
  steps: [{ stepNo: 1, title: '새 단계', bodyMarkdown: '새 단계 내용' }],
}

test('Tool 편집은 연 시점 리비전으로 저장하고 STALE_REVISION 뒤 최신 리비전을 다시 읽는다', async () => {
  let revision = 1
  let listRequests = 0
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      listRequests += 1
      return HttpResponse.json([revision === 1 ? tool : rev2Tool])
    }),
    http.put(endpoint(`/projects/${project.id}/tools/${tool.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
        { status: 409 },
      )
    }),
  )
  const { queryClient, input } = show('/tools')
  await waitForProjects(queryClient, user.id)
  await input.click(await screen.findByRole('button', { name: tool.name }))
  expect(await screen.findByRole('heading', { name: 'Tool 정의 편집', level: 2 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  revision = 2
  refocus()
  await waitFor(() => expect(listRequests).toBe(2))
  await waitFor(() =>
    expect(queryClient.getQueryData<ToolListItem[]>(tools(user.id, project.id).queryKey)?.[0]?.revision).toBe(2),
  )
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')

  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ expectedRevision: 1, name: '변경한 이름' })
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('다른 곳에서 변경했습니다. 입력을 확인하고 최신 내용을 불러오세요.')
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByRole('heading', { name: 'Tool 정의 편집', level: 2 })).toBeVisible()
  await waitFor(() => expect(listRequests).toBe(3))

  await input.click(screen.getByRole('button', { name: '취소' }))
  await input.click(await screen.findByRole('button', { name: rev2Tool.name }))
  expect(await screen.findByRole('heading', { name: 'Tool 정의 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('이름')).toHaveValue(rev2Tool.name)
  expect(screen.getByLabelText('용도')).toHaveValue(rev2Tool.purpose)
  expect(screen.getByLabelText('사용 방법')).toHaveValue(rev2Tool.bodyMarkdown)
})

test('Tool 저장이 STALE_REVISION으로 거절되면 폼을 유지한 채 목록을 무효화하고 다시 열면 최신 값을 보여 준다', async () => {
  let revision = 1
  let listRequests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      listRequests += 1
      return HttpResponse.json([revision === 1 ? tool : rev2Tool])
    }),
    http.put(endpoint(`/projects/${project.id}/tools/${tool.id}`), async ({ request }) => {
      const body = (await request.json()) as { expectedRevision: number; name: string }
      expect(body).toMatchObject({ expectedRevision: 1, name: '변경한 이름' })
      revision = 2
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
        { status: 409 },
      )
    }),
  )
  const { queryClient, input } = show('/tools')
  await waitForProjects(queryClient, user.id)
  await input.click(await screen.findByRole('button', { name: tool.name }))
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    '다른 곳에서 변경했습니다. 입력을 확인하고 최신 내용을 불러오세요.',
  )
  await waitFor(() => expect(listRequests).toBe(2))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  await input.click(screen.getByRole('button', { name: '취소' }))
  await input.click(await screen.findByRole('button', { name: rev2Tool.name }))
  expect(screen.getByLabelText('이름')).toHaveValue(rev2Tool.name)
})

test('TC 편집은 연 시점 리비전으로 저장한다', async () => {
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
  const { queryClient, input } = show('/tcs')
  await waitForProjects(queryClient, user.id)
  await input.click(await screen.findByRole('button', { name: item.name }))
  expect(await screen.findByRole('heading', { name: 'TC 편집', level: 2 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  revision = 2
  refocus()
  await waitFor(() => expect(listRequests).toBe(2))
  await waitFor(() => expect(detailRequests).toBe(2))
  await waitFor(() =>
    expect(queryClient.getQueryData<CaseOutput>(['test-case', user.id, project.id, item.id])?.revision).toBe(2),
  )
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ expectedRevision: 1, name: '변경한 이름' })
})

test('TC 편집 중 목록과 상세 재조회가 모두 실패해도 입력을 유지하고 닫으면 목록 실패 안내를 보여 준다', async () => {
  let failure = false
  let listRequests = 0
  let detailRequests = 0
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), async () => {
      listRequests += 1
      if (!failure) return HttpResponse.json([item])
      await held.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async () => {
      detailRequests += 1
      if (!failure) return HttpResponse.json(caseOutput)
      await held.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input } = show('/tcs')
  await waitForProjects(queryClient, user.id)
  await input.click(await screen.findByRole('button', { name: item.name }))
  expect(await screen.findByRole('heading', { name: 'TC 편집', level: 2 })).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  failure = true
  refocus()
  await waitFor(() => expect(listRequests).toBe(2))
  await waitFor(() => expect(detailRequests).toBe(2))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  held.release()
  await waitFor(() => expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.status).toBe('error'))
  await waitFor(() =>
    expect(queryClient.getQueryState(['test-case', user.id, project.id, item.id])?.status).toBe('error'),
  )
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByRole('heading', { name: 'TC 편집', level: 2 })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '취소' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(screen.queryByRole('heading', { name: 'TC 편집', level: 2 })).not.toBeInTheDocument()
})

test('TC 상세 재조회가 접근 거절이면 편집 폼을 숨기고 오류를 보여 준다', async () => {
  let forbidden = false
  let detailRequests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([item])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => {
      detailRequests += 1
      if (!forbidden) return HttpResponse.json(caseOutput)
      return HttpResponse.json<ContractError>(
        { code: 'FORBIDDEN', reason: 'Forbidden', retryable: false },
        { status: 403 },
      )
    }),
  )
  const { queryClient, input } = show('/tcs')
  await waitForProjects(queryClient, user.id)
  await input.click(await screen.findByRole('button', { name: item.name }))
  expect(await screen.findByRole('heading', { name: 'TC 편집', level: 2 })).toBeVisible()
  forbidden = true
  refocus()
  await waitFor(() => expect(detailRequests).toBe(2))
  expect(await screen.findByRole('alert')).toHaveTextContent('이 화면에 접근할 권한이 없습니다.')
  expect(screen.queryByRole('heading', { name: 'TC 편집', level: 2 })).not.toBeInTheDocument()
  expect(screen.queryByLabelText('이름')).not.toBeInTheDocument()
})
