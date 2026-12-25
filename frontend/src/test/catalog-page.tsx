import { focusManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, vi } from 'vitest'

import type {
  CaseDetail,
  CatalogItem,
  CategoryItem,
  CurrentUser,
  ProjectView,
  ToolDetail,
  ToolListItem,
} from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { caseRunHandlers } from '@/test/case-runs'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { inboxHandler } from '@/test/inbox'
import { waitForProjects } from '@/test/wait-for-projects'

export const endpoint = (path: string) => `*/api/v1/console${path}`
export const user: CurrentUser = {
  id: '2bfb72c0-e61f-434a-b00a-afc512a1c1c9',
  email: 'writer@example.org',
  role: 'user',
  isAdmin: false,
  allProjectsAccess: false,
  accessibleProjects: [],
  adminCounts: null,
}
export const project: ProjectView = {
  id: 'ed2dedf8-825e-494c-a377-dbd662dd3739',
  key: 'QA',
  name: '프로젝트',
  tcCount: 0,
}
export const projectB: ProjectView = {
  id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  key: 'QB',
  name: '프로젝트 B',
  tcCount: 0,
}
export const item: CatalogItem = {
  categoryIds: [],
  categories: [],
  id: '11111111-1111-4111-8111-111111111111',
  key: 'QA-001',
  name: '로그인 검사',
  revision: 1,
  tools: [],
  updatedAt: '2026-12-16T04:00:00Z',
}
export const tool: ToolListItem = {
  id: item.id,
  key: item.key,
  name: item.name,
  revision: item.revision,
  purpose: '화면 확인',
  requiresBrowserSession: false,
  bodyMarkdown: '사용 방법',
  usedByTcCount: 0,
}
export const caseOutput: CaseDetail = {
  categoryIds: [],
  categories: [],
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
export function asToolDetail(entry: ToolListItem): ToolDetail {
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
export const toolDetailOutput = asToolDetail(tool)

export const payment = { id: 'c1a7e9d2-4b8f-4f0a-9e2d-6a5b3c1d0e01', name: '결제', tcCount: 1 }
export const login = { id: 'c1a7e9d2-4b8f-4f0a-9e2d-6a5b3c1d0e02', name: '로그인', tcCount: 1 }
export const categoriesResponse = (categories: CategoryItem[]) =>
  http.get(endpoint(`/projects/${project.id}/tc-categories`), () => HttpResponse.json(categories))
export function setupCatalogServer() {
  const server = setupServer(
    inboxHandler,
    environmentHandler,
    workloadHandler,
    ...caseRunHandlers,
    http.get(endpoint('/me'), () => HttpResponse.json(user)),
    http.get(endpoint('/projects'), () => HttpResponse.json([project])),
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([])),
    http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),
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
  return server
}

export function refocus() {
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
}

export function visibilityRefetch() {
  act(() => {
    window.dispatchEvent(new Event('visibilitychange'))
  })
}

export function show(path: string, queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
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

export const caseEditor = {
  path: `/tcs/${item.id}/edit?project=${project.key}`,
  heading: `${item.key} ${item.name} 편집`,
  listPath: `/projects/${project.id}/test-cases`,
  detailPath: `/projects/${project.id}/test-cases/${item.id}`,
  listRoute: '/tcs',
} as const

export const toolEditor = {
  path: `/tools/${tool.id}/edit?project=${project.key}`,
  heading: `${tool.name} 편집`,
  listPath: `/projects/${project.id}/tools`,
  detailPath: `/projects/${project.id}/tools/${tool.id}`,
  listRoute: '/tools',
} as const

export async function openEditor(target: { path: string; heading: string }) {
  const page = show(target.path)
  await waitForProjects(page.queryClient, user.id)
  const heading = await screen.findByRole('heading', { name: target.heading, level: 1 })
  return { ...page, heading }
}

export function caseDetailResponse(detail: CaseDetail = caseOutput) {
  return http.get(endpoint(caseEditor.detailPath), () => HttpResponse.json(detail))
}

export function toolDetailResponse(detail: ToolDetail = toolDetailOutput) {
  return http.get(endpoint(toolEditor.detailPath), () => HttpResponse.json(detail))
}

export function toolListResponse(rows: ToolListItem[]) {
  return http.get(endpoint(toolEditor.listPath), () => HttpResponse.json(rows))
}

export function caseListResponse(rows: CatalogItem[]) {
  return http.get(endpoint(caseEditor.listPath), () => HttpResponse.json(rows))
}
