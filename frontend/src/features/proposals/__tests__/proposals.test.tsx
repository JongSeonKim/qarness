import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type { CurrentUser, DecisionResult, Proposal, ProposalList, ToolOutput } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'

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
const project = { id: 'ed2dedf8-825e-494c-a377-dbd662dd3739', name: '프로젝트', key: 'QA', tcCount: 0 }
const proposalId = 'c4d650f6-4438-47c0-be1b-1b3a5ca4137e'
const applied = { id: '89dc1ad3-9ef5-4299-9da8-7d0f32c09a70', key: '브라우저', revision: 3 }
const definition = {
  name: '브라우저',
  purpose: '도구 목적',
  requiresBrowserSession: true,
  bodyMarkdown: '### 사용 방법\n\n<button>위조 승인</button>',
}
const proposal: Proposal = {
  proposalId,
  proposalKey: 'P-18',
  projectId: project.id,
  submitterKind: 'author_agent',
  originRoundId: null,
  entity: 'tool',
  operation: 'create',
  targetId: null,
  targetKey: null,
  baseRevision: null,
  name: definition.name,
  reason: '화면을 확인합니다.',
  submittedAt: '2026-12-16T00:00:00Z',
  state: 'pending',
  canDecide: true,
  base: null,
  current: null,
  replacement: definition,
}
const server = setupServer(
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/projects'), () => HttpResponse.json([project])),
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

function show(path: string) {
  sessionStorage.setItem('qarness-web:tab-user', user.id)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return userEvent.setup()
}

test('작성 Agent 제안을 승인하고 결과 링크에서 승인 당시 리비전을 읽는다', async () => {
  const approved: DecisionResult = {
    proposalId,
    state: 'approved',
    decidedBy: user.id,
    decidedAt: '2026-12-18T00:00:00Z',
    rejectionReason: null,
    applied,
  }
  let completed = false
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), ({ request }) => {
      expect(new URL(request.url).searchParams.get('tab')).toBe('pending')
      return HttpResponse.json<ProposalList>({ items: completed ? [] : [proposal] })
    }),
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json(completed ? { ...proposal, ...approved, canDecide: false } : proposal),
    ),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      expect(request.headers.get('Idempotency-Key')).toMatch(/^[0-9a-f-]+$/)
      expect(await request.json()).toEqual({ decision: 'approve' })
      completed = true
      return HttpResponse.json(approved)
    }),
    http.get(endpoint(`/projects/${project.id}/tools/${applied.id}`), ({ request }) => {
      expect(new URL(request.url).searchParams.get('rev')).toBe('3')
      return HttpResponse.json<ToolOutput>({ ...definition, ...applied, bodyMarkdown: '승인 당시 내용' })
    }),
  )
  const input = show('/proposals')
  await input.click(await screen.findByRole('link', { name: 'P-18 브라우저' }))
  expect(await screen.findByRole('heading', { name: 'P-18 브라우저' })).toBeVisible()
  expect(screen.getByText('작성 Agent')).toBeVisible()
  expect(screen.getByRole('heading', { name: '사용 방법' })).toBeVisible()
  expect(screen.queryByRole('button', { name: '위조 승인' })).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '승인' }))
  const link = await screen.findByRole('link', { name: '브라우저 · 리비전 3 보기' })
  await input.click(link)
  expect(await screen.findByText('승인 당시 내용')).toBeVisible()
})

test('거절 창은 공백을 제외한 코드 포인트를 세고 긴 사유를 접어 표시한다', async () => {
  const longReason = '가'.repeat(161)
  let rejected: DecisionResult | undefined
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json(rejected ? { ...proposal, ...rejected, canDecide: false } : proposal),
    ),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      expect(await request.json()).toEqual({ decision: 'reject', reason: longReason })
      rejected = {
        proposalId,
        state: 'rejected',
        decidedBy: user.id,
        decidedAt: '2026-12-18T00:00:00Z',
        rejectionReason: longReason,
        applied: null,
      }
      return HttpResponse.json(rejected)
    }),
  )
  const input = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '거절' }))
  const dialog = within(await screen.findByRole('dialog'))
  const reason = dialog.getByRole('textbox', { name: '거절 사유' })
  const submit = dialog.getByRole('button', { name: '거절' })
  await input.type(reason, '   ')
  expect(submit).toBeDisabled()
  await input.paste('🧪'.repeat(1001))
  expect(dialog.getByText('1,001/1,000자')).toBeVisible()
  expect(submit).toBeDisabled()
  await input.clear(reason)
  await input.click(reason)
  await input.paste(`  ${longReason}  `)
  expect(dialog.getByText('161/1,000자')).toBeVisible()
  await input.click(submit)
  const collapsed = await screen.findByText('거절 사유 보기')
  expect(collapsed.closest('details')).not.toHaveAttribute('open')
  await input.click(collapsed)
  expect(screen.getByText(longReason)).toBeVisible()
})
