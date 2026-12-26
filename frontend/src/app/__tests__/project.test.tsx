import '@testing-library/jest-dom/vitest'

import { focusManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type {
  CaseDetail,
  CatalogItem,
  ContractError,
  CurrentUser,
  ProjectView,
  Proposal,
  ProposalList,
  ToolDetail,
} from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { caseRunHandlers } from '@/test/case-runs'
import { connectedEnvironment, environmentHandler, noWorkload, workloadHandler } from '@/test/environment'
import { helpHtml } from '@/test/help-html'
import { holdRequest } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'
import { setViewportWidth } from '@/test/setup'
import { waitForProjects } from '@/test/wait-for-projects'

const endpoint = (path: string) => `*/api/v1/console${path}`
const member: CurrentUser = {
  id: '11111111-1111-4111-8111-111111111111',
  email: 'writer@example.org',
  role: 'user',
  isAdmin: false,
  allProjectsAccess: false,
  accessibleProjects: [],
  adminCounts: null,
}
const admin: CurrentUser = {
  id: '22222222-2222-4222-8222-222222222222',
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}
const projectA: ProjectView = { id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', key: 'QA', name: '프로젝트 A', tcCount: 1 }
const projectB: ProjectView = { id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', key: 'QB', name: '프로젝트 B', tcCount: 1 }
const missingKey = 'NOACCESS'
const missingId = 'ffffffff-ffff-4fff-8fff-ffffffffffff'
const proposalId = 'c4d650f6-4438-47c0-be1b-1b3a5ca4137e'
const targetId = '89dc1ad3-9ef5-4299-9da8-7d0f32c09a70'
const itemId = '33333333-3333-4333-8333-333333333333'
const proposal: Proposal = {
  proposalId,
  proposalKey: 'P-18',
  projectId: projectB.id,
  submitterKind: 'author_agent',
  originRoundId: null,
  entity: 'tool',
  operation: 'create',
  targetId: null,
  targetKey: null,
  baseRevision: null,
  name: '브라우저',
  reason: '화면을 확인합니다.',
  submittedAt: '2026-12-16T00:00:00Z',
  state: 'pending',
  canDecide: true,
  base: null,
  current: null,
  replacement: { name: '브라우저' },
}
const caseA: CatalogItem = {
  categoryIds: [],
  categories: [],
  id: '44444444-4444-4444-8444-444444444444',
  key: 'QA-001',
  name: 'A 검사',
  revision: 1,
  tools: [],
  updatedAt: '2026-12-16T04:00:00Z',
}
const caseB: CatalogItem = {
  categoryIds: [],
  categories: [],
  id: '55555555-5555-4555-8555-555555555555',
  key: 'QB-001',
  name: 'B 검사',
  revision: 1,
  tools: [],
  updatedAt: '2026-12-16T04:00:00Z',
}
const caseOutput: CaseDetail = {
  categoryIds: [],
  categories: [],
  savedByEmail: member.email,
  savedAt: '2026-12-16T04:00:00Z',
  id: caseB.id,
  key: caseB.key,
  name: '리비전 검사',
  revision: caseB.revision,
  outlineMarkdown: '개요 내용',
  exclusiveRun: false,
  steps: [{ stepNo: 1, title: '첫 단계', bodyMarkdown: '단계 내용' }],
  toolIds: [],
}
const toolOutput: ToolDetail = {
  savedByEmail: member.email,
  savedAt: '2026-12-16T04:00:00Z',
  id: caseB.id,
  key: caseB.key,
  name: '도구 리비전',
  revision: caseB.revision,
  purpose: '화면 확인',
  requiresBrowserSession: false,
  bodyMarkdown: '사용 방법',
}

const server = setupServer(
  inboxHandler,
  workloadHandler,
  ...caseRunHandlers,
  environmentHandler,
  http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),

  http.get(endpoint('/projects/:id/execution-view'), () =>
    HttpResponse.json({ screen: 'S4', canWriteRounds: true, rounds: [] }),
  ),
  http.get(endpoint('/me'), () => HttpResponse.json(member)),
  http.get(endpoint('/projects'), () => HttpResponse.json([projectA, projectB])),
  http.get(endpoint(`/projects/${projectA.id}/test-cases`), () => HttpResponse.json([])),
  http.get(endpoint(`/projects/${projectB.id}/test-cases`), () => HttpResponse.json([])),
  http.get(endpoint(`/projects/${projectA.id}/tools`), () => HttpResponse.json([])),
  http.get(endpoint(`/projects/${projectB.id}/tools`), () => HttpResponse.json([])),
  http.get(endpoint(`/projects/${projectA.id}/proposals`), () => HttpResponse.json<ProposalList>({ items: [] })),
  http.get(endpoint(`/projects/${projectB.id}/proposals`), () => HttpResponse.json<ProposalList>({ items: [] })),
  http.get(endpoint('/admin/projects'), () => HttpResponse.json([])),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  server.resetHandlers()
  sessionStorage.clear()
  localStorage.clear()
  setViewportWidth(1024)
})
afterAll(() => {
  server.close()
  vi.unstubAllGlobals()
})

function show(
  path: string,
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
  userId = member.id,
) {
  sessionStorage.setItem('qarness-web:tab-user', userId)
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  const input = userEvent.setup()
  const view = render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { queryClient, router, input, view }
}

async function chooseProject(input: ReturnType<typeof userEvent.setup>, currentLabel: string, next: ProjectView) {
  await input.click(screen.getByRole('button', { name: currentLabel }))
  const menu = await screen.findByRole('menu')
  await input.click(within(menu).getByRole('menuitemradio', { name: next.name }))
}

/** 읽어 둔 값이 1분 넘게 지난 것으로 본다. */
function passOneMinute() {
  const later = Date.now() + 60_000
  vi.spyOn(Date, 'now').mockReturnValue(later)
}

const openMenu = (input: ReturnType<typeof userEvent.setup>, name: string) =>
  input.click(within(screen.getByRole('navigation', { name: '사이드바' })).getByRole('link', { name }))

function storageKey(userId: string) {
  return `qarness-web:project:${userId}`
}

test('프로젝트 B를 고르면 TC·제안·Tool이 모두 B를 요청하고 A는 요청하지 않는다', async () => {
  const requests: string[] = []
  server.use(
    http.get(endpoint(`/projects/${projectA.id}/test-cases`), () => {
      requests.push('A test-cases')
      return HttpResponse.json([])
    }),
    http.get(endpoint(`/projects/${projectA.id}/tools`), () => {
      requests.push('A tools')
      return HttpResponse.json([])
    }),
    http.get(endpoint(`/projects/${projectA.id}/proposals`), () => {
      requests.push('A proposals')
      return HttpResponse.json<ProposalList>({ items: [] })
    }),
    http.get(endpoint(`/projects/${projectB.id}/test-cases`), () => {
      requests.push('B test-cases')
      return HttpResponse.json([])
    }),
    http.get(endpoint(`/projects/${projectB.id}/tools`), () => {
      requests.push('B tools')
      return HttpResponse.json([])
    }),
    http.get(endpoint(`/projects/${projectB.id}/proposals`), () => {
      requests.push('B proposals')
      return HttpResponse.json<ProposalList>({ items: [] })
    }),
  )
  const { queryClient, router, input } = show(`/tcs?project=${missingKey}`)
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
  expect(requests).toEqual([])

  await chooseProject(input, '프로젝트 선택', projectB)
  expect(await screen.findByRole('heading', { name: '이 프로젝트에 TC가 없습니다.' })).toBeVisible()
  expect(router.state.location.pathname).toBe('/tcs')
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(projectB.key)
  expect(screen.getByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  expect(requests).toEqual(['B test-cases'])
  expect(localStorage.getItem(storageKey(member.id))).toBe(projectB.id)

  const nav = screen.getByRole('navigation', { name: '사이드바' })
  expect(within(nav).getByRole('link', { name: '제안' })).toHaveAttribute('href', '/proposals')
  await input.click(within(nav).getByRole('link', { name: '제안' }))
  expect(await screen.findByRole('heading', { name: '대기 중인 제안이 없습니다.' })).toBeVisible()
  expect(requests).toEqual(['B test-cases', 'B proposals'])

  await input.click(within(nav).getByRole('link', { name: 'Tool' }))
  expect(await screen.findByRole('heading', { name: '등록된 Tool이 없습니다' })).toBeVisible()
  expect(requests).toEqual(['B test-cases', 'B proposals', 'B tools'])
})

test.each([
  {
    kind: 'TC',
    path: `/tcs?project=${missingKey}`,
    title: 'TC 목록',
    empty: '이 프로젝트에 TC가 없습니다.',
    material: (id: string) => `/projects/${id}/test-cases`,
  },
  {
    kind: '제안',
    path: `/proposals?project=${missingId}`,
    title: '제안',
    empty: '대기 중인 제안이 없습니다.',
    material: (id: string) => `/projects/${id}/proposals`,
  },
])(
  '권한 없는 $kind 주소는 안내만 보이고 자료를 요청하지 않으며 저장 값을 유지하다가 프로젝트를 고르면 목록을 보인다',
  async ({ path, title, empty, material }) => {
    localStorage.setItem(storageKey(member.id), projectA.id)
    const requested: string[] = []
    const suffix = material(projectA.id).split('/').at(-1) ?? ''
    server.use(
      http.get(new RegExp(`/api/v1/console/projects/[^/]+/${suffix}$`), ({ request }) => {
        const url = new URL(request.url)
        requested.push(url.pathname.replace('/api/v1/console', ''))
        return HttpResponse.json(path.startsWith('/tcs') ? [] : { items: [] })
      }),
    )
    const { queryClient, router, input } = show(path)
    await waitForProjects(queryClient, member.id)
    expect(await screen.findByRole('heading', { name: title, level: 1 })).toBeVisible()
    expect(await screen.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
    expect(screen.getByText('사이드바에서 다른 프로젝트를 선택하세요.')).toBeVisible()
    expect(screen.getByRole('button', { name: '프로젝트 선택' })).toBeVisible()
    expect(requested).toEqual([])
    expect(localStorage.getItem(storageKey(member.id))).toBe(projectA.id)

    await chooseProject(input, '프로젝트 선택', projectA)
    expect(await screen.findByRole('heading', { name: empty })).toBeVisible()
    expect(router.state.location.pathname).toBe(path.split('?')[0])
    expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(
      path.startsWith('/tcs') ? projectA.key : projectA.id,
    )
    expect(requested).toEqual([material(projectA.id)])
  },
)

test('다시 그려도 마지막 프로젝트를 유지하고 다른 사용자나 없는 저장 값은 첫 프로젝트를 쓴다', async () => {
  const requested: string[] = []
  server.use(
    http.get(endpoint(`/projects/${projectA.id}/test-cases`), () => {
      requested.push(projectA.id)
      return HttpResponse.json([])
    }),
    http.get(endpoint(`/projects/${projectB.id}/test-cases`), () => {
      requested.push(projectB.id)
      return HttpResponse.json([])
    }),
  )
  const first = show('/tcs')
  await waitForProjects(first.queryClient, member.id)
  expect(await screen.findByRole('heading', { name: '이 프로젝트에 TC가 없습니다.' })).toBeVisible()
  expect(screen.getByRole('button', { name: `${projectA.name} · 프로젝트 선택` })).toBeVisible()
  await chooseProject(first.input, `${projectA.name} · 프로젝트 선택`, projectB)
  await waitFor(() => expect(localStorage.getItem(storageKey(member.id))).toBe(projectB.id))
  expect(await screen.findByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  expect(new URLSearchParams(first.router.state.location.searchStr).get('project')).toBe(projectB.key)
  first.view.unmount()
  cleanup()

  requested.length = 0
  const second = show('/tcs')
  await waitForProjects(second.queryClient, member.id)
  expect(await screen.findByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  expect(requested).toEqual([projectB.id])
  second.view.unmount()
  cleanup()

  const other: CurrentUser = { ...member, id: '66666666-6666-4666-8666-666666666666', email: 'other@example.org' }
  server.use(http.get(endpoint('/me'), () => HttpResponse.json(other)))
  requested.length = 0
  const third = show('/tcs', undefined, other.id)
  await waitForProjects(third.queryClient, other.id)
  expect(await screen.findByRole('button', { name: `${projectA.name} · 프로젝트 선택` })).toBeVisible()
  expect(requested).toEqual([projectA.id])
  expect(localStorage.getItem(storageKey(member.id))).toBe(projectB.id)
  third.view.unmount()
  cleanup()

  server.use(http.get(endpoint('/me'), () => HttpResponse.json(member)))
  localStorage.setItem(storageKey(member.id), missingId)
  requested.length = 0
  const fourth = show('/tcs')
  await waitForProjects(fourth.queryClient, member.id)
  expect(await screen.findByRole('button', { name: `${projectA.name} · 프로젝트 선택` })).toBeVisible()
  expect(requested).toEqual([projectA.id])
})

test('제안 목록과 제안 상세, TC 상세 화면에서 프로젝트를 바꾸면 조건에 맞는 목록으로 간다', async () => {
  const listRequests: string[] = []
  server.use(
    http.get(endpoint(`/projects/${projectA.id}/proposals`), ({ request }) => {
      listRequests.push(`A:${new URL(request.url).search}`)
      return HttpResponse.json<ProposalList>({ items: [] })
    }),
    http.get(endpoint(`/projects/${projectB.id}/proposals`), ({ request }) => {
      listRequests.push(`B:${new URL(request.url).search}`)
      return HttpResponse.json<ProposalList>({ items: [] })
    }),
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(proposal)),
    http.get(endpoint(`/projects/${projectB.id}/test-cases/${itemId}`), ({ request }) => {
      expect(new URL(request.url).searchParams.get('rev')).toBe('2')
      return HttpResponse.json(caseOutput)
    }),
    http.get(endpoint(`/projects/${projectA.id}/test-cases`), () => HttpResponse.json([])),
  )

  const list = show(
    `/proposals?project=${projectB.id}&tab=decided&entity=tc&submitterKind=review_agent&targetId=${targetId}`,
  )
  await waitForProjects(list.queryClient, member.id)
  await screen.findByText('결정된 제안이 없습니다.')
  await chooseProject(list.input, `${projectB.name} · 프로젝트 선택`, projectA)
  await waitFor(() => expect(list.router.state.location.pathname).toBe('/proposals'))
  const listParams = new URLSearchParams(list.router.state.location.searchStr)
  expect(listParams.get('project')).toBe(projectA.id)
  expect(listParams.get('tab')).toBe('decided')
  expect(listParams.get('entity')).toBe('tc')
  expect(listParams.get('submitterKind')).toBe('review_agent')
  expect(listParams.has('targetId')).toBe(false)
  await waitFor(() => expect(listRequests.some((entry) => entry.startsWith('A:'))).toBe(true))
  list.view.unmount()
  cleanup()

  const detail = show(
    `/proposals/${proposalId}?project=${projectB.id}&tab=decided&entity=tool&submitterKind=author_agent&targetId=${targetId}`,
  )
  await waitForProjects(detail.queryClient, member.id)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  await chooseProject(detail.input, `${projectB.name} · 프로젝트 선택`, projectA)
  await waitFor(() => expect(detail.router.state.location.pathname).toBe('/proposals'))
  const detailParams = new URLSearchParams(detail.router.state.location.searchStr)
  expect(detailParams.get('project')).toBe(projectA.id)
  expect(detailParams.get('tab')).toBe('decided')
  expect(detailParams.get('entity')).toBe('tool')
  expect(detailParams.get('submitterKind')).toBe('author_agent')
  expect(detailParams.has('targetId')).toBe(false)
  detail.view.unmount()
  cleanup()

  const revision = show(`/tcs/${itemId}?projectId=${projectB.id}&rev=2`)
  await waitForProjects(revision.queryClient, member.id)
  expect(await screen.findByRole('heading', { name: caseOutput.name })).toBeVisible()
  await chooseProject(revision.input, `${projectB.name} · 프로젝트 선택`, projectA)
  await waitFor(() => expect(revision.router.state.location.pathname).toBe('/tcs'))
  const revisionParams = new URLSearchParams(revision.router.state.location.searchStr)
  expect([...revisionParams.keys()]).toEqual(['project'])
  expect(revisionParams.get('project')).toBe(projectA.key)
  expect(await screen.findByRole('heading', { name: '이 프로젝트에 TC가 없습니다.' })).toBeVisible()
})

test('주소로 B에 들어갔다가 A를 고르고 뒤로 가면 B의 자료가 다시 보인다', async () => {
  server.use(
    http.get(endpoint(`/projects/${projectA.id}/test-cases`), () => HttpResponse.json([caseA])),
    http.get(endpoint(`/projects/${projectB.id}/test-cases`), () => HttpResponse.json([caseB])),
  )
  const { queryClient, router, input } = show(`/tcs?project=${projectB.key}`)
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByRole('link', { name: caseB.name })).toBeVisible()
  await chooseProject(input, `${projectB.name} · 프로젝트 선택`, projectA)
  expect(await screen.findByRole('link', { name: caseA.name })).toBeVisible()
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(projectA.key)
  act(() => router.history.back())
  expect(await screen.findByRole('link', { name: caseB.name })).toBeVisible()
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(projectB.key)
})

test('좁은 화면에서 전환 목록을 키보드로 열어 이동하고 Esc로 닫으면 초점이 돌아오며 시트 프로젝트 목록은 Esc와 선택 동작이 다르다', async () => {
  setViewportWidth(640)
  const { queryClient, input } = show('/inbox')
  await waitForProjects(queryClient, member.id)
  const location = await screen.findByRole('button', { name: '현재 위치 받은 일 · 화면 전환' })
  act(() => location.focus())
  await input.keyboard('{Enter}')
  const menu = await screen.findByRole('menu')
  expect(within(menu).getByRole('menuitem', { name: '홈' })).toHaveFocus()
  await input.keyboard('{ArrowDown}')
  await input.keyboard('{ArrowDown}')
  expect(within(menu).getByRole('menuitem', { name: '회차' })).toHaveFocus()
  await input.keyboard('{Enter}')
  expect(await screen.findByRole('heading', { name: '회차' })).toBeVisible()
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()

  const roundsLocation = screen.getByRole('button', { name: '현재 위치 회차 · 화면 전환' })
  act(() => roundsLocation.focus())
  await input.keyboard('{Enter}')
  await screen.findByRole('menu')
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument())
  expect(roundsLocation).toHaveFocus()

  await input.click(screen.getByRole('button', { name: '사이드바 펼치기' }))
  const sheet = await screen.findByRole('dialog', { name: '사이드바' })
  const projectButton = within(sheet).getByRole('button', { name: `${projectA.name} · 프로젝트 선택` })
  await input.click(projectButton)
  await screen.findByRole('menu')
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument())
  expect(screen.getByRole('dialog', { name: '사이드바' })).toBeVisible()

  await input.click(within(sheet).getByRole('button', { name: `${projectA.name} · 프로젝트 선택` }))
  const sheetMenu = await screen.findByRole('menu')
  await input.click(within(sheetMenu).getByRole('menuitemradio', { name: projectB.name }))
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '사이드바' })).not.toBeInTheDocument())
  const railButton = await screen.findByRole('button', { name: `${projectB.name} · 프로젝트 선택` })
  expect(railButton).toBeVisible()
  act(() => railButton.focus())
  expect(await screen.findByRole('tooltip')).toHaveTextContent(projectB.name)
})

test('프로젝트 메뉴가 닫힐 때 화면을 넓혀도 선택을 적용하고 다시 좁히면 사이드바를 열 수 있다', async () => {
  setViewportWidth(640)
  const { queryClient, input } = show('/inbox')
  await waitForProjects(queryClient, member.id)
  await input.click(await screen.findByRole('button', { name: '사이드바 펼치기' }))
  const sheet = await screen.findByRole('dialog', { name: '사이드바' })
  await input.click(within(sheet).getByRole('button', { name: `${projectA.name} · 프로젝트 선택` }))
  const menu = await screen.findByRole('menu')
  act(() => {
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: projectB.name }))
    setViewportWidth(1280)
  })

  expect(await screen.findByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  expect(sheet).not.toBeInTheDocument()
  act(() => setViewportWidth(640))
  await input.click(screen.getByRole('button', { name: '사이드바 펼치기' }))
  await screen.findByRole('dialog', { name: '사이드바' })
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '사이드바' })).not.toBeInTheDocument())
  await input.keyboard('{Control>}b{/Control}')
  expect(await screen.findByRole('dialog', { name: '사이드바' })).toBeVisible()
})

test('프로젝트 목록을 불러오지 못하면 다시 시도는 목록만 한 번 더 읽고 빈 목록과 관리자 관리 링크를 보여 준다', async () => {
  let projectRequests = 0
  let materialRequests = 0
  server.use(
    http.get(endpoint('/projects'), () => {
      projectRequests += 1
      return HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
        { status: 503 },
      )
    }),
    http.get(endpoint(`/projects/${projectA.id}/test-cases`), () => {
      materialRequests += 1
      return HttpResponse.json([])
    }),
    http.get(endpoint(`/projects/${projectB.id}/test-cases`), () => {
      materialRequests += 1
      return HttpResponse.json([])
    }),
  )
  const failed = show('/tcs')
  await waitFor(() => expect(projectRequests).toBe(1))
  const button = await screen.findByRole('button', { name: '프로젝트 선택' })
  await failed.input.click(button)
  const menu = await screen.findByRole('menu')
  expect(within(menu).getByText('프로젝트 목록을 불러오지 못했습니다.')).toBeVisible()
  expect(materialRequests).toBe(0)
  await failed.input.click(within(menu).getByRole('menuitem', { name: '다시 시도' }))
  await waitFor(() => expect(projectRequests).toBe(2))
  expect(materialRequests).toBe(0)
  failed.view.unmount()
  cleanup()

  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(admin)),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
  )
  const manager = show('/inbox', undefined, admin.id)
  await waitForProjects(manager.queryClient, admin.id)
  await manager.input.click(await screen.findByRole('button', { name: '프로젝트 선택' }))
  const managerMenu = await screen.findByRole('menu')
  expect(within(managerMenu).getByText('프로젝트가 아직 없습니다.')).toBeVisible()
  expect(within(managerMenu).getByRole('menuitem', { name: '프로젝트 관리' })).toHaveAttribute(
    'href',
    '/admin/projects',
  )
  manager.view.unmount()
  cleanup()

  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(member)),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
  )
  const user = show('/inbox')
  await waitForProjects(user.queryClient, member.id)
  await user.input.click(await screen.findByRole('button', { name: '프로젝트 선택' }))
  const userMenu = await screen.findByRole('menu')
  expect(
    within(userMenu).getByText('참여한 프로젝트가 없습니다. 관리자에게 프로젝트 접근 권한을 요청하세요.'),
  ).toBeVisible()
  expect(within(userMenu).queryByRole('menuitem', { name: '프로젝트 관리' })).not.toBeInTheDocument()
})

test('상단 화면 전환 목록은 사이드바와 같은 순서로 링크를 보여 주고 현재 메뉴와 도움말을 구분한다', async () => {
  const memberItems = [
    '홈',
    '받은 일',
    '회차',
    '제안',
    'TC',
    'Tool',
    '실행 환경',
    '프로바이더',
    'Agent 프로필',
    '계정 설정',
  ]
  const first = show(`/tcs?project=${projectB.key}`)
  await waitForProjects(first.queryClient, member.id)
  await first.input.click(await screen.findByRole('button', { name: '현재 위치 TC · 화면 전환' }))
  const memberMenu = await screen.findByRole('menu')
  const memberLinks = within(memberMenu).getAllByRole('menuitem')
  expect(memberLinks.map((item) => item.textContent?.trim())).toEqual(memberItems)
  expect(memberLinks.map((item) => item.getAttribute('href'))).toEqual([
    '/',
    '/inbox',
    '/rounds',
    '/proposals',
    '/tcs',
    '/tools',
    '/environment',
    '/environment/providers',
    '/environment/profiles',
    '/account',
  ])
  expect(within(memberMenu).getByRole('menuitem', { name: 'TC' })).toHaveAttribute('aria-current', 'page')
  expect(
    within(memberMenu)
      .getAllByRole('menuitem')
      .filter((item) => item.hasAttribute('aria-current')),
  ).toHaveLength(1)
  first.view.unmount()
  cleanup()

  server.use(http.get(endpoint('/me'), () => HttpResponse.json(admin)))
  const second = show('/inbox', undefined, admin.id)
  await waitForProjects(second.queryClient, admin.id)
  await second.input.click(await screen.findByRole('button', { name: '현재 위치 받은 일 · 화면 전환' }))
  const adminMenu = await screen.findByRole('menu')
  const adminLinks = within(adminMenu).getAllByRole('menuitem')
  expect(adminLinks.map((item) => item.textContent?.trim())).toEqual([
    ...memberItems,
    '프로젝트',
    '사용자',
    '권한',
    '감사 기록',
    '시스템 정보',
  ])
  expect(within(adminMenu).getByRole('menuitem', { name: '받은 일' })).toHaveAttribute('aria-current', 'page')
  second.view.unmount()
  cleanup()

  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(member)),
    http.get('*/settings/help', () => HttpResponse.html(helpHtml)),
  )
  const help = show('/settings/help')
  await waitForProjects(help.queryClient, member.id)
  await help.input.click(await screen.findByRole('button', { name: '현재 위치 도움말 · 화면 전환' }))
  const helpMenu = await screen.findByRole('menu')
  expect(
    within(helpMenu)
      .getAllByRole('menuitem')
      .filter((item) => item.hasAttribute('aria-current')),
  ).toHaveLength(0)
})

test('제안 화면에서 targetId를 유지한 채 프로젝트를 바꾸고 뒤로·앞으로 가도 요청 짝이 주소와 맞고 없는 프로젝트를 떠나면 자료를 요청하지 않는다', async () => {
  const proposalRequests: { project: string; targetId: string | null }[] = []
  server.use(
    http.get(/\/api\/v1\/console\/projects\/[^/]+\/proposals$/, ({ request }) => {
      const url = new URL(request.url)
      proposalRequests.push({ project: url.pathname.split('/')[5] ?? '', targetId: url.searchParams.get('targetId') })
      return HttpResponse.json<ProposalList>({ items: [] })
    }),
  )
  const { queryClient, router, input, view } = show(
    `/proposals?project=${projectB.id}&tab=decided&entity=tc&submitterKind=review_agent&targetId=${targetId}`,
  )
  await waitForProjects(queryClient, member.id)
  await screen.findByText('결정된 제안이 없습니다.')

  proposalRequests.length = 0
  await chooseProject(input, `${projectB.name} · 프로젝트 선택`, projectA)
  await waitFor(() => expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(projectA.id))
  await waitFor(() => expect(proposalRequests.some((item) => item.project === projectA.id)).toBe(true))
  expect(proposalRequests.every((item) => item.project === projectA.id && item.targetId === null)).toBe(true)

  proposalRequests.length = 0
  act(() => router.history.back())
  await waitFor(() => expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(projectB.id))
  await waitFor(() => expect(proposalRequests.some((item) => item.project === projectB.id)).toBe(true))
  expect(proposalRequests.every((item) => item.project === projectB.id)).toBe(true)
  expect(proposalRequests.some((item) => item.targetId === targetId)).toBe(true)

  proposalRequests.length = 0
  act(() => router.history.forward())
  await waitFor(() => expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(projectA.id))
  await waitFor(() => expect(proposalRequests.some((item) => item.project === projectA.id)).toBe(true))
  expect(proposalRequests.every((item) => item.project === projectA.id && item.targetId === null)).toBe(true)
  view.unmount()
  cleanup()

  for (const path of [`/tcs?project=${missingKey}`, `/proposals?project=${missingId}`]) {
    server.resetHandlers()
    const materialRequests: string[] = []
    server.use(
      http.get(/\/api\/v1\/console\/projects\/[^/]+\/(test-cases|tools|proposals)$/, ({ request }) => {
        const pathname = new URL(request.url).pathname
        materialRequests.push(pathname)
        return HttpResponse.json(pathname.endsWith('/proposals') ? { items: [] } : [])
      }),
    )
    const current = show(path)
    await waitForProjects(current.queryClient, member.id)
    expect(await screen.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
    materialRequests.length = 0
    await current.input.click(
      within(screen.getByRole('navigation', { name: '사이드바' })).getByRole('link', { name: '받은 일' }),
    )
    expect(await screen.findByRole('heading', { name: '받은 일' })).toBeVisible()
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(materialRequests).toEqual([])
    current.view.unmount()
    cleanup()
  }
})

test.each([
  `/TCS?project=${missingKey}`,
  `/Tools/${itemId}?projectId=${missingId}`,
  `/tools?project=${missingKey}`,
  `/Proposals?project=${missingId}`,
])('대소문자가 다른 주소 %s도 없는 프로젝트 안내를 보이고 자료를 요청하지 않는다', async (path) => {
  const materialRequests: string[] = []
  server.use(
    http.get(/\/api\/v1\/console\/projects\/[^/]+\/(test-cases|tools|proposals)$/, ({ request }) => {
      const pathname = new URL(request.url).pathname
      materialRequests.push(pathname)
      return HttpResponse.json(pathname.endsWith('/proposals') ? { items: [] } : [])
    }),
  )
  const { queryClient } = show(path)
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
  expect(screen.getByText('사이드바에서 다른 프로젝트를 선택하세요.')).toBeVisible()
  expect(screen.getByRole('button', { name: '프로젝트 선택' })).toBeVisible()
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(materialRequests).toEqual([])
})

test('다른 탭에서 저장 값이 바뀌어도 이 탭의 프로젝트와 요청은 그대로다', async () => {
  localStorage.setItem(storageKey(member.id), projectA.id)
  const requests: string[] = []
  server.use(
    http.get(endpoint(`/projects/${projectA.id}/test-cases`), () => {
      requests.push('A')
      return HttpResponse.json([])
    }),
    http.get(endpoint(`/projects/${projectB.id}/test-cases`), () => {
      requests.push('B')
      return HttpResponse.json([])
    }),
  )
  const { queryClient, input } = show('/inbox')
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByRole('button', { name: `${projectA.name} · 프로젝트 선택` })).toBeVisible()

  localStorage.setItem(storageKey(member.id), projectB.id)
  act(() => {
    window.dispatchEvent(new StorageEvent('storage', { key: storageKey(member.id), newValue: projectB.id }))
  })
  await input.click(within(screen.getByRole('navigation', { name: '사이드바' })).getByRole('link', { name: 'TC' }))
  expect(await screen.findByRole('heading', { name: '이 프로젝트에 TC가 없습니다.' })).toBeVisible()
  expect(screen.getByRole('button', { name: `${projectA.name} · 프로젝트 선택` })).toBeVisible()
  expect(requests).toEqual(['A'])
})

test('상세 주소는 project가 있으면 그 프로젝트를, 없으면 projectId 프로젝트를 연다', async () => {
  server.use(
    http.get(endpoint(`/projects/${projectA.id}/test-cases/${itemId}`), () => HttpResponse.json(caseOutput)),
    http.get(endpoint(`/projects/${projectB.id}/test-cases/${itemId}`), () => HttpResponse.json(caseOutput)),
    http.get(endpoint(`/projects/${projectA.id}/tools/${itemId}`), () => HttpResponse.json(toolOutput)),
    http.get(endpoint(`/projects/${projectB.id}/tools/${itemId}`), () => HttpResponse.json(toolOutput)),
  )
  for (const [path, heading, picked] of [
    [`/tcs/${itemId}?project=${projectA.key}&projectId=${projectB.id}&rev=2`, caseOutput.name, projectA],
    [`/tools/${itemId}?project=${projectA.key}&projectId=${projectB.id}&rev=2`, toolOutput.name, projectA],
    [`/tcs/${itemId}?projectId=${projectB.id}&rev=2`, caseOutput.name, projectB],
    [`/tools/${itemId}?projectId=${projectB.id}&rev=2`, toolOutput.name, projectB],
  ] as const) {
    const { queryClient, view } = show(path)
    await waitForProjects(queryClient, member.id)
    expect(await screen.findByRole('heading', { name: heading })).toBeVisible()
    expect(screen.getByRole('button', { name: `${picked.name} · 프로젝트 선택` })).toBeVisible()
    await waitFor(() => expect(localStorage.getItem(storageKey(member.id))).toBe(picked.id))
    view.unmount()
    cleanup()
    localStorage.clear()
  }
})

test('목록을 읽은 지 1분이 지난 뒤 목록 화면에 들어가면 빠지거나 늘어난 프로젝트가 메뉴에 반영된다', async () => {
  const projectC: ProjectView = {
    id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    key: 'QC',
    name: '프로젝트 C',
    tcCount: 0,
  }
  let listed = [projectA, projectB]
  let projectRequests = 0
  server.use(
    http.get(endpoint('/projects'), () => {
      projectRequests += 1
      return HttpResponse.json(listed)
    }),
  )
  localStorage.setItem(storageKey(member.id), projectB.id)
  const { queryClient, input } = show('/inbox')
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  expect(projectRequests).toBe(1)

  listed = [projectA, projectC]
  passOneMinute()
  await openMenu(input, 'TC')
  await waitFor(() => expect(projectRequests).toBe(2))
  const button = await screen.findByRole('button', { name: `${projectA.name} · 프로젝트 선택` })
  await input.click(button)
  const menu = await screen.findByRole('menu')
  expect(
    within(menu)
      .getAllByRole('menuitemradio')
      .map((item) => item.textContent?.trim()),
  ).toEqual([projectA.name, projectC.name])
})

test('방금 읽은 세션과 프로젝트 목록은 화면을 옮길 때 다시 읽지 않고 창으로 돌아오면 바로 읽는다', async () => {
  const reads = { me: 0, projects: 0 }
  server.use(
    http.get(endpoint('/me'), () => {
      reads.me += 1
      return HttpResponse.json(member)
    }),
    http.get(endpoint('/projects'), () => {
      reads.projects += 1
      return HttpResponse.json([projectA, projectB])
    }),
  )
  const { queryClient, input } = show('/tcs', new QueryClient())
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByRole('heading', { name: '이 프로젝트에 TC가 없습니다.' })).toBeVisible()
  const first = { ...reads }
  expect(first.projects).toBe(1)

  await openMenu(input, 'Tool')
  expect(await screen.findByRole('heading', { name: '등록된 Tool이 없습니다' })).toBeVisible()
  await openMenu(input, 'TC')
  expect(await screen.findByRole('heading', { name: '이 프로젝트에 TC가 없습니다.' })).toBeVisible()
  expect(reads).toEqual(first)

  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
  focusManager.setFocused(undefined)
  await waitFor(() => expect(reads).toEqual({ me: first.me + 1, projects: first.projects + 1 }))
})

test('화면을 옮겨 조회가 권한으로 거절되면 바로 세션을 다시 읽어 관리자 메뉴를 거둔다', async () => {
  let current = admin
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(current)),
    http.get(endpoint('/users'), () =>
      HttpResponse.json<ContractError>({ code: 'FORBIDDEN', reason: 'Forbidden', retryable: false }, { status: 403 }),
    ),
  )
  const { queryClient, input } = show('/tcs', undefined, admin.id)
  await waitForProjects(queryClient, admin.id)
  current = { ...admin, role: 'user', isAdmin: false, adminCounts: null }
  await openMenu(input, '사용자')
  const nav = screen.getByRole('navigation', { name: '사이드바' })
  await waitFor(() => expect(within(nav).queryByRole('link', { name: '감사 기록' })).not.toBeInTheDocument())
})

test('접근을 잃은 프로젝트의 조회가 거절되면 바로 프로젝트 목록과 작업 합계, 세션을 다시 읽는다', async () => {
  let listed = [projectA, projectB]
  const held = holdRequest()
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json(listed)),
    http.get(endpoint('/me'), () => HttpResponse.json({ ...member, accessibleProjects: listed })),
    http.get(endpoint('/me/daemon'), () => HttpResponse.json(connectedEnvironment)),
    // 접근 범위가 바뀌어도 개인 순번과 작업 버전은 그대로다.
    http.get(endpoint('/me/workload'), () =>
      HttpResponse.json({ ...noWorkload, connection: 'connected', running: listed.includes(projectA) ? 1 : 0 }),
    ),
    http.get(endpoint('/me/author-key'), () => HttpResponse.json(null)),
  )
  const { queryClient, input } = show('/tools')
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByRole('button', { name: `${projectA.name} · 프로젝트 선택` })).toBeVisible()
  expect(await screen.findByRole('button', { name: /^실행 환경 · .*실행 중 1$/ })).toBeVisible()

  // 탭으로 돌아오며 보낸 세션 조회는 회수되기 전의 답을 늦게 받는다.
  const before = { ...member, accessibleProjects: listed }
  server.use(
    http.get(
      endpoint('/me'),
      async () => {
        await held.waitForRelease()
        return HttpResponse.json(before)
      },
      { once: true },
    ),
  )
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
  focusManager.setFocused(undefined)
  await held.started

  listed = [projectB]
  server.use(
    http.get(endpoint(`/projects/${projectA.id}/test-cases`), () =>
      HttpResponse.json<ContractError>({ code: 'NOT_FOUND', reason: 'Not found', retryable: false }, { status: 404 }),
    ),
  )
  await openMenu(input, 'TC')
  expect(await screen.findByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  expect(await screen.findByRole('heading', { name: '이 프로젝트에 TC가 없습니다.' })).toBeVisible()
  await waitFor(() => expect(screen.queryByRole('button', { name: /실행 중 1/ })).not.toBeInTheDocument())
  await act(async () => {
    held.release()
    await new Promise((resolve) => setTimeout(resolve, 50))
  })
  await openMenu(input, '계정 설정')
  expect(await screen.findByText(projectB.name, { selector: 'main *' })).toBeVisible()
})

test('방금 접근을 받은 프로젝트의 주소로 옮기면 목록을 다시 읽어 그 프로젝트를 연다', async () => {
  let listed = [projectA]
  server.use(http.get(endpoint('/projects'), () => HttpResponse.json(listed)))
  const { queryClient, router } = show('/inbox')
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByRole('button', { name: `${projectA.name} · 프로젝트 선택` })).toBeVisible()

  listed = [projectA, projectB]
  await act(() => router.navigate({ to: '/tcs', search: { project: projectB.key } }))
  expect(await screen.findByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
})

test('기본 QueryClient에서 다시 시도는 목록 요청을 한 번만 보내고 읽은 목록이 있으면 재조회 실패 뒤에도 프로젝트를 고를 수 있다', async () => {
  let projectRequests = 0
  server.use(
    http.get(endpoint('/projects'), () => {
      projectRequests += 1
      return HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
        { status: 503 },
      )
    }),
  )
  const failed = show('/tcs', new QueryClient())
  await waitFor(() => expect(projectRequests).toBe(1))
  const retryButton = await screen.findByRole('button', { name: '프로젝트 선택' })
  await failed.input.click(retryButton)
  const failedMenu = await screen.findByRole('menu')
  expect(within(failedMenu).getByText('프로젝트 목록을 불러오지 못했습니다.')).toBeVisible()
  await failed.input.click(within(failedMenu).getByRole('menuitem', { name: '다시 시도' }))
  await waitFor(() => expect(projectRequests).toBe(2))
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(projectRequests).toBe(2)
  failed.view.unmount()
  cleanup()

  server.resetHandlers()
  let failing = false
  let refetchRequests = 0
  server.use(
    http.get(endpoint('/projects'), () => {
      refetchRequests += 1
      if (failing) {
        return HttpResponse.json<ContractError>(
          { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
          { status: 503 },
        )
      }
      return HttpResponse.json([projectA, projectB])
    }),
  )
  const { queryClient, input } = show('/inbox')
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByRole('button', { name: `${projectA.name} · 프로젝트 선택` })).toBeVisible()
  failing = true
  passOneMinute()
  await openMenu(input, 'TC')
  await waitFor(() => expect(refetchRequests).toBe(2))
  await input.click(await screen.findByRole('button', { name: `${projectA.name} · 프로젝트 선택` }))
  const menu = await screen.findByRole('menu')
  expect(within(menu).queryByText('프로젝트 목록을 불러오지 못했습니다.')).not.toBeInTheDocument()
  expect(within(menu).getByRole('menuitemradio', { name: projectA.name })).toBeVisible()
  expect(within(menu).getByRole('menuitemradio', { name: projectB.name })).toBeVisible()
  await input.click(within(menu).getByRole('menuitemradio', { name: projectB.name }))
  await waitFor(() => expect(screen.getByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible())
})

test('주소 B에서 받은 일로 간 뒤 A를 고르고 뒤로 돌아오면 제안과 TC 메뉴에서도 B가 유지된다', async () => {
  const requests: { kind: string; project: string }[] = []
  server.use(
    http.get(/\/api\/v1\/console\/projects\/[^/]+\/(test-cases|tools|proposals)$/, ({ request }) => {
      const url = new URL(request.url)
      const kind = url.pathname.split('/').at(-1) ?? ''
      requests.push({ kind, project: url.pathname.split('/')[5] ?? '' })
      return HttpResponse.json(kind === 'proposals' ? { items: [] } : [])
    }),
  )
  const { queryClient, router, input } = show(`/tcs?project=${projectB.key}`)
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByRole('heading', { name: '이 프로젝트에 TC가 없습니다.' })).toBeVisible()
  const nav = screen.getByRole('navigation', { name: '사이드바' })
  await input.click(within(nav).getByRole('link', { name: '받은 일' }))
  expect(await screen.findByRole('heading', { name: '받은 일' })).toBeVisible()
  await chooseProject(input, `${projectB.name} · 프로젝트 선택`, projectA)
  expect(await screen.findByRole('button', { name: `${projectA.name} · 프로젝트 선택` })).toBeVisible()
  expect(localStorage.getItem(storageKey(member.id))).toBe(projectA.id)

  act(() => router.history.back())
  await waitFor(() => expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(projectB.key))
  expect(await screen.findByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  await waitFor(() => expect(localStorage.getItem(storageKey(member.id))).toBe(projectB.id))

  requests.length = 0
  await input.click(within(nav).getByRole('link', { name: '제안' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/proposals'))
  expect(await screen.findByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  await waitFor(() => expect(requests.some((item) => item.kind === 'proposals')).toBe(true))
  expect(requests.every((item) => item.project === projectB.id)).toBe(true)
  expect(localStorage.getItem(storageKey(member.id))).toBe(projectB.id)

  requests.length = 0
  await input.click(within(nav).getByRole('link', { name: 'TC' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
  expect(await screen.findByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  await waitFor(() => expect(requests.some((item) => item.kind === 'test-cases')).toBe(true))
  expect(requests.every((item) => item.project === projectB.id)).toBe(true)
  expect(localStorage.getItem(storageKey(member.id))).toBe(projectB.id)
})

test.each([
  ['/TCS', 'TC'],
  ['/Tools', 'Tool'],
  ['/Proposals', '제안'],
] as const)('대소문자가 다른 주소 %s에서도 현재 위치와 사이드바·전환 목록의 현재 표시가 맞다', async (path, label) => {
  const { queryClient, input } = show(path)
  await waitForProjects(queryClient, member.id)
  expect(await screen.findByRole('button', { name: `현재 위치 ${label} · 화면 전환` })).toBeVisible()
  const nav = screen.getByRole('navigation', { name: '사이드바' })
  const currentLinks = within(nav)
    .getAllByRole('link')
    .filter((link) => link.getAttribute('aria-current') === 'page')
  expect(currentLinks).toHaveLength(1)
  expect(within(nav).getByRole('link', { name: label })).toHaveAttribute('aria-current', 'page')
  await input.click(screen.getByRole('button', { name: `현재 위치 ${label} · 화면 전환` }))
  const menu = await screen.findByRole('menu')
  expect(within(menu).getByRole('menuitem', { name: label })).toHaveAttribute('aria-current', 'page')
})
