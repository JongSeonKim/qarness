import '@testing-library/jest-dom/vitest'

import { focusManager, onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type {
  CurrentUser,
  DecisionResult,
  Proposal,
  ProposalList,
  ProposalSummary,
  ToolDetail,
  ToolListItem,
} from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { streams } from '@/test/event-source'
import { forbidWrite, sessionsWithExpiry } from '@/test/forbidden-write'
import { holdResponse } from '@/test/hold-response'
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
const project = { id: 'ed2dedf8-825e-494c-a377-dbd662dd3739', name: '프로젝트', key: 'QA', tcCount: 0 }
const otherProject = { id: 'de0f21fa-8b41-4127-ab84-95045a3ab1ab', name: '다른 프로젝트', key: 'OTHER', tcCount: 0 }
const proposalId = 'c4d650f6-4438-47c0-be1b-1b3a5ca4137e'
const applied = { id: '89dc1ad3-9ef5-4299-9da8-7d0f32c09a70', key: '브라우저', revision: 3 }
const currentYear = new Date().getFullYear()
const localDateTime = (year: number, month: number, day: number, hour: number, minute: number) =>
  `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}T${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}:00`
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
const decidedProposal: Proposal = {
  ...proposal,
  canDecide: false,
  state: 'rejected',
  decidedBy: user.id,
  decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
  decidedByEmail: 'owner@example.org',
  rejectionReason: '다른 사람이 결정한 사유입니다.',
  applied: null,
}
const server = setupServer(
  inboxHandler,
  workloadHandler,
  environmentHandler,
  http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),

  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/projects'), () => HttpResponse.json([project, otherProject])),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  focusManager.setFocused(undefined)
  onlineManager.setOnline(true)
  server.resetHandlers()
  sessionStorage.clear()
  localStorage.clear()
})
afterAll(() => {
  server.close()
  vi.unstubAllGlobals()
})

function show(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retryDelay: 0 } } })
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

async function chooseOption(input: ReturnType<typeof userEvent.setup>, label: string, option: string) {
  await input.click(screen.getByRole('combobox', { name: label }))
  const listbox = await screen.findByRole('listbox', { name: label })
  await input.click(within(listbox).getByRole('option', { name: option }))
}

async function showList(path: string) {
  const { queryClient, input } = show(path)
  await waitForProjects(queryClient, user.id)
  return input
}

function decisionCard() {
  return screen.getByRole('heading', { name: '결정' }).closest('section')!
}

function compareCard() {
  return screen.getByRole('heading', { name: '변경 전후 비교' }).closest('section')!
}

function decisionResult() {
  return decisionCard().querySelector<HTMLElement>('[tabindex="-1"]')!
}

function refetchOnFocus() {
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
}

test('프로젝트를 읽는 동안 제안 목록을 조회하지 않고 불러오는 상태를 표시한다', async () => {
  const requested = holdResponse()
  const projects = holdResponse()
  const listPath = `/api/v1/console/projects/${project.id}/proposals`
  const requests: { path: string; projectsReleased: boolean }[] = []
  let projectsReleased = false
  server.use(
    http.get(endpoint('/projects'), async () => {
      requested.release()
      await projects.pending
      projectsReleased = true
      return HttpResponse.json([project, otherProject])
    }),
    http.get(/\/api\/v1\/console\/projects\/[^/]*\/proposals$/, ({ request }) => {
      const path = new URL(request.url).pathname
      requests.push({ path, projectsReleased })
      return path === listPath ? HttpResponse.json<ProposalList>({ items: [proposal] }) : HttpResponse.error()
    }),
  )
  const { queryClient } = show('/proposals')
  try {
    await requested.pending
    const loading = await screen.findByText('프로젝트를 불러오는 중')
    expect(loading).toBeVisible()
    expect(loading).toHaveAttribute('role', 'status')
    expect(requests).toEqual([])
  } finally {
    projects.release()
  }
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('link', { name: 'P-18' })).toBeVisible()
  expect(requests).toEqual([{ path: listPath, projectsReleased: true }])
  expect(screen.queryByText('프로젝트를 불러오는 중')).not.toBeInTheDocument()
})

test('작성 Agent 제안을 승인하고 결과 링크에서 승인 당시 리비전을 읽는다', async () => {
  const detailResponse = holdResponse()
  let detailRequests = 0
  const approved: DecisionResult = {
    proposalId,
    state: 'approved',
    decidedBy: user.id,
    decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
    rejectionReason: null,
    applied,
  }
  let completed = false
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), ({ request }) => {
      expect(new URL(request.url).searchParams.get('tab')).toBe('pending')
      return HttpResponse.json<ProposalList>({ items: completed ? [] : [proposal] })
    }),
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (!completed) return HttpResponse.json(proposal)
      detailRequests += 1
      await detailResponse.pending
      return HttpResponse.json({ ...proposal, ...approved, canDecide: false, decidedByEmail: 'decider@example.org' })
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      expect(request.headers.get('Idempotency-Key')).toMatch(/^[0-9a-f-]+$/)
      expect(await request.json()).toEqual({ decision: 'approve' })
      completed = true
      return HttpResponse.json(approved)
    }),
    http.get(endpoint(`/projects/${project.id}/tools/${applied.id}`), ({ request }) => {
      expect(new URL(request.url).searchParams.get('rev')).toBe('3')
      return HttpResponse.json<ToolDetail>({
        savedByEmail: user.email,
        savedAt: '2026-12-18T00:00:00Z',
        ...definition,
        ...applied,
        bodyMarkdown: '승인 당시 내용',
      })
    }),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([])),
  )
  const input = await showList('/proposals')
  await input.click(await screen.findByRole('link', { name: 'P-18' }))
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  expect(screen.getByText('작성 Agent')).toBeVisible()
  expect(screen.getByRole('heading', { name: '사용 방법' })).toBeVisible()
  expect(screen.queryByRole('button', { name: '위조 승인' })).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '승인' }))
  try {
    await waitFor(() => expect(detailRequests).toBe(1))
    expect(within(decisionCard()).getByText('승인')).toBeVisible()
    expect(within(decisionCard()).getByRole('link', { name: '브라우저 rev.3 보기' })).toBeVisible()
    expect(decisionResult()).toHaveFocus()
    expect(screen.queryByRole('button', { name: '승인' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '거절' })).not.toBeInTheDocument()
    expect(screen.queryByText('· decider@example.org ·')).not.toBeInTheDocument()
    detailResponse.release()
    const link = await screen.findByRole('link', { name: '브라우저 rev.3 보기' })
    const decisionLine = (await screen.findByText('· decider@example.org ·')).parentElement!
    expect(within(decisionLine).getByText('승인')).toBeVisible()
    expect(within(decisionLine).getByText('12. 15. 14:20')).toBeVisible()
    expect(decisionResult()).toBe(decisionLine)
    expect(decisionResult()).toHaveFocus()
    expect(screen.queryByText(user.id)).not.toBeInTheDocument()
    await input.click(link)
    expect(await screen.findByRole('heading', { name: '브라우저', level: 1 })).toBeVisible()
    expect(await screen.findByText('승인 당시 내용')).toBeVisible()
  } finally {
    detailResponse.release()
  }
})

test('승인 뒤 결과 링크로 나갔다가 다시 읽기 전에 돌아와도 결정 결과를 유지한다', async () => {
  const detailResponse = holdResponse()
  let detailRequests = 0
  const approved: DecisionResult = {
    proposalId,
    state: 'approved',
    decidedBy: user.id,
    decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
    rejectionReason: null,
    applied,
  }
  let completed = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (!completed) return HttpResponse.json(proposal)
      detailRequests += 1
      await detailResponse.pending
      return HttpResponse.json({ ...proposal, ...approved, canDecide: false, decidedByEmail: 'decider@example.org' })
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      completed = true
      return HttpResponse.json(approved)
    }),
    http.get(endpoint(`/projects/${project.id}/tools/${applied.id}`), () =>
      HttpResponse.json<ToolDetail>({
        savedByEmail: user.email,
        savedAt: '2026-12-18T00:00:00Z',
        ...definition,
        ...applied,
        bodyMarkdown: '승인 당시 내용',
      }),
    ),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([])),
  )
  const { queryClient, input, router } = show(`/proposals/${proposalId}?project=${project.id}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '승인' }))
  try {
    await waitFor(() => expect(detailRequests).toBe(1))
    const link = screen.getByRole('link', { name: '브라우저 rev.3 보기' })
    await input.click(link)
    expect(await screen.findByRole('heading', { name: '브라우저', level: 1 })).toBeVisible()
    expect(await screen.findByText('승인 당시 내용')).toBeVisible()
    act(() => router.history.back())
    expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
    expect(screen.queryByRole('button', { name: '승인' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '거절' })).not.toBeInTheDocument()
    expect(within(decisionCard()).getByText('승인')).toBeVisible()
    expect(screen.getByRole('link', { name: '브라우저 rev.3 보기' })).toBeVisible()
    expect(screen.queryByText('· decider@example.org ·')).not.toBeInTheDocument()
  } finally {
    detailResponse.release()
  }
})

test('거절 창은 결정 영향을 알리고 범위를 벗어난 사유를 차단하며 취소 뒤 초점을 돌려준다', async () => {
  const decide = vi.fn()
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json({ ...proposal, proposalKey: 'P-22' })),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      decide()
      return HttpResponse.json({ code: 'UNAVAILABLE' }, { status: 503 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  const trigger = await screen.findByRole('button', { name: '거절' })
  await input.click(trigger)
  const dialog = await screen.findByRole('dialog', { name: '제안 P-22를 거절할까요?' })
  expect(dialog).toHaveAccessibleDescription('거절한 제안은 사유와 함께 남고 다시 승인할 수 없습니다.')
  const controls = within(dialog)
  const reason = controls.getByRole('textbox', { name: '거절 사유' })
  expect(reason).toHaveAccessibleDescription('1~1,000자 0/1,000')
  const submit = controls.getByRole('button', { name: '거절' })
  const cancel = controls.getByRole('button', { name: '취소' })
  expect(controls.getAllByRole('button')).toEqual([cancel, submit])
  await input.type(reason, '   ')
  expect(submit).toBeDisabled()
  await input.click(submit)
  await input.click(reason)
  await input.paste('🧪'.repeat(1001))
  expect(controls.getByText('1,001/1,000')).toBeVisible()
  expect(submit).toBeDisabled()
  await input.click(submit)
  await input.click(cancel)
  expect(dialog).not.toBeInTheDocument()
  await waitFor(() => expect(trigger).toHaveFocus())
  expect(decide).not.toHaveBeenCalled()
})

test.each([1, 160, 161, 1000])('거절 사유가 %i자면 한 번 전송하고 결정 내역에서 확인할 수 있다', async (length) => {
  const rejectionReason = '🧪'.repeat(length)
  const refresh = holdResponse()
  let rejected: DecisionResult | undefined
  let requests = 0
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (!rejected) return HttpResponse.json(proposal)
      await refresh.pending
      return HttpResponse.json({ ...proposal, ...rejected, canDecide: false, decidedByEmail: 'owner@example.org' })
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async ({ request }) => {
      requests += 1
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      expect(await request.json()).toEqual({ decision: 'reject', reason: rejectionReason })
      rejected = {
        proposalId,
        state: 'rejected',
        decidedBy: user.id,
        decidedAt: '2026-12-18T00:00:00Z',
        rejectionReason,
        applied: null,
      }
      return HttpResponse.json(rejected)
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '거절' }))
  const dialog = within(await screen.findByRole('dialog'))
  const reason = dialog.getByRole('textbox', { name: '거절 사유' })
  const submit = dialog.getByRole('button', { name: '거절' })
  await input.click(reason)
  await input.paste(`  ${rejectionReason}  `)
  expect(dialog.getByText(`${length.toLocaleString('ko-KR')}/1,000`)).toBeVisible()
  expect(submit).toBeEnabled()
  await input.click(submit)
  await waitFor(() => expect(decisionResult()).toHaveFocus())
  try {
    if (length > 160) {
      const collapsed = await screen.findByText('거절 사유 보기')
      expect(collapsed.closest('details')).not.toHaveAttribute('open')
      await input.click(collapsed)
    }
    expect(await within(decisionCard()).findByText(rejectionReason)).toBeVisible()
    expect(within(decisionCard()).getByText('거절')).toBeVisible()
    expect(within(decisionCard()).getByRole('heading', { name: '거절 사유' })).toBeVisible()
    expect(screen.queryByRole('button', { name: '승인' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '거절' })).not.toBeInTheDocument()
    expect(screen.queryByText('· owner@example.org ·')).not.toBeInTheDocument()
    refresh.release()
    expect(await screen.findByText('· owner@example.org ·')).toBeVisible()
    if (length <= 160) expect(decisionResult()).toHaveFocus()
  } finally {
    refresh.release()
  }
  expect(requests).toBe(1)
})

test('제안 상세의 첫 조회가 실패하면 다시 시도해 제안을 열 수 있다', async () => {
  let failed = true
  server.use(
    http.get(endpoint('/proposals/' + proposalId), () =>
      failed
        ? HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
        : HttpResponse.json(proposal),
    ),
  )
  const { input } = show('/proposals/' + proposalId)
  await screen.findByRole('alert')
  failed = false
  screen.getByRole('button', { name: '다시 시도' }).focus()
  await input.keyboard('{Enter}')
  const heading = await screen.findByRole('heading', { name: '제안 ' + proposal.proposalKey })
  await waitFor(() => expect(heading).toHaveFocus())
})

test('상세를 본 뒤 다시 읽기가 403이면 재시도 없이 이메일과 내용을 숨긴다', async () => {
  let denied = false
  let requests = 0
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => {
      requests += 1
      if (!denied) return HttpResponse.json(decidedProposal)
      return HttpResponse.json({ code: 'FORBIDDEN', reason: 'forbidden', retryable: false }, { status: 403 })
    }),
  )
  const { queryClient } = show(`/proposals/${proposalId}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByText('· owner@example.org ·')).toBeVisible()
  const initial = requests
  denied = true
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
  await waitFor(() => expect(requests).toBe(initial + 1))
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(requests).toBe(initial + 1)
  expect(screen.queryByText('· owner@example.org ·')).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: '제안 P-18' })).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { name: '제안' })).toBeVisible()
  expect(screen.getByRole('link', { name: '닫기 · 제안 목록으로 돌아가기' })).toBeVisible()
  expect(screen.queryByText('화면을 확인합니다.')).not.toBeInTheDocument()
  expect(await screen.findByRole('alert')).toHaveTextContent('이 제안을 처리할 권한이 없습니다.')
})

test('승인 뒤 상세 다시 읽기가 500으로 실패해도 결정 결과를 남기고 실패 글을 보이지 않는다', async () => {
  const approved: DecisionResult = {
    proposalId,
    state: 'approved',
    decidedBy: user.id,
    decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
    rejectionReason: null,
    applied,
  }
  let decided = false
  let refreshRequests = 0
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => {
      if (!decided) return HttpResponse.json(proposal)
      refreshRequests += 1
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 500 })
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      decided = true
      return HttpResponse.json(approved)
    }),
  )
  const { queryClient, input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  expect(await screen.findByRole('link', { name: '브라우저 rev.3 보기' })).toBeVisible()
  expect(within(decisionCard()).getByText('승인')).toBeVisible()
  expect(screen.queryByRole('button', { name: '승인' })).not.toBeInTheDocument()
  await waitFor(() => expect(refreshRequests).toBe(4))
  const query = queryClient.getQueryCache().find({ queryKey: ['proposal', user.id, proposalId] })
  await waitFor(() => expect(query?.state.status).toBe('error'))
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(within(decisionCard()).getByText('승인')).toBeVisible()
  expect(screen.getByRole('link', { name: '브라우저 rev.3 보기' })).toBeVisible()
  expect(screen.queryByText('· decider@example.org ·')).not.toBeInTheDocument()
})

const update: Proposal = {
  ...proposal,
  operation: 'update',
  targetId: applied.id,
  targetKey: applied.key,
  baseRevision: 2,
  base: { ...definition, ...applied, revision: 2 },
  current: { ...definition, ...applied, revision: 3 },
}

const decidedBase: ProposalSummary = {
  proposalId: '11111111-1111-4111-8111-111111111111',
  proposalKey: 'P-00',
  projectId: project.id,
  submitterKind: 'author_agent',
  originRoundId: null,
  entity: 'tc',
  operation: 'create',
  targetId: null,
  targetKey: null,
  baseRevision: null,
  name: '제안',
  reason: '사유',
  submittedAt: localDateTime(currentYear, 12, 14, 14, 19),
  state: 'approved',
  canDecide: false,
  decidedBy: user.id,
  decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
  decidedByEmail: 'decider@example.org',
  rejectionReason: null,
  applied: null,
}
const approvedCreate: ProposalSummary = {
  ...decidedBase,
  proposalId: '22222222-2222-4222-8222-222222222222',
  proposalKey: 'P-22',
  name: '장바구니 할인 한도 확인',
  applied: { id: applied.id, key: 'TC-124', revision: 1 },
}
const approvedUpdate: ProposalSummary = {
  ...decidedBase,
  proposalId: '33333333-3333-4333-8333-333333333333',
  proposalKey: 'P-17',
  submitterKind: 'review_agent',
  operation: 'update',
  targetId: applied.id,
  targetKey: 'TC-107',
  baseRevision: 2,
  name: '환불 이력 조회',
  decidedAt: localDateTime(currentYear, 12, 15, 11, 45),
  decidedByEmail: 'reviewer@example.org',
  applied: { id: applied.id, key: 'TC-107', revision: 3 },
}
const rejectedCreate: ProposalSummary = {
  ...decidedBase,
  proposalId: '44444444-4444-4444-8444-444444444444',
  proposalKey: 'P-20',
  name: '새 검사 항목',
  state: 'rejected',
  decidedAt: localDateTime(currentYear - 1, 12, 15, 14, 21),
  decidedByEmail: 'owner@example.org',
  rejectionReason: '사유',
}
const toolUpdate: ProposalSummary = {
  ...approvedUpdate,
  proposalId: '55555555-5555-4555-8555-555555555555',
  proposalKey: 'P-23',
  entity: 'tool',
  targetKey: '주문 API 응답 확인',
  name: '주문 API 응답 확인',
  decidedAt: localDateTime(currentYear, 12, 15, 14, 19),
  applied: { id: applied.id, key: '주문 API 응답 확인', revision: 2 },
}

test('결정 권한이 없는 대기 제안에는 승인과 거절 버튼이 없다', async () => {
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json({ ...proposal, canDecide: false })))
  show(`/proposals/${proposalId}`)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  expect(screen.queryByRole('button', { name: '승인' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '거절' })).not.toBeInTheDocument()
  expect(within(decisionCard()).getByText('이 제안을 결정할 권한이 없습니다.')).toBeVisible()
  expect(within(decisionCard()).queryByText(/승인하면/)).not.toBeInTheDocument()
})

test('기준 리비전이 바뀌면 승인만 비활성화한다', async () => {
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(update)))
  show(`/proposals/${proposalId}`)
  const approve = await screen.findByRole('button', { name: '승인' })
  expect(approve).toBeDisabled()
  expect(approve).toHaveAccessibleDescription('기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.')
  expect(screen.getByRole('button', { name: '거절' })).toBeEnabled()
  expect(within(decisionCard()).getByText('기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.')).toBeVisible()
})

test.each([
  {
    code: 'ALREADY_DECIDED',
    message: '이미 결정된 제안입니다. 최신 결과를 확인하세요.',
    refreshed: '다른 사람이 결정한 사유입니다.',
    row: decidedProposal,
  },
  {
    code: 'STALE_REVISION',
    message: '기준 리비전이 바뀌었습니다. 현재 내용과 비교한 뒤 새 제안을 제출하세요.',
    refreshed: '기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.',
    row: update,
  },
])('$code 뒤 제안을 다시 읽고 결과와 안내를 표시한다', async ({ code, message, refreshed, row }) => {
  let conflict = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(conflict ? row : proposal)),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      conflict = true
      return HttpResponse.json({ code, retryable: false }, { status: 409 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  expect(await screen.findByText(refreshed)).toBeVisible()
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  if (code === 'ALREADY_DECIDED') expect(decisionResult()).toHaveFocus()
})

test('거절 전에 다른 사람이 결정했으면 창을 닫고 최신 결과와 경합 안내를 표시한다', async () => {
  let conflict = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(conflict ? decidedProposal : proposal)),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      expect(await request.json()).toEqual({ decision: 'reject', reason: '거절 사유' })
      conflict = true
      return HttpResponse.json({ code: 'ALREADY_DECIDED', retryable: false }, { status: 409 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '거절' }))
  const dialog = await screen.findByRole('dialog')
  await input.type(within(dialog).getByRole('textbox', { name: '거절 사유' }), '거절 사유')
  await input.click(within(dialog).getByRole('button', { name: '거절' }))
  expect(await screen.findByText('다른 사람이 결정한 사유입니다.')).toBeVisible()
  expect(await screen.findByRole('alert')).toHaveTextContent('이미 결정된 제안입니다. 최신 결과를 확인하세요.')
  expect(dialog).not.toBeInTheDocument()
  const decisionLine = screen.getByText('· owner@example.org ·').parentElement!
  expect(within(decisionLine).getByText('거절')).toBeVisible()
  expect(within(decisionLine).getByText('12. 15. 14:20')).toBeVisible()
  expect(decisionResult()).toHaveFocus()
  expect(screen.queryByText(user.id)).not.toBeInTheDocument()
})

test.each([
  {
    entity: undefined,
    description: '현재 등록된 테스트 케이스는 TC 목록에서 확인할 수 있습니다.',
    label: 'TC 목록 열기',
    path: '/tcs',
  },
  {
    entity: 'tc',
    description: '현재 등록된 테스트 케이스는 TC 목록에서 확인할 수 있습니다.',
    label: 'TC 목록 열기',
    path: '/tcs',
  },
  {
    entity: 'tool',
    description: '현재 등록된 Tool은 Tool 목록에서 확인할 수 있습니다.',
    label: 'Tool 목록 열기',
    path: '/tools',
  },
])(
  '대기 목록($label)이 실제로 비면 같은 프로젝트의 카탈로그로 안내한다',
  async ({ entity, description, label, path }) => {
    const requests: Record<string, string>[] = []
    server.use(
      http.get(endpoint(`/projects/${otherProject.id}/proposals`), ({ request }) => {
        requests.push(Object.fromEntries(new URL(request.url).searchParams))
        return HttpResponse.json<ProposalList>({ items: [] })
      }),
    )
    await showList(`/proposals?project=${otherProject.id}${entity ? `&entity=${entity}` : ''}`)
    expect(await screen.findByRole('heading', { name: '대기 중인 제안이 없습니다.' })).toBeVisible()
    expect(screen.getByText(description)).toBeVisible()
    expect(screen.getByRole('link', { name: label })).toHaveAttribute('href', `${path}?project=${otherProject.key}`)
    expect(requests).toEqual(entity ? [{ tab: 'pending', entity }, { tab: 'pending' }] : [{ tab: 'pending' }])
  },
)

test('필터 때문에만 목록이 비었으면 탭과 프로젝트를 유지한 채 전체 필터를 지운다', async () => {
  const requests: Record<string, string>[] = []
  const filters = { tab: 'decided', entity: 'tc', submitterKind: 'review_agent', targetId: applied.id }
  server.use(
    http.get(endpoint(`/projects/${otherProject.id}/proposals`), ({ request }) => {
      const search = Object.fromEntries(new URL(request.url).searchParams)
      requests.push(search)
      return HttpResponse.json<ProposalList>({
        items: Object.keys(search).length === 1 ? [{ ...decidedProposal, projectId: otherProject.id }] : [],
      })
    }),
  )
  const input = await showList(`/proposals?${new URLSearchParams({ project: otherProject.id, ...filters })}`)
  expect(await screen.findByRole('heading', { name: '조건에 맞는 제안이 없습니다' })).toBeVisible()
  expect(requests.filter((item) => item.tab === 'decided')).toEqual([filters, { tab: 'decided' }])
  expect(requests.filter((item) => item.tab === 'pending')).toEqual([{ ...filters, tab: 'pending' }])
  expect(requests).toHaveLength(3)
  await input.click(screen.getByRole('button', { name: '필터 초기화' }))
  expect(await screen.findByRole('link', { name: 'P-18' })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherProject.name} · 프로젝트 선택` })).toBeVisible()
  expect(screen.getByRole('button', { name: '결정 완료' })).toHaveAttribute('aria-pressed', 'true')
  const allKinds = within(screen.getByRole('group', { name: '제안 종류' })).getByRole('button', { name: '전체' })
  expect(allKinds).toHaveAttribute('aria-pressed', 'true')
  await waitFor(() => expect(allKinds).toHaveFocus())
  expect(screen.getByRole('combobox', { name: '제출' })).toHaveTextContent('전체')
  expect(screen.getByRole('link', { name: 'P-18' })).toHaveAttribute(
    'href',
    `/proposals/${proposalId}?project=${otherProject.id}&tab=decided`,
  )
})

test('고른 프로젝트가 없는 프로젝트 주소에서는 안내를 보이고 사이드바에서 프로젝트를 고르면 목록을 보여 준다', async () => {
  const listRequests = vi.fn()
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), () => {
      listRequests()
      return HttpResponse.json<ProposalList>({ items: [proposal] })
    }),
  )
  const { queryClient, input, router } = show('/proposals?project=missing')
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
  expect(screen.getByText('사이드바에서 다른 프로젝트를 선택하세요.')).toBeVisible()
  expect(listRequests).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: '프로젝트 선택' })).toBeVisible()
  expect(screen.queryByRole('combobox', { name: '프로젝트' })).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '프로젝트 선택' }))
  const menu = await screen.findByRole('menu')
  await input.click(within(menu).getByRole('menuitemradio', { name: project.name }))
  expect(await screen.findByRole('link', { name: 'P-18' })).toBeVisible()
  expect(router.state.location.search).toMatchObject({ project: project.id })
  await act(() =>
    router.navigate({
      to: '/proposals',
      search: {
        project: 'missing',
        tab: 'pending',
        entity: undefined,
        submitterKind: undefined,
        targetId: undefined,
      },
    }),
  )
  expect(await screen.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
  expect(screen.getByRole('button', { name: '프로젝트 선택' })).toBeVisible()
})

test.each([
  { event: '창 재활성화', setActive: (active: boolean) => focusManager.setFocused(active) },
  { event: '네트워크 재연결', setActive: (active: boolean) => onlineManager.setOnline(active) },
])('$event 뒤 필터 결과가 계속 비었을 때만 전체 목록을 한 번 더 읽는다', async ({ setActive }) => {
  const filtered = holdResponse()
  const unfiltered = holdResponse()
  const requests: string[] = []
  let refresh = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), async ({ request }) => {
      const entity = new URL(request.url).searchParams.get('entity')
      requests.push(entity ?? '전체')
      if (refresh === 1) await (entity ? filtered : unfiltered).pending
      return HttpResponse.json<ProposalList>({ items: entity && refresh < 2 ? [] : [proposal] })
    }),
  )
  await showList('/proposals?entity=tool')
  const noMatches = { name: '조건에 맞는 제안이 없습니다' }
  expect(await screen.findByRole('heading', noMatches)).toBeVisible()
  expect(requests).toEqual(['tool', '전체'])

  const reactivate = () =>
    act(() => {
      refresh += 1
      setActive(false)
      setActive(true)
    })
  try {
    reactivate()
    await waitFor(() => expect(requests).toEqual(['tool', '전체', 'tool']))
    expect(await screen.findByText('불러오는 중')).toBeVisible()
    await act(() => {
      filtered.release()
      return filtered.pending
    })
    await waitFor(() => expect(requests).toEqual(['tool', '전체', 'tool', '전체']))
    expect(screen.getByText('불러오는 중')).toBeVisible()
    await act(() => {
      unfiltered.release()
      return unfiltered.pending
    })
    expect(await screen.findByRole('heading', noMatches)).toBeVisible()
    expect(requests).toEqual(['tool', '전체', 'tool', '전체'])

    reactivate()
    expect(await screen.findByRole('link', { name: 'P-18' })).toBeVisible()
    expect(requests).toEqual(['tool', '전체', 'tool', '전체', 'tool'])
  } finally {
    filtered.release()
    unfiltered.release()
  }
})

test('필터 없는 조회에 실패하면 오류를 표시하고 그 조회만 초점을 남겨 다시 시도한다', async () => {
  const requests: string[] = []
  let healthy = false
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), ({ request }) => {
      const entity = new URL(request.url).searchParams.get('entity')
      requests.push(entity ?? '전체')
      if (!entity && !healthy) return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json<ProposalList>({ items: entity ? [] : [proposal] })
    }),
  )
  const input = await showList('/proposals?entity=tc')
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(requests).toEqual(['tc', '전체'])
  const wrapper = screen.getByRole('main').querySelector('[tabindex="-1"]')
  expect(wrapper).not.toBeNull()
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(requests).toEqual(['tc', '전체', '전체']))
  expect(await screen.findByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(wrapper).toHaveFocus()
  await input.dblClick(screen.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(requests).toEqual(['tc', '전체', '전체', '전체']))
  expect(await screen.findByRole('button', { name: '다시 시도' })).toBeVisible()
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(requests).toEqual(['tc', '전체', '전체', '전체'])
  healthy = true
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('heading', { name: '조건에 맞는 제안이 없습니다' })).toBeVisible()
  expect(requests).toEqual(['tc', '전체', '전체', '전체', '전체'])
  expect(wrapper).toHaveFocus()
})

test('다시 읽기에 실패하면 이전 제안과 건수를 보이지 않고 다시 성공하면 새 목록과 건수를 보인다', async () => {
  let phase: 'initial' | 'fail' | 'success' = 'initial'
  const retryResponse = holdResponse()
  const requests: string[] = []
  const updated: Proposal = {
    ...proposal,
    proposalId: 'abcdefab-1234-4123-8123-1234567890ab',
    proposalKey: 'P-25',
    name: '새 제안',
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), async ({ request }) => {
      const url = new URL(request.url)
      requests.push(`${url.searchParams.get('tab')}:${url.searchParams.get('targetId') ?? ''}`)
      if (phase === 'initial') return HttpResponse.json<ProposalList>({ items: [proposal] })
      if (phase === 'fail') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      await retryResponse.pending
      return HttpResponse.json<ProposalList>({ items: [updated] })
    }),
  )
  const input = await showList(`/proposals?targetId=${applied.id}`)
  expect(await screen.findByRole('link', { name: 'P-18' })).toBeVisible()
  const states = screen.getByRole('group', { name: '제안 상태' })
  expect(within(states).getByRole('button', { name: '대기 1' })).toBeVisible()
  expect(screen.getByText('브라우저')).toBeVisible()
  expect(requests).toEqual([`pending:${applied.id}`])

  phase = 'fail'
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(requests).toEqual([`pending:${applied.id}`, `pending:${applied.id}`])
  expect(screen.queryByRole('link', { name: 'P-18' })).not.toBeInTheDocument()
  expect(screen.queryByText('브라우저')).not.toBeInTheDocument()
  expect(within(states).getByRole('button', { name: '대기' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(states).queryByRole('button', { name: '대기 1' })).not.toBeInTheDocument()

  phase = 'success'
  try {
    await input.click(screen.getByRole('button', { name: '다시 시도' }))
    expect(await screen.findByRole('status')).toHaveTextContent('불러오는 중')
    retryResponse.release()
    expect(await screen.findByRole('link', { name: 'P-25' })).toBeVisible()
    expect(screen.queryByRole('link', { name: 'P-18' })).not.toBeInTheDocument()
    expect(within(states).getByRole('button', { name: '대기 1' })).toBeVisible()
    expect(requests).toEqual([`pending:${applied.id}`, `pending:${applied.id}`, `pending:${applied.id}`])
  } finally {
    retryResponse.release()
  }
})

test('이전 조건의 전체 조회가 늦게 끝나도 새 조건에서 찾은 제안을 유지한다', async () => {
  const unfiltered = holdResponse()
  const responded = holdResponse()
  const requests: string[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), async ({ request }) => {
      const entity = new URL(request.url).searchParams.get('entity')
      requests.push(entity ?? '전체')
      if (!entity) {
        await unfiltered.pending
        responded.release()
        return HttpResponse.json<ProposalList>({ items: [] })
      }
      return HttpResponse.json<ProposalList>({ items: entity === 'tool' ? [proposal] : [] })
    }),
  )
  const input = await showList('/proposals?entity=tc')
  try {
    await waitFor(() => expect(requests).toEqual(['tc', '전체']))
    await input.click(
      within(screen.getByRole('group', { name: '제안 종류' })).getByRole('button', { name: 'Tool 제안' }),
    )
    await screen.findByRole('link', { name: 'P-18' })
    await act(async () => {
      unfiltered.release()
      await responded.pending
    })
    expect(screen.getByRole('link', { name: 'P-18' })).toBeVisible()
    expect(screen.queryByText('불러오는 중')).not.toBeInTheDocument()
    expect(requests).toEqual(['tc', '전체', 'tool'])
  } finally {
    unfiltered.release()
  }
})

test('종류, 상태, 제출을 바꾸면 요청과 주소가 맞고 다른 조건이 유지된다', async () => {
  const requests: Record<string, string>[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), ({ request }) => {
      const search = Object.fromEntries(new URL(request.url).searchParams)
      requests.push(search)
      return HttpResponse.json({ items: search.tab === 'pending' ? [proposal] : [] })
    }),
  )
  const { queryClient, input, router } = show(`/proposals?targetId=${applied.id}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('link', { name: 'P-18' })).toBeVisible()
  expect(requests).toEqual([{ tab: 'pending', targetId: applied.id }])
  const kinds = screen.getByRole('group', { name: '제안 종류' })
  const states = screen.getByRole('group', { name: '제안 상태' })
  expect(within(kinds).getByRole('button', { name: '전체' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(states).getByRole('button', { name: '대기 1' })).toHaveAttribute('aria-pressed', 'true')

  const search = () => new URLSearchParams(router.state.location.searchStr)
  const expectSearch = (expected: Record<string, string | null>) => {
    const params = search()
    for (const [key, value] of Object.entries(expected)) expect(params.get(key)).toBe(value)
  }
  const requestsFor = (tab: string) => requests.filter((item) => item.tab === tab)
  const pendingBase = { tab: 'pending', targetId: applied.id }
  const decidedBase = { tab: 'decided', targetId: applied.id }

  await input.click(within(states).getByRole('button', { name: '결정 완료' }))
  expect(await screen.findByText('결정된 제안이 없습니다.')).toBeVisible()
  expect(requestsFor('decided')).toEqual([decidedBase, { tab: 'decided' }])
  expect(requestsFor('pending')).toEqual([pendingBase])
  expect(requests).toHaveLength(3)
  expectSearch({ tab: 'decided', targetId: applied.id })
  expect(within(states).getByRole('button', { name: '대기 1' })).toHaveAttribute('aria-pressed', 'false')
  expect(within(states).getByRole('button', { name: '결정 완료' })).toHaveAttribute('aria-pressed', 'true')

  await input.click(within(kinds).getByRole('button', { name: 'Tool 제안' }))
  await waitFor(() => expect(requests).toHaveLength(6))
  expect(requestsFor('decided')).toEqual([
    decidedBase,
    { tab: 'decided' },
    { ...decidedBase, entity: 'tool' },
    { tab: 'decided' },
  ])
  expect(requestsFor('pending')).toEqual([pendingBase, { ...pendingBase, entity: 'tool' }])
  expectSearch({ tab: 'decided', targetId: applied.id, entity: 'tool' })
  expect(within(kinds).getByRole('button', { name: 'Tool 제안' })).toHaveAttribute('aria-pressed', 'true')

  await chooseOption(input, '제출', '작성 Agent')
  await waitFor(() => expect(requests).toHaveLength(9))
  const authoredDecided = { ...decidedBase, entity: 'tool', submitterKind: 'author_agent' }
  const authoredPending = { ...pendingBase, entity: 'tool', submitterKind: 'author_agent' }
  expect(requestsFor('decided')).toEqual([
    decidedBase,
    { tab: 'decided' },
    { ...decidedBase, entity: 'tool' },
    { tab: 'decided' },
    authoredDecided,
    { tab: 'decided' },
  ])
  expect(requestsFor('pending')).toEqual([pendingBase, { ...pendingBase, entity: 'tool' }, authoredPending])
  expectSearch({ tab: 'decided', targetId: applied.id, entity: 'tool', submitterKind: 'author_agent' })
  expect(within(states).getByRole('button', { name: '대기 1' })).toBeVisible()

  await input.click(screen.getByRole('button', { name: /대상 필터 지우기$/ }))
  await waitFor(() => expect(requests).toHaveLength(12))
  const clearedDecided = { tab: 'decided', entity: 'tool', submitterKind: 'author_agent' }
  const clearedPending = { tab: 'pending', entity: 'tool', submitterKind: 'author_agent' }
  expect(requestsFor('decided')).toEqual([
    decidedBase,
    { tab: 'decided' },
    { ...decidedBase, entity: 'tool' },
    { tab: 'decided' },
    authoredDecided,
    { tab: 'decided' },
    clearedDecided,
    { tab: 'decided' },
  ])
  expect(requestsFor('pending')).toEqual([
    pendingBase,
    { ...pendingBase, entity: 'tool' },
    authoredPending,
    clearedPending,
  ])
  expect(search().has('targetId')).toBe(false)
  expectSearch({ tab: 'decided', entity: 'tool', submitterKind: 'author_agent' })
  expect(screen.queryByRole('button', { name: /대상 필터 지우기$/ })).not.toBeInTheDocument()
  const toolButton = within(kinds).getByRole('button', { name: 'Tool 제안' })
  await waitFor(() => expect(toolButton).toHaveFocus())

  await input.click(within(states).getByRole('button', { name: '대기 1' }))
  expect(await screen.findByRole('link', { name: 'P-18' })).toBeVisible()
  expectSearch({ tab: 'pending', entity: 'tool', submitterKind: 'author_agent' })
  await waitFor(() => expect(requests).toHaveLength(13))
  expect(requestsFor('pending')).toEqual([
    pendingBase,
    { ...pendingBase, entity: 'tool' },
    authoredPending,
    clearedPending,
    clearedPending,
  ])
  expect(requestsFor('decided')).toEqual([
    decidedBase,
    { tab: 'decided' },
    { ...decidedBase, entity: 'tool' },
    { tab: 'decided' },
    authoredDecided,
    { tab: 'decided' },
    clearedDecided,
    { tab: 'decided' },
  ])
})

test('같은 승인 요청을 다시 보내면 멱등 키를 재사용한다', async () => {
  const keys: (string | null)[] = []
  const first = holdResponse()
  let completed = false
  const result: DecisionResult = {
    proposalId,
    state: 'approved',
    decidedBy: user.id,
    decidedAt: '2026-12-18T00:00:00Z',
    rejectionReason: null,
    applied,
  }
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json(
        completed ? { ...proposal, ...result, canDecide: false, decidedByEmail: 'decider@example.org' } : proposal,
      ),
    ),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async ({ request }) => {
      expect(await request.json()).toEqual({ decision: 'approve' })
      keys.push(request.headers.get('Idempotency-Key'))
      if (keys.length === 1) {
        await first.pending
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }
      completed = true
      return HttpResponse.json(result)
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  const approve = await screen.findByRole('button', { name: '승인' })
  approve.focus()
  await input.keyboard('{Enter}')
  try {
    await waitFor(() => expect(approve).toHaveAttribute('aria-disabled', 'true'))
    expect(approve).toHaveFocus()
    await input.keyboard('{Enter}')
    expect(keys).toHaveLength(1)
  } finally {
    first.release()
  }
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  await input.click(screen.getByRole('button', { name: '승인' }))
  expect(await screen.findByRole('link', { name: '브라우저 rev.3 보기' })).toBeVisible()
  expect(keys[0]).toMatch(/^[0-9a-f-]+$/)
  expect(keys).toEqual([keys[0], keys[0]])
})

test('대기 목록은 같은 대상의 수정 제안을 한 카드로 묶고 새 제안은 따로 표시한다', async () => {
  const pendingBase: ProposalSummary = {
    ...decidedBase,
    state: 'pending',
    canDecide: true,
    decidedBy: null,
    decidedAt: null,
    decidedByEmail: undefined,
  }
  const firstUpdate: ProposalSummary = {
    ...pendingBase,
    proposalId: '77777777-7777-4777-8777-777777777777',
    proposalKey: 'P-17',
    operation: 'update',
    targetId: applied.id,
    targetKey: 'TC-107',
    baseRevision: 2,
    name: '환불 이력 조회',
    reason: '첫 번째 수정 제안입니다.',
    submittedAt: localDateTime(currentYear, 12, 15, 14, 19),
  }
  const secondUpdate: ProposalSummary = {
    ...firstUpdate,
    proposalId: '88888888-8888-4888-8888-888888888888',
    proposalKey: 'P-24',
    baseRevision: 3,
    reason: '두 번째 수정 제안입니다.',
    submittedAt: localDateTime(currentYear, 12, 15, 14, 25),
  }
  const created: ProposalSummary = {
    ...pendingBase,
    proposalId: '99999999-9999-4999-8999-999999999999',
    proposalKey: 'P-22',
    name: '장바구니 할인 한도 확인',
    reason: '새로 만드는 제안입니다.',
    baseRevision: null,
    targetId: null,
    targetKey: null,
    submittedAt: localDateTime(currentYear - 1, 12, 15, 14, 21),
  }
  const toolUpdate: ProposalSummary = {
    ...firstUpdate,
    proposalId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    proposalKey: 'P-25',
    entity: 'tool',
    targetKey: '브라우저',
    name: '브라우저',
    reason: 'Tool 수정 제안입니다.',
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), ({ request }) => {
      const tab = new URL(request.url).searchParams.get('tab')
      return HttpResponse.json<ProposalList>({
        items: tab === 'pending' ? [firstUpdate, created, secondUpdate, toolUpdate] : [],
      })
    }),
  )
  await showList('/proposals')
  const updatedTable = await screen.findByRole('table', { name: 'TC · TC-107 · 환불 이력 조회' })
  const updatedCard = updatedTable.closest('article')!
  expect(within(updatedCard).getByText('대기 2')).toBeVisible()
  const updatedTitle = within(updatedCard).getByRole('link', { name: 'TC · TC-107 · 환불 이력 조회' })
  const updatedUrl = new URL(updatedTitle.getAttribute('href') ?? '', 'http://localhost')
  expect(updatedUrl.pathname).toBe(`/tcs/${applied.id}`)
  expect(updatedUrl.searchParams.get('projectId')).toBe(project.id)
  expect(updatedUrl.searchParams.has('rev')).toBe(false)
  expect(
    within(updatedTable)
      .getAllByRole('link')
      .map((link) => link.textContent),
  ).toEqual(['P-17', 'P-24'])
  const updatedRows = within(updatedTable).getAllByRole('row')
  expect(updatedRows[1]).toHaveTextContent('rev.2')
  expect(updatedRows[2]).toHaveTextContent('rev.3')
  expect(within(updatedTable).getByText('첫 번째 수정 제안입니다.')).toBeVisible()

  const createdTable = screen.getByRole('table', { name: '새 TC · 장바구니 할인 한도 확인' })
  const createdCard = createdTable.closest('article')!
  expect(within(createdCard).getByText('대기 1')).toBeVisible()
  expect(within(createdCard).queryByRole('link', { name: '새 TC · 장바구니 할인 한도 확인' })).not.toBeInTheDocument()
  const createdRow = within(createdTable).getAllByRole('row')[1]!
  expect(createdRow).toHaveTextContent('P-22')
  expect(createdRow).toHaveTextContent('새로 만듦')
  expect(createdRow).toHaveTextContent('작성 Agent')
  const time = within(createdRow).getByText(new RegExp(`${currentYear - 1}\\. 12\\. 15\\.`))
  expect(time.tagName).toBe('TIME')
  expect(time).toHaveAttribute('dateTime', localDateTime(currentYear - 1, 12, 15, 14, 21))
  expect(time).toHaveAttribute('title', `${currentYear - 1}. 12. 15. 14:21:00`)

  const toolTable = screen.getByRole('table', { name: 'Tool · 브라우저' })
  const toolCard = toolTable.closest('article')!
  expect(within(toolCard).getByText('대기 1')).toBeVisible()
  const toolTitle = within(toolCard).getByRole('link', { name: 'Tool · 브라우저' })
  expect(toolTitle.getAttribute('href')?.startsWith(`/tools/${applied.id}?`)).toBe(true)
  expect(screen.getAllByRole('table')).toEqual([updatedTable, createdTable, toolTable])
})

test('결정 완료 목록은 승인된 새 제안·수정·거절된 새 제안과 결정 시각을 표시하고 대기 건수를 보여 준다', async () => {
  const requests: Record<string, string>[] = []
  server.use(
    http.get(endpoint(`/projects/${otherProject.id}/proposals`), ({ request }) => {
      const search = Object.fromEntries(new URL(request.url).searchParams)
      requests.push(search)
      return HttpResponse.json<ProposalList>({
        items:
          search.tab === 'pending'
            ? [
                { ...proposal, projectId: otherProject.id },
                {
                  ...proposal,
                  proposalId: '66666666-6666-4666-8666-666666666666',
                  proposalKey: 'P-19',
                  projectId: otherProject.id,
                },
              ]
            : [approvedCreate, approvedUpdate, rejectedCreate].map((item) => ({
                ...item,
                projectId: otherProject.id,
              })),
      })
    }),
  )
  await showList(`/proposals?project=${otherProject.id}&tab=decided`)
  const table = await screen.findByRole('table', { name: '결정 완료한 제안' })
  const states = screen.getByRole('group', { name: '제안 상태' })
  expect(await within(states).findByRole('button', { name: '대기 2' })).toHaveAttribute('aria-pressed', 'false')
  expect(requests.filter((item) => item.tab === 'pending')).toEqual([{ tab: 'pending' }])

  const rowFor = (key: string) => within(table).getByRole('link', { name: key }).closest('tr')!
  const created = rowFor('P-22')
  expect(created).toHaveTextContent('TC · TC-124 · 장바구니 할인 한도 확인')
  const createdTarget = within(created).getByRole('link', { name: 'TC · TC-124 · 장바구니 할인 한도 확인' })
  const createdTargetUrl = new URL(createdTarget.getAttribute('href') ?? '', 'http://localhost')
  expect(createdTargetUrl.pathname).toBe(`/tcs/${applied.id}`)
  expect(createdTargetUrl.searchParams.get('projectId')).toBe(otherProject.id)
  expect(createdTargetUrl.searchParams.has('rev')).toBe(false)
  expect(within(created).getByText('승인')).toBeVisible()
  expect(within(created).getByText(/decider@example\.org/)).toBeVisible()
  expect(within(created).getByText('작성 Agent')).toBeVisible()
  const createdTime = within(created).getByText('12. 15. 14:20')
  expect(createdTime.tagName).toBe('TIME')
  expect(createdTime).toHaveAttribute('dateTime', localDateTime(currentYear, 12, 15, 14, 20))
  expect(createdTime).toHaveAttribute('title', `${currentYear}. 12. 15. 14:20:00`)

  const updated = rowFor('P-17')
  expect(updated).toHaveTextContent('TC · TC-107 · 환불 이력 조회')
  const updatedTarget = within(updated).getByRole('link', { name: 'TC · TC-107 · 환불 이력 조회' })
  expect(updatedTarget.getAttribute('href')?.startsWith(`/tcs/${applied.id}?`)).toBe(true)
  expect(within(updated).getByText('승인')).toBeVisible()
  expect(within(updated).getByText(/reviewer@example\.org/)).toBeVisible()
  expect(within(updated).getByText('12. 15. 11:45')).toBeVisible()
  expect(within(updated).getByText('검토 Agent')).toBeVisible()

  const rejected = rowFor('P-20')
  expect(rejected).toHaveTextContent('새 TC · 새 검사 항목')
  expect(within(rejected).queryByRole('link', { name: '새 TC · 새 검사 항목' })).not.toBeInTheDocument()
  expect(within(rejected).getByText('거절')).toBeVisible()
  expect(within(rejected).getByText(/owner@example\.org/)).toBeVisible()
  const rejectedTime = within(rejected).getByText(`${currentYear - 1}. 12. 15. 14:21`)
  expect(rejectedTime).toHaveAttribute('dateTime', localDateTime(currentYear - 1, 12, 15, 14, 21))
  expect(rejectedTime).toHaveAttribute('title', `${currentYear - 1}. 12. 15. 14:21:00`)
  expect(screen.queryByText(user.id)).not.toBeInTheDocument()

  const link = within(table).getByRole('link', { name: 'P-22' })
  const href = link.getAttribute('href') ?? ''
  expect(href.startsWith(`/proposals/${approvedCreate.proposalId}?`)).toBe(true)
  const params = new URLSearchParams(href.split('?')[1])
  expect(params.get('project')).toBe(otherProject.id)
  expect(params.get('tab')).toBe('decided')
})

test('대기 건수를 읽지 못해도 결정 완료 목록은 그대로 보인다', async () => {
  const requests: Record<string, string>[] = []
  server.use(
    http.get(endpoint(`/projects/${otherProject.id}/proposals`), ({ request }) => {
      const search = Object.fromEntries(new URL(request.url).searchParams)
      requests.push(search)
      if (search.tab === 'pending') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json<ProposalList>({
        items: [{ ...approvedCreate, projectId: otherProject.id }],
      })
    }),
  )
  const { queryClient } = show(`/proposals?project=${otherProject.id}&tab=decided&entity=tc`)
  const table = await screen.findByRole('table', { name: '결정 완료한 제안' })
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  expect(within(table).getByRole('link', { name: 'P-22' })).toBeVisible()
  expect(screen.getByRole('button', { name: '대기' })).toBeVisible()
  expect(screen.getByRole('button', { name: '결정 완료' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(requests.filter((item) => item.tab === 'pending')).toEqual([{ tab: 'pending', entity: 'tc' }])
  expect(requests.filter((item) => item.tab === 'decided')).toEqual([{ tab: 'decided', entity: 'tc' }])
  expect(requests).toHaveLength(2)
})

test.each([
  { row: approvedUpdate, label: 'TC-107 · 환불 이력 조회' },
  { row: toolUpdate, label: '주문 API 응답 확인' },
])(
  '대상 필터는 첫 행의 키와 이름을 보여 주고 지우면 다른 조건은 두고 종류 버튼으로 초점을 옮긴다 ($label)',
  async ({ row, label }) => {
    server.use(
      http.get(endpoint(`/projects/${otherProject.id}/proposals`), ({ request }) => {
        const search = Object.fromEntries(new URL(request.url).searchParams)
        return HttpResponse.json<ProposalList>({
          items: search.tab === 'decided' ? [{ ...row, projectId: otherProject.id }] : [],
        })
      }),
    )
    const { queryClient, input, router } = show(
      `/proposals?${new URLSearchParams({
        project: otherProject.id,
        tab: 'decided',
        entity: row.entity,
        submitterKind: 'review_agent',
        targetId: row.targetId ?? applied.id,
      })}`,
    )
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByText(label)).toBeVisible()
    await input.click(screen.getByRole('button', { name: /대상 필터 지우기$/ }))
    await waitFor(() => expect(screen.queryByRole('button', { name: /대상 필터 지우기$/ })).not.toBeInTheDocument())
    const params = new URLSearchParams(router.state.location.searchStr)
    expect(params.has('targetId')).toBe(false)
    expect(params.get('project')).toBe(otherProject.id)
    expect(params.get('tab')).toBe('decided')
    expect(params.get('entity')).toBe(row.entity)
    expect(params.get('submitterKind')).toBe('review_agent')
    const selected = within(screen.getByRole('group', { name: '제안 종류' })).getByRole('button', {
      name: row.entity === 'tool' ? 'Tool 제안' : 'TC 제안',
    })
    expect(selected).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect(selected).toHaveFocus())
  },
)

const toolListItem = (id: string, name: string): ToolListItem => ({
  id,
  key: name,
  name,
  revision: 1,
  purpose: '도구 목적',
  requiresBrowserSession: false,
  bodyMarkdown: '',
  usedByTcCount: 0,
})
const tcReplacement = {
  categories: [{ id: 'ffffffff-ffff-4fff-8fff-fffffffffff1', name: '판촉' }],
  categoryIds: ['ffffffff-ffff-4fff-8fff-fffffffffff1'],
  name: '장바구니 할인 한도 확인',
  outlineMarkdown: '할인 한도를 넘긴 장바구니의 최종 금액을 확인합니다.',
  exclusiveRun: true,
  steps: [
    { title: '장바구니 합계 조회', bodyMarkdown: '적용된 할인 금액이 상한을 넘지 않는지 확인한다.' },
    { title: '쿠폰 적용 확인', bodyMarkdown: '쿠폰이 합계에 반영되는지 확인한다.' },
  ],
  toolIds: ['tool-1', 'tool-2'],
}
const tcCreate: Proposal = {
  ...proposal,
  entity: 'tc',
  name: tcReplacement.name,
  reason: '주문 전에 장바구니 할인 한도가 적용되는지 확인합니다.',
  replacement: tcReplacement,
}
const toolCreate: Proposal = {
  ...proposal,
  replacement: {
    name: '브라우저',
    purpose: '도구 목적',
    requiresBrowserSession: false,
    bodyMarkdown: '주문 키로 변경 이력을 조회한다.\n\n취소 시각과 상태를 기록한다.',
  },
}

test('새 TC는 만들 내용과 참조 Tool, 승인 안내를 보여 주고 거절 다음 승인 버튼을 둔다', async () => {
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(tcCreate)),
    http.get(endpoint(`/projects/${project.id}/tools`), () =>
      HttpResponse.json<ToolListItem[]>([toolListItem('tool-1', '로그인 도구'), toolListItem('tool-2', '결제 도구')]),
    ),
  )
  show(`/proposals/${proposalId}`)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  expect(screen.getByText('대기')).toBeVisible()
  expect(screen.getByText('새 TC · 장바구니 할인 한도 확인')).toBeVisible()
  expect(screen.getByText('제출')).toBeVisible()
  expect(screen.getByText('작성 Agent')).toBeVisible()
  expect(screen.getByText('사유')).toBeVisible()
  expect(screen.getByText(tcCreate.reason)).toBeVisible()
  expect(screen.getByRole('heading', { name: '만들 내용' })).toBeVisible()
  expect(screen.getByText(tcReplacement.name)).toBeVisible()
  expect(within(screen.getByRole('list', { name: '분류' })).getByRole('listitem')).toHaveTextContent('판촉')
  expect(screen.getByText('단독 실행 · 예')).toBeVisible()
  expect(await screen.findByText('참조 Tool · 로그인 도구, 결제 도구')).toBeVisible()
  expect(screen.getByText(tcReplacement.outlineMarkdown)).toBeVisible()
  expect(screen.getByRole('heading', { name: 'S1 장바구니 합계 조회' })).toBeVisible()
  expect(screen.getByText('적용된 할인 금액이 상한을 넘지 않는지 확인한다.')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'S2 쿠폰 적용 확인' })).toBeVisible()
  expect(screen.getByText('쿠폰이 합계에 반영되는지 확인한다.')).toBeVisible()
  expect(
    within(decisionCard()).getByText('승인하면 새 TC ‘장바구니 할인 한도 확인’을 저장 버전 1로 등록합니다.'),
  ).toBeVisible()
  expect(
    within(decisionCard())
      .getAllByRole('button')
      .map((button) => button.textContent),
  ).toEqual(['거절', '승인'])
})

test.each([
  {
    state: '삭제',
    current: [],
    disabled: true,
    note: '삭제된 분류가 있어 승인할 수 없습니다. 판촉',
    tag: '판촉',
  },
  {
    state: '이름 변경',
    current: [{ id: tcReplacement.categoryIds[0], name: '할인', tcCount: 0 }],
    disabled: false,
    note: '제출 당시 판촉 → 현재 할인',
    tag: '할인',
  },
])('제안한 분류의 $state 상태를 알리고 승인 가능 여부를 맞춘다', async ({ current, disabled, note, tag }) => {
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(tcCreate)),
    http.get(endpoint(`/projects/${project.id}/tc-categories`), () => HttpResponse.json(current)),
  )
  show(`/proposals/${proposalId}`)
  await waitFor(() => expect(document.body).toHaveTextContent(note))
  const items = within(screen.getByRole('list', { name: '분류' })).getAllByRole('listitem')
  expect(items.map((item) => item.textContent)).toEqual([tag])
  const approve = within(decisionCard()).getByRole('button', { name: '승인' })
  if (disabled) expect(approve).toBeDisabled()
  else expect(approve).toBeEnabled()
  expect(within(decisionCard()).getByRole('button', { name: '거절' })).toBeEnabled()
})

test('TC 승인이 기준 리비전 충돌로 거절되면 분류를 다시 읽어 삭제 사유도 함께 알린다', async () => {
  const steps = tcReplacement.steps.map((step, index) => ({ ...step, stepNo: index + 1 }))
  const base = { ...tcReplacement, steps, id: 'tc-1', key: 'TC-104', revision: 1 }
  const tcUpdate: Proposal = {
    ...tcCreate,
    operation: 'update',
    targetId: 'tc-1',
    targetKey: 'TC-104',
    baseRevision: 1,
    base,
    current: base,
  }
  let moved = false
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json(moved ? { ...tcUpdate, current: { ...base, revision: 2 } } : tcUpdate),
    ),
    http.get(endpoint(`/projects/${project.id}/tc-categories`), () =>
      HttpResponse.json(moved ? [] : [{ ...tcReplacement.categories[0], tcCount: 1 }]),
    ),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      moved = true
      return HttpResponse.json({ code: 'STALE_REVISION', retryable: false }, { status: 409 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  const approve = await screen.findByRole('button', { name: '승인' })
  await waitFor(() => expect(approve).toBeEnabled())
  await input.click(approve)
  const card = within(decisionCard())
  expect(await card.findByText('삭제된 분류가 있어 승인할 수 없습니다. 판촉')).toBeVisible()
  expect(card.getByText('기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.')).toBeVisible()
  expect(approve).toBeDisabled()
})

test.each(['조회 중', '조회 실패'])(
  '제안한 분류를 확인하기 전에는 승인할 수 없고 거절은 할 수 있다 (%s)',
  async (state) => {
    const held = holdResponse()
    let fail = state === '조회 실패'
    server.use(
      http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
      http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(tcCreate)),
      http.get(endpoint(`/projects/${project.id}/tc-categories`), async () => {
        if (fail) return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
        if (state === '조회 중') await held.pending
        return HttpResponse.json([{ ...tcReplacement.categories[0], tcCount: 1 }])
      }),
    )
    const { input } = show(`/proposals/${proposalId}`)
    const approve = await screen.findByRole('button', { name: '승인' })
    const card = within(decisionCard())
    if (state === '조회 중') expect(await card.findByText('분류를 불러오는 중')).toBeVisible()
    else expect(await card.findByRole('alert')).toHaveTextContent('분류를 불러오지 못했습니다.')
    expect(approve).toBeDisabled()
    expect(card.getByRole('button', { name: '거절' })).toBeEnabled()
    if (state === '조회 중') held.release()
    else {
      fail = false
      await input.click(card.getByRole('button', { name: '다시 시도' }))
    }
    await waitFor(() => expect(approve).toBeEnabled())
  },
)

test('분류 조회가 거절되면 뒤이은 일시 오류에도 읽어 둔 현재 분류 이름을 보이지 않는다', async () => {
  let status = 200
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(tcCreate)),
    http.get(endpoint(`/projects/${project.id}/tc-categories`), () => {
      requests += 1
      if (status === 200) return HttpResponse.json([{ ...tcReplacement.categories[0], name: '할인', tcCount: 0 }])
      return HttpResponse.json({ code: status === 403 ? 'FORBIDDEN' : 'UNAVAILABLE', retryable: false }, { status })
    }),
  )
  show(`/proposals/${proposalId}`)
  expect(await screen.findByText('제출 당시 판촉 → 현재 할인')).toBeVisible()
  for (const next of [403, 503]) {
    status = next
    const seen = requests
    refetchOnFocus()
    await waitFor(() => expect(requests).toBeGreaterThan(seen))
    expect(await within(decisionCard()).findByRole('alert')).toHaveTextContent('분류를 불러오지 못했습니다.')
    expect(screen.queryByText('할인')).not.toBeInTheDocument()
    expect(screen.queryByText(/현재 할인$/)).not.toBeInTheDocument()
    expect(within(decisionCard()).getByRole('button', { name: '승인' })).toBeDisabled()
  }
})

test('분류가 없는 TC 제안은 분류를 읽지 못해도 승인할 수 있다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json<Proposal>({ ...tcCreate, replacement: { ...tcReplacement, categories: [], categoryIds: [] } }),
    ),
    http.get(endpoint(`/projects/${project.id}/tc-categories`), () =>
      HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 }),
    ),
  )
  const { queryClient } = show(`/proposals/${proposalId}`)
  await waitFor(() => expect(queryClient.getQueryState(['tc-categories', user.id, project.id])?.status).toBe('error'))
  expect(screen.getByRole('button', { name: '승인' })).toBeEnabled()
  expect(within(decisionCard()).queryByRole('alert')).not.toBeInTheDocument()
})

test('새 TC 제안을 승인하면 TC 수를 담은 프로젝트 목록을 다시 읽는다', async () => {
  let projectRequests = 0
  let decided = false
  const created = { ...tcCreate, replacement: { ...tcReplacement, categories: [], categoryIds: [] } }
  const approved: DecisionResult = {
    proposalId,
    state: 'approved',
    decidedBy: user.id,
    decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
    rejectionReason: null,
    applied,
  }
  server.use(
    http.get(endpoint('/projects'), () => {
      projectRequests += 1
      return HttpResponse.json([project, otherProject])
    }),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json<Proposal>(decided ? { ...created, ...approved, canDecide: false } : created),
    ),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      decided = true
      return HttpResponse.json(approved)
    }),
  )
  const { queryClient, input } = show(`/proposals/${proposalId}`)
  await waitForProjects(queryClient, user.id)
  const approve = await screen.findByRole('button', { name: '승인' })
  await waitFor(() => expect(approve).toBeEnabled())
  await input.click(approve)
  await waitFor(() => expect(projectRequests).toBe(2))
})

test('참조 Tool 목록을 읽지 못해도 새 TC 제안과 참조 ID를 보여 준다', async () => {
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(tcCreate)),
    http.get(endpoint(`/projects/${project.id}/tools`), () =>
      HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 }),
    ),
  )
  const { queryClient } = show(`/proposals/${proposalId}`)
  await waitFor(() => expect(queryClient.getQueryState(['tools', user.id, project.id])?.status).toBe('error'))
  expect(await screen.findByText('참조 Tool · tool-1, tool-2')).toBeVisible()
  expect(screen.getByRole('heading', { name: '만들 내용' })).toBeVisible()
  expect(screen.getByText(tcReplacement.name)).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test.each([
  { name: '장바구니 합계', particle: '를' },
  { name: '장바구니 확인', particle: '을' },
  { name: 'Cart 1', particle: '을' },
])('새 TC 승인 안내는 이름의 마지막 한글 받침에 맞춰 조사를 고른다 ($name)', async ({ name, particle }) => {
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json<Proposal>({ ...tcCreate, name, replacement: { ...tcReplacement, name, toolIds: [] } }),
    ),
  )
  show(`/proposals/${proposalId}`)
  expect(await screen.findByText(`승인하면 새 TC ‘${name}’${particle} 저장 버전 1로 등록합니다.`)).toBeVisible()
})

test('새 Tool은 용도와 브라우저 필요 여부, 사용법을 만들 내용에 보여 준다', async () => {
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(toolCreate)))
  show(`/proposals/${proposalId}`)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  expect(screen.getByText('새 Tool · 브라우저')).toBeVisible()
  expect(screen.getByRole('heading', { name: '만들 내용' })).toBeVisible()
  expect(screen.getByText('도구 목적')).toBeVisible()
  expect(screen.getByText('실행에 필요한 브라우저 · 불필요')).toBeVisible()
  expect(screen.getByText('주문 키로 변경 이력을 조회한다.')).toBeVisible()
  expect(screen.getByText('취소 시각과 상태를 기록한다.')).toBeVisible()
  expect(within(decisionCard()).getByText('승인하면 새 Tool ‘브라우저’를 저장 버전 1로 등록합니다.')).toBeVisible()
  expect(
    within(decisionCard())
      .getAllByRole('button')
      .map((button) => button.textContent),
  ).toEqual(['거절', '승인'])
})

test('결정 완료된 제안을 처음 열면 결과로 초점을 옮기지 않는다', async () => {
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(decidedProposal)))
  show(`/proposals/${proposalId}`)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  expect(within(decisionCard()).getByRole('heading', { name: '거절 사유' })).toBeVisible()
  expect(within(decisionCard()).getByText(decidedProposal.rejectionReason ?? '')).toBeVisible()
  expect(decisionResult()).not.toHaveFocus()
})

test('결정을 기다리는 동안 사용자가 초점을 옮기면 결정 결과로 빼앗지 않는다', async () => {
  const response = holdResponse()
  const approved: DecisionResult = {
    proposalId,
    state: 'approved',
    decidedBy: user.id,
    decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
    rejectionReason: null,
    applied,
  }
  let completed = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json(
        completed ? { ...proposal, ...approved, canDecide: false, decidedByEmail: 'decider@example.org' } : proposal,
      ),
    ),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async () => {
      await response.pending
      completed = true
      return HttpResponse.json(approved)
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  const close = screen.getByRole('link', { name: '닫기 · 제안 목록으로 돌아가기' })
  close.focus()
  expect(close).toHaveFocus()
  try {
    response.release()
    expect(await screen.findByRole('link', { name: '브라우저 rev.3 보기' })).toBeVisible()
    expect(close).toHaveFocus()
    expect(decisionResult()).not.toHaveFocus()
  } finally {
    response.release()
  }
})

test('승인된 새 TC 상세는 현재 버전 대상 링크와 승인 버전 결과 링크를 연다', async () => {
  const approvedTc: Proposal = {
    ...tcCreate,
    state: 'approved',
    canDecide: false,
    decidedBy: user.id,
    decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
    decidedByEmail: 'decider@example.org',
    applied: { id: applied.id, key: 'TC-124', revision: 1 },
    targetKey: '',
  }
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(approvedTc)),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json<ToolListItem[]>([])),
  )
  show(`/proposals/${proposalId}`)
  const target = await screen.findByRole('link', { name: 'TC · TC-124 · 장바구니 할인 한도 확인' })
  const targetUrl = new URL(target.getAttribute('href') ?? '', 'http://localhost')
  expect(targetUrl.pathname).toBe(`/tcs/${applied.id}`)
  expect(targetUrl.searchParams.get('projectId')).toBe(project.id)
  expect(targetUrl.searchParams.has('rev')).toBe(false)
  const result = within(decisionCard()).getByRole('link', { name: 'TC-124 rev.1 보기' })
  const resultUrl = new URL(result.getAttribute('href') ?? '', 'http://localhost')
  expect(resultUrl.pathname).toBe(`/tcs/${applied.id}`)
  expect(resultUrl.searchParams.get('projectId')).toBe(project.id)
  expect(resultUrl.searchParams.get('rev')).toBe('1')
  expect(within(decisionCard()).getByText('승인')).toBeVisible()
  expect(within(decisionCard()).getByText('· decider@example.org ·')).toBeVisible()
  expect(within(decisionCard()).getByText('12. 15. 14:20')).toBeVisible()
  expect(decisionResult()).not.toHaveFocus()
})

test('기존 항목 변경 상세는 현재 버전 대상과 변경 전후 비교를 보여 준다', async () => {
  const updateCase: Proposal = {
    ...proposal,
    proposalKey: 'P-23',
    entity: 'tc',
    operation: 'update',
    targetId: applied.id,
    targetKey: 'TC-107',
    baseRevision: 2,
    name: '환불 이력 조회',
    reason: '환불 이력 조회 기준을 제안합니다.',
    replacement: {
      categories: [{ id: 'ffffffff-ffff-4fff-8fff-fffffffffff2', name: '환불' }],
      categoryIds: ['ffffffff-ffff-4fff-8fff-fffffffffff2'],
      name: '환불 이력 조회',
      outlineMarkdown: '환불 이력을 조회한다.',
      exclusiveRun: false,
      steps: [],
      toolIds: [],
    },
    base: {
      categories: [{ id: 'ffffffff-ffff-4fff-8fff-fffffffffff2', name: '환불' }],
      categoryIds: ['ffffffff-ffff-4fff-8fff-fffffffffff2'],
      id: applied.id,
      key: 'TC-107',
      name: '환불 이력 조회',
      revision: 2,
      outlineMarkdown: '환불 이력을 조회한다.',
      exclusiveRun: false,
      steps: [],
      toolIds: [],
    },
    current: {
      categories: [{ id: 'ffffffff-ffff-4fff-8fff-fffffffffff2', name: '환불' }],
      categoryIds: ['ffffffff-ffff-4fff-8fff-fffffffffff2'],
      id: applied.id,
      key: 'TC-107',
      name: '환불 이력 조회',
      revision: 3,
      outlineMarkdown: '환불 이력을 조회한다.',
      exclusiveRun: false,
      steps: [],
      toolIds: [],
    },
  }
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(updateCase)))
  show(`/proposals/${proposalId}`)
  const target = await screen.findByRole('link', { name: 'TC · TC-107 · 환불 이력 조회' })
  const targetUrl = new URL(target.getAttribute('href') ?? '', 'http://localhost')
  expect(targetUrl.pathname).toBe(`/tcs/${applied.id}`)
  expect(targetUrl.searchParams.get('projectId')).toBe(project.id)
  expect(targetUrl.searchParams.has('rev')).toBe(false)
  const comparison = compareCard()
  expect(comparison).toBeVisible()
  const basis = within(comparison).getByRole('group', { name: '비교 기준' })
  expect(within(basis).getByRole('button', { name: '지금 내용과 비교' })).toHaveAttribute('aria-pressed', 'true')
  expect(within(basis).getByRole('button', { name: '제안을 낸 때와 비교' })).toHaveAttribute('aria-pressed', 'false')
  expect(within(comparison).getByText('변경 없음')).toBeVisible()
  expect(within(decisionCard()).getByText('승인하면 TC-107의 새 저장 버전으로 저장합니다.')).toBeVisible()
  expect(screen.getByText(/기준 rev\.2/)).toBeVisible()
})

test('기존 Tool 제안은 바뀐 용도와 사용법만 변경 전후로 보여 준다', async () => {
  const currentTool = {
    id: applied.id,
    key: '배송 조회',
    name: '배송 조회',
    revision: 2,
    purpose: '기존 용도',
    requiresBrowserSession: false,
    bodyMarkdown: '기존 사용법\n바뀌지 않은 둘째 줄',
  }
  const row: Proposal = {
    ...update,
    targetKey: '배송 조회',
    name: '배송 조회',
    baseRevision: 2,
    replacement: {
      name: '배송 조회',
      purpose: '새 용도',
      requiresBrowserSession: false,
      bodyMarkdown: '새 사용법\n바뀌지 않은 둘째 줄',
    },
    base: currentTool,
    current: currentTool,
  }
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(row)))
  show(`/proposals/${proposalId}`)

  expect(await screen.findByRole('heading', { name: '변경 전후 비교' })).toBeVisible()
  const comparison = compareCard()
  expect(within(comparison).getByText('지금 내용과 비교')).toBeVisible()
  expect(within(comparison).queryByRole('group', { name: '비교 기준' })).not.toBeInTheDocument()
  expect(
    within(comparison)
      .getAllByRole('heading', { level: 3 })
      .map((heading) => heading.textContent),
  ).toEqual(['용도', '사용법'])
  expect(within(comparison).getByText('기존 용도').closest('del')).toBeVisible()
  expect(within(comparison).getByText('새 용도').closest('ins')).toBeVisible()
  expect(within(comparison).getByText('기존 사용법').closest('del')).toBeVisible()
  expect(within(comparison).getByText('새 사용법').closest('ins')).toBeVisible()
  expect(within(comparison).getAllByText('바뀌지 않은 둘째 줄')).toHaveLength(2)
  expect(within(comparison).queryByRole('heading', { name: '이름' })).not.toBeInTheDocument()
  expect(within(comparison).queryByRole('heading', { name: '실행에 필요한 브라우저' })).not.toBeInTheDocument()
})

test('기존 TC 제안은 새 단계 둘과 지운 단계, 바뀐 순서를 변경 전후로 보여 준다', async () => {
  const baseSteps = [
    { stepNo: 1, title: '첫 단계', bodyMarkdown: '첫 본문' },
    { stepNo: 4, title: '지울 단계', bodyMarkdown: '지울 본문' },
    { stepNo: 2, title: '둘째 단계', bodyMarkdown: '둘째 본문' },
  ]
  const saved = {
    categoryIds: [],
    categories: [],
    id: applied.id,
    key: 'TC-107',
    name: '환불 이력 조회',
    revision: 2,
    outlineMarkdown: '',
    exclusiveRun: false,
    steps: baseSteps,
    toolIds: [],
  }
  const row: Proposal = {
    ...proposal,
    proposalKey: 'P-31',
    entity: 'tc',
    operation: 'update',
    targetId: applied.id,
    targetKey: 'TC-107',
    baseRevision: 2,
    name: '환불 이력 조회',
    reason: '단계를 바꿉니다.',
    replacement: {
      name: '환불 이력 조회',
      outlineMarkdown: '',
      exclusiveRun: false,
      steps: [
        { stepNo: 2, title: '둘째 단계', bodyMarkdown: '둘째 본문' },
        { title: '새 단계 하나', bodyMarkdown: '새 본문 하나' },
        { title: '새 단계 둘', bodyMarkdown: '새 본문 둘' },
        { stepNo: 1, title: '첫 단계', bodyMarkdown: '첫 본문' },
      ],
      toolIds: [],
    },
    base: saved,
    current: saved,
  }
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(row)))
  show(`/proposals/${proposalId}`)

  expect(await screen.findByRole('heading', { name: '변경 전후 비교' })).toBeVisible()
  const comparison = compareCard()
  expect(within(comparison).getByText('지금 내용과 비교')).toBeVisible()
  expect(
    within(comparison)
      .getAllByRole('heading', { level: 3 })
      .map((heading) => heading.textContent),
  ).toEqual(['추가된 단계', '추가된 단계', '삭제된 단계', '단계 순서'])
  expect(within(comparison).getByText('S2 새 단계 하나').closest('ins')).toBeVisible()
  expect(within(comparison).getByText('S3 새 단계 둘').closest('ins')).toBeVisible()
  expect(within(comparison).getByText('S2 지울 단계').closest('del')).toBeVisible()
  expect(within(comparison).getByText('S1 둘째 단계 (변경 전 S3)').closest('ins')).toBeVisible()
})

const malformedToolRow: Proposal = {
  ...update,
  targetKey: '배송 조회',
  name: '배송 조회',
  baseRevision: 2,
  replacement: {
    name: 7,
    purpose: null,
    requiresBrowserSession: 'yes',
    bodyMarkdown: ['사용법'],
    steps: '형식이 다름',
    toolIds: [1, null],
  },
  base: {
    id: applied.id,
    key: '배송 조회',
    name: '배송 조회',
    revision: 2,
    purpose: '도구 목적',
    requiresBrowserSession: true,
    bodyMarkdown: '사용법',
  },
  current: {
    id: applied.id,
    key: '배송 조회',
    name: '배송 조회',
    revision: 2,
    purpose: '도구 목적',
    requiresBrowserSession: true,
    bodyMarkdown: '사용법',
  },
}
const malformedCaseRow: Proposal = {
  ...proposal,
  proposalKey: 'P-32',
  entity: 'tc',
  operation: 'update',
  targetId: applied.id,
  targetKey: 'TC-107',
  baseRevision: 2,
  name: '환불 이력 조회',
  replacement: {
    name: false,
    outlineMarkdown: 3,
    exclusiveRun: 'yes',
    steps: { title: '잘못된 단계' },
    toolIds: [1, null],
  },
  base: {
    categoryIds: [],
    categories: [],
    id: applied.id,
    key: 'TC-107',
    name: '환불 이력 조회',
    revision: 2,
    outlineMarkdown: '개요',
    exclusiveRun: false,
    steps: [{ stepNo: 1, title: '단계', bodyMarkdown: '본문' }],
    toolIds: [],
  },
  current: {
    categoryIds: [],
    categories: [],
    id: applied.id,
    key: 'TC-107',
    name: '환불 이력 조회',
    revision: 2,
    outlineMarkdown: '개요',
    exclusiveRun: false,
    steps: [{ stepNo: 1, title: '단계', bodyMarkdown: '본문' }],
    toolIds: [],
  },
}

test.each([
  { label: 'Tool', row: malformedToolRow },
  { label: 'TC', row: malformedCaseRow },
])('형식이 잘못된 replacement에서도 $label 비교 화면이 깨지지 않는다', async ({ row }) => {
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(row)),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json<ToolListItem[]>([])),
  )
  show(`/proposals/${proposalId}`)

  expect(await screen.findByRole('heading', { name: '변경 전후 비교' })).toBeVisible()
  const comparison = compareCard()
  expect(within(comparison).getByRole('heading', { name: '이름', level: 3 })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('TC 비교는 참조 Tool 목록을 읽지 못해도 ID로 비교를 보여 준다', async () => {
  const row: Proposal = {
    ...malformedCaseRow,
    replacement: {
      name: '환불 이력 조회',
      outlineMarkdown: '개요',
      exclusiveRun: false,
      steps: [{ stepNo: 1, title: '단계', bodyMarkdown: '본문' }],
      toolIds: ['tool-b'],
    },
    base: { ...malformedCaseRow.base!, toolIds: ['tool-a'] },
    current: { ...malformedCaseRow.current!, toolIds: ['tool-a'] },
  }
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(row)),
    http.get(endpoint(`/projects/${project.id}/tools`), () =>
      HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 }),
    ),
  )
  const { queryClient } = show(`/proposals/${proposalId}`)

  await waitFor(() => expect(queryClient.getQueryState(['tools', user.id, project.id])?.status).toBe('error'))
  const comparison = compareCard()
  expect(within(comparison).getByRole('heading', { name: '참조 Tool', level: 3 })).toBeVisible()
  expect(within(comparison).getByText('tool-a').closest('del')).toBeVisible()
  expect(within(comparison).getByText('tool-b').closest('ins')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('기준이 바뀐 대기 제안은 두 비교 기준을 오가도 요청과 초점, 스크롤을 바꾸지 않는다', async () => {
  const saved = (revision: number, outlineMarkdown: string) => ({
    categoryIds: [],
    categories: [],
    id: applied.id,
    key: 'TC-107',
    name: '환불 이력 조회',
    revision,
    outlineMarkdown,
    exclusiveRun: false,
    steps: [{ stepNo: 1, title: '단계', bodyMarkdown: '본문' }],
    toolIds: ['tool-a'],
  })
  const row: Proposal = {
    ...proposal,
    proposalKey: 'P-33',
    entity: 'tc',
    operation: 'update',
    targetId: applied.id,
    targetKey: 'TC-107',
    baseRevision: 2,
    name: '환불 이력 조회',
    reason: '개요를 바꿉니다.',
    replacement: {
      name: '환불 이력 조회',
      outlineMarkdown: '제안 개요',
      exclusiveRun: false,
      steps: [{ stepNo: 1, title: '단계', bodyMarkdown: '본문' }],
      toolIds: ['tool-a'],
    },
    base: saved(2, '기준 개요'),
    current: saved(4, '현재 개요'),
  }
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(row)),
    http.get(endpoint(`/projects/${project.id}/tools`), () =>
      HttpResponse.json<ToolListItem[]>([toolListItem('tool-a', '주문 조회')]),
    ),
  )
  const { queryClient, input } = show(`/proposals/${proposalId}`)

  expect(await screen.findByRole('heading', { name: '제안 P-33' })).toBeVisible()
  await waitFor(() => expect(queryClient.getQueryState(['tools', user.id, project.id])?.status).toBe('success'))
  const comparison = compareCard()
  const basis = within(comparison).getByRole('group', { name: '비교 기준' })
  const currentButton = within(basis).getByRole('button', { name: '지금 내용과 비교' })
  const baseButton = within(basis).getByRole('button', { name: '제안을 낸 때와 비교' })
  expect(currentButton).toHaveAttribute('aria-pressed', 'true')
  expect(baseButton).toHaveAttribute('aria-pressed', 'false')
  expect(within(comparison).getByText('현재 개요').closest('del')).toBeVisible()
  expect(within(comparison).getByText('제안 개요').closest('ins')).toBeVisible()
  const link = within(comparison).getByRole('link', { name: '제안을 낸 뒤 바뀐 내용 보기' })
  const url = new URL(link.getAttribute('href') ?? '', 'http://localhost')
  expect(url.pathname).toBe(`/tcs/${applied.id}`)
  expect(url.searchParams.get('projectId')).toBe(project.id)
  expect(url.searchParams.get('from')).toBe('2')
  expect(url.searchParams.get('to')).toBe('4')
  expect(within(decisionCard()).getByText('기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.')).toBeVisible()
  expect(within(decisionCard()).getByRole('button', { name: '승인' })).toBeDisabled()
  expect(within(decisionCard()).getByRole('button', { name: '거절' })).toBeEnabled()

  const scroller = document.querySelector<HTMLElement>('[data-scroll-restoration-id="main"]')
  expect(scroller).not.toBeNull()
  scroller!.scrollTop = 96
  const requests: string[] = []
  const listener = (event: { request: Request }) => {
    requests.push(event.request.url)
  }
  server.events.on('request:start', listener)
  try {
    await input.click(baseButton)
    expect(baseButton).toHaveAttribute('aria-pressed', 'true')
    expect(currentButton).toHaveAttribute('aria-pressed', 'false')
    expect(baseButton).toHaveFocus()
    expect(scroller!.scrollTop).toBe(96)
    expect(within(comparison).getByText('기준 개요').closest('del')).toBeVisible()
    expect(within(comparison).getByText('제안 개요').closest('ins')).toBeVisible()
    expect(within(comparison).queryByText('현재 개요')).not.toBeInTheDocument()
    expect(within(decisionCard()).getByText('기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.')).toBeVisible()
    expect(within(decisionCard()).getByRole('button', { name: '승인' })).toBeDisabled()
    expect(within(decisionCard()).getByRole('button', { name: '거절' })).toBeEnabled()

    await input.click(currentButton)
    expect(currentButton).toHaveAttribute('aria-pressed', 'true')
    expect(baseButton).toHaveAttribute('aria-pressed', 'false')
    expect(currentButton).toHaveFocus()
    expect(scroller!.scrollTop).toBe(96)
    expect(within(comparison).getByText('현재 개요').closest('del')).toBeVisible()
    expect(within(comparison).queryByText('기준 개요')).not.toBeInTheDocument()
    expect(requests).toEqual([])
  } finally {
    server.events.removeListener('request:start', listener)
  }
})

test.each<{ label: string; state: 'approved' | 'rejected' }>([
  { label: '승인', state: 'approved' },
  { label: '거절', state: 'rejected' },
])('$label 상태의 제안은 현재 버전이 더 올라가도 제안을 낸 때와 비교한다', async ({ state }) => {
  const saved = (revision: number, purpose: string) => ({
    id: applied.id,
    key: '배송 조회',
    name: '배송 조회',
    revision,
    purpose,
    requiresBrowserSession: false,
    bodyMarkdown: '배송 조회 방법',
  })
  const row: Proposal = {
    ...update,
    state,
    canDecide: false,
    decidedBy: user.id,
    decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
    decidedByEmail: 'owner@example.org',
    targetKey: '배송 조회',
    name: '배송 조회',
    baseRevision: 2,
    replacement: {
      name: '배송 조회',
      purpose: '제안 용도',
      requiresBrowserSession: false,
      bodyMarkdown: '배송 조회 방법',
    },
    base: saved(2, '제출 당시 용도'),
    current: saved(5, '나중에 바뀐 용도'),
  }
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(row)))
  show(`/proposals/${proposalId}`)

  expect(await screen.findByRole('heading', { name: '변경 전후 비교' })).toBeVisible()
  const comparison = compareCard()
  expect(within(comparison).getByText('제안을 낸 때와 비교')).toBeVisible()
  expect(within(comparison).queryByRole('group', { name: '비교 기준' })).not.toBeInTheDocument()
  expect(within(comparison).getByText('제출 당시 용도').closest('del')).toBeVisible()
  expect(within(comparison).getByText('제안 용도').closest('ins')).toBeVisible()
  expect(within(comparison).queryByText('나중에 바뀐 용도')).not.toBeInTheDocument()
})

test.each([
  { id: proposalId, code: 'NOT_FOUND', status: 404 },
  { id: 'zzz', code: 'INVALID_PAYLOAD', status: 422 },
])('제안을 불러오는 동안과 조회가 $status일 때 같은 조건의 닫기 링크를 보여 준다', async ({ id, code, status }) => {
  const pending = holdResponse()
  let detailRequests = 0
  server.use(
    http.get(endpoint(`/proposals/${id}`), async () => {
      detailRequests += 1
      await pending.pending
      return HttpResponse.json({ code, reason: code, retryable: false }, { status })
    }),
  )
  show(`/proposals/${id}?project=${project.id}&tab=decided&entity=tc`)
  expect(await screen.findByRole('heading', { name: '제안' })).toBeVisible()
  const close = screen.getByRole('link', { name: '닫기 · 제안 목록으로 돌아가기' })
  expect(close).toBeVisible()
  const loadingUrl = new URL(close.getAttribute('href') ?? '', 'http://localhost')
  expect(loadingUrl.pathname).toBe('/proposals')
  expect(loadingUrl.searchParams.get('project')).toBe(project.id)
  expect(loadingUrl.searchParams.get('tab')).toBe('decided')
  expect(loadingUrl.searchParams.get('entity')).toBe('tc')
  expect(screen.getByText('제안을 불러오는 중')).toBeVisible()
  pending.release()
  try {
    expect(await screen.findByRole('alert')).toHaveTextContent('제안을 찾을 수 없습니다.')
    expect(detailRequests).toBe(1)
    expect(screen.getByRole('heading', { name: '제안' })).toBeVisible()
    expect(screen.getByRole('link', { name: '닫기 · 제안 목록으로 돌아가기' })).toBeVisible()
  } finally {
    pending.release()
  }
})

test('다른 사용자로 바뀐 탭에서는 결정 요청을 보내지 않고 권한 오류를 보여 준다', async () => {
  const post = vi.fn()
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(proposal)),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      post()
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await screen.findByRole('button', { name: '승인' })
  sessionStorage.setItem('qarness-web:tab-user', 'other-user')
  await input.click(screen.getByRole('button', { name: '승인' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('이 제안을 처리할 권한이 없습니다.')
  expect(post).not.toHaveBeenCalled()
})

const renamedTargetId = '89dc1ad3-9ef5-4299-9da8-7d0f32c09a70'
const renamedPending: ProposalSummary = {
  ...approvedUpdate,
  proposalId: '66666666-6666-4666-8666-666666666666',
  proposalKey: 'P-26',
  entity: 'tool',
  operation: 'update',
  state: 'pending',
  canDecide: true,
  decidedBy: null,
  decidedAt: null,
  decidedByEmail: undefined,
  rejectionReason: null,
  applied: null,
  targetId: renamedTargetId,
  targetKey: '배송 조회',
  baseRevision: 2,
  name: '배송 상태 조회',
  reason: '배송 조회 이름을 더 분명하게 바꿉니다.',
}
const renamedApproved: ProposalSummary = {
  ...renamedPending,
  proposalId: '77777777-7777-4777-8777-777777777777',
  proposalKey: 'P-27',
  state: 'approved',
  canDecide: false,
  decidedBy: user.id,
  decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
  decidedByEmail: 'reviewer@example.org',
  applied: { id: renamedTargetId, key: '배송 상태 조회', revision: 3 },
}

test.each([
  { tab: 'pending', row: renamedPending, label: '대기 목록' },
  { tab: 'decided', row: renamedApproved, label: '결정 완료 목록' },
])('Tool 이름을 바꾸는 제안($label)은 키와 새 이름을 함께 보여 준다', async ({ tab, row }) => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), ({ request }) => {
      const params = new URL(request.url).searchParams
      return HttpResponse.json<ProposalList>({ items: params.get('tab') === tab ? [row] : [] })
    }),
  )
  await showList(`/proposals?project=${project.id}&tab=${tab}`)
  const link = await screen.findByRole('link', { name: 'Tool · 배송 조회 · 배송 상태 조회' })
  const url = new URL(link.getAttribute('href') ?? '', 'http://localhost')
  expect(url.pathname).toBe(`/tools/${renamedTargetId}`)
  expect(url.searchParams.get('projectId')).toBe(project.id)
  expect(url.searchParams.has('rev')).toBe(false)
})

test('Tool 이름을 바꾸는 제안은 상세 대상에도 키와 새 이름을 함께 보여 준다', async () => {
  const renameTool: Proposal = {
    ...update,
    proposalKey: 'P-28',
    name: '배송 상태 조회',
    targetKey: '배송 조회',
    targetId: renamedTargetId,
    replacement: {
      name: '배송 상태 조회',
      purpose: '배송 상태를 조회한다.',
      requiresBrowserSession: false,
      bodyMarkdown: '배송 상태를 조회한다.',
    },
    base: {
      id: renamedTargetId,
      key: '배송 조회',
      name: '배송 조회',
      revision: 2,
      purpose: '배송을 조회한다.',
      requiresBrowserSession: false,
      bodyMarkdown: '배송을 조회한다.',
    },
    current: {
      id: renamedTargetId,
      key: '배송 조회',
      name: '배송 조회',
      revision: 3,
      purpose: '배송을 조회한다.',
      requiresBrowserSession: false,
      bodyMarkdown: '배송을 조회한다.',
    },
  }
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(renameTool)))
  show(`/proposals/${proposalId}`)
  const link = await screen.findByRole('link', { name: 'Tool · 배송 조회 · 배송 상태 조회' })
  const url = new URL(link.getAttribute('href') ?? '', 'http://localhost')
  expect(url.pathname).toBe(`/tools/${renamedTargetId}`)
  expect(url.searchParams.get('projectId')).toBe(project.id)
  expect(url.searchParams.has('rev')).toBe(false)
  expect(within(decisionCard()).getByText('승인하면 배송 조회의 새 저장 버전으로 저장합니다.')).toBeVisible()
})

const blankToolReplacement = {
  name: '배송 조회',
  purpose: '배송 상태를 조회한다.',
  requiresBrowserSession: false,
  bodyMarkdown: '   ',
}
const blankToolCreate: Proposal = {
  ...proposal,
  proposalKey: 'P-29',
  name: '배송 조회',
  reason: '배송 조회 Tool을 추가합니다.',
  replacement: blankToolReplacement,
}
const toolDefinition = {
  id: renamedTargetId,
  key: '배송 조회',
  name: '배송 조회',
  purpose: '배송 상태를 조회한다.',
  requiresBrowserSession: false,
  bodyMarkdown: '배송 상태를 조회한다.',
}
const blankToolUpdate: Proposal = {
  ...proposal,
  proposalKey: 'P-30',
  operation: 'update',
  targetId: renamedTargetId,
  targetKey: '배송 조회',
  baseRevision: 2,
  name: '배송 조회',
  reason: '사용법을 비웁니다.',
  replacement: blankToolReplacement,
  base: { ...toolDefinition, revision: 2 },
  current: { ...toolDefinition, revision: 2 },
}

test.each([
  { label: '생성', row: blankToolCreate },
  { label: '변경', row: blankToolUpdate },
])('사용법이 빈 Tool $label 제안은 승인을 막고 안내를 설명으로 가리킨다', async ({ row }) => {
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(row)))
  show(`/proposals/${proposalId}`)
  expect(await screen.findByRole('heading', { name: `제안 ${row.proposalKey}` })).toBeVisible()
  const card = decisionCard()
  expect(within(card).getByText('사용법이 비어 있어 승인할 수 없습니다.')).toBeVisible()
  const approve = within(card).getByRole('button', { name: '승인' })
  expect(approve).toBeDisabled()
  expect(approve).toHaveAccessibleDescription('사용법이 비어 있어 승인할 수 없습니다.')
  expect(within(card).getByRole('button', { name: '거절' })).toBeEnabled()
})

test('사용법이 비고 기준도 바뀐 Tool 변경은 두 안내를 함께 보이고 승인을 막는다', async () => {
  const row: Proposal = {
    ...blankToolUpdate,
    current: { ...toolDefinition, revision: 4 },
  }
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(row)))
  show(`/proposals/${proposalId}`)
  expect(await screen.findByRole('heading', { name: `제안 ${row.proposalKey}` })).toBeVisible()
  const card = decisionCard()
  expect(within(card).getByText('기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.')).toBeVisible()
  expect(within(card).getByText('사용법이 비어 있어 승인할 수 없습니다.')).toBeVisible()
  const approve = within(card).getByRole('button', { name: '승인' })
  expect(approve).toBeDisabled()
  expect(approve).toHaveAccessibleDescription(
    '기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요. 사용법이 비어 있어 승인할 수 없습니다.',
  )
  expect(within(card).getByRole('button', { name: '거절' })).toBeEnabled()
})

test('결정 권한이 없으면 사용법이 빈 Tool 제안에도 권한 안내만 보인다', async () => {
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json({ ...blankToolCreate, canDecide: false })),
  )
  show(`/proposals/${proposalId}`)
  expect(await screen.findByRole('heading', { name: '제안 P-29' })).toBeVisible()
  const card = decisionCard()
  expect(within(card).getByText('이 제안을 결정할 권한이 없습니다.')).toBeVisible()
  expect(within(card).queryByText('사용법이 비어 있어 승인할 수 없습니다.')).not.toBeInTheDocument()
})

test('거절 창을 연 뒤 다시 읽은 결과 권한이 없으면 창을 닫고 권한 안내로 초점을 옮긴다', async () => {
  let lost = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json(lost ? { ...proposal, canDecide: false } : proposal),
    ),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '거절' }))
  expect(await screen.findByRole('dialog')).toBeVisible()
  lost = true
  refetchOnFocus()
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  const notice = within(decisionCard()).getByText('이 제안을 결정할 권한이 없습니다.')
  expect(notice).toBeVisible()
  expect(notice).toHaveFocus()
})

test('권한을 잃어도 결정 요청이 끝나기 전에는 거절 창을 닫지 않는다', async () => {
  const response = holdResponse()
  let lost = false
  let decisionRequests = 0
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json(lost ? { ...proposal, canDecide: false } : proposal),
    ),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async () => {
      decisionRequests += 1
      await response.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '거절' }))
  const dialog = within(await screen.findByRole('dialog'))
  await input.type(dialog.getByRole('textbox', { name: '거절 사유' }), '권한이 사라져도 남는 사유')
  await input.click(dialog.getByRole('button', { name: '거절' }))
  await waitFor(() => expect(decisionRequests).toBe(1))
  lost = true
  refetchOnFocus()
  expect(await screen.findByText('이 제안을 결정할 권한이 없습니다.')).toBeVisible()
  expect(screen.getByRole('dialog')).toBeVisible()
  try {
    response.release()
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(within(decisionCard()).getByText('이 제안을 결정할 권한이 없습니다.')).toHaveFocus()
  } finally {
    response.release()
  }
})

test('거절 요청을 기다리는 동안과 실패한 뒤에도 거절 버튼에 초점이 남는다', async () => {
  const response = holdResponse()
  const requested = holdResponse()
  let requests = 0
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(proposal)),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async ({ request }) => {
      requests += 1
      expect(await request.json()).toEqual({ decision: 'reject', reason: '확인할 사유' })
      requested.release()
      await response.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '거절' }))
  const dialog = within(await screen.findByRole('dialog'))
  const reason = dialog.getByRole('textbox', { name: '거절 사유' })
  await input.type(reason, '확인할 사유')
  const submit = dialog.getByRole('button', { name: '거절' })
  submit.focus()
  await input.keyboard('{Enter}')
  await requested.pending
  try {
    await waitFor(() => expect(submit).toHaveAttribute('aria-disabled', 'true'))
    expect(submit).toHaveFocus()
    await input.keyboard('{Enter}')
  } finally {
    response.release()
  }
  expect(await dialog.findByRole('alert')).toBeVisible()
  expect(reason).toHaveValue('확인할 사유')
  expect(submit).toHaveFocus()
  expect(requests).toBe(1)
})

test('거절 창을 연 뒤 다시 읽는 동안 거절 버튼을 비활성화하고 쓰던 사유를 남긴다', async () => {
  const refetch = holdResponse()
  let requests = 0
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      requests += 1
      if (requests > 1) await refetch.pending
      return HttpResponse.json(proposal)
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '거절' }))
  const dialog = within(await screen.findByRole('dialog'))
  const reason = dialog.getByRole('textbox', { name: '거절 사유' })
  await input.type(reason, '다시 읽는 동안 남는 사유')
  const submit = dialog.getByRole('button', { name: '거절' })
  expect(submit).toBeEnabled()
  refetchOnFocus()
  await waitFor(() => expect(requests).toBe(2))
  await waitFor(() => expect(submit).toHaveAttribute('aria-disabled', 'true'))
  expect(reason).toHaveValue('다시 읽는 동안 남는 사유')
  try {
    refetch.release()
    await waitFor(() => expect(submit).not.toHaveAttribute('aria-disabled'))
    expect(reason).toHaveValue('다시 읽는 동안 남는 사유')
  } finally {
    refetch.release()
  }
})

test('거절 창을 연 뒤 다시 읽기에 실패해도 거절 버튼을 비활성화하고 쓰던 사유를 남긴다', async () => {
  let failed = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => {
      if (failed) return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 500 })
      return HttpResponse.json(proposal)
    }),
  )
  const { queryClient, input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '거절' }))
  const dialog = within(await screen.findByRole('dialog'))
  const reason = dialog.getByRole('textbox', { name: '거절 사유' })
  await input.type(reason, '실패해도 남는 사유')
  expect(dialog.getByRole('button', { name: '거절' })).toBeEnabled()
  failed = true
  refetchOnFocus()
  await waitFor(() => expect(queryClient.getQueryState(['proposal', user.id, proposalId])?.status).toBe('error'))
  await waitFor(() => expect(dialog.getByRole('button', { name: '거절' })).toHaveAttribute('aria-disabled', 'true'))
  expect(dialog.getByRole('textbox', { name: '거절 사유' })).toHaveValue('실패해도 남는 사유')
})

test('다른 사람의 결정이 먼저 보인 뒤 409를 받아도 결정 결과로 초점을 옮긴다', async () => {
  const response = holdResponse()
  let afterDecision = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(afterDecision ? decidedProposal : proposal)),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async () => {
      await response.pending
      return HttpResponse.json({ code: 'ALREADY_DECIDED', retryable: false }, { status: 409 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  afterDecision = true
  refetchOnFocus()
  expect(await screen.findByRole('heading', { name: '거절 사유' })).toBeVisible()
  expect(decisionResult()).toHaveTextContent('거절')
  expect(decisionResult()).not.toHaveFocus()
  try {
    response.release()
    await waitFor(() => expect(decisionResult()).toHaveFocus())
    expect(decisionResult()).toHaveTextContent('거절')
    expect(screen.getByText('이미 결정된 제안입니다. 최신 결과를 확인하세요.')).toBeVisible()
  } finally {
    response.release()
  }
})

test('409 뒤 다시 읽기에 실패해도 이미 결정된 사실을 유지하고 409 안내로 초점을 옮긴다', async () => {
  let conflict = false
  let failed = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => {
      if (failed) return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 500 })
      if (conflict) return HttpResponse.json(decidedProposal)
      return HttpResponse.json(proposal)
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      conflict = true
      failed = true
      return HttpResponse.json({ code: 'ALREADY_DECIDED', retryable: false }, { status: 409 })
    }),
  )
  const { queryClient, input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '거절' }))
  const dialog = within(await screen.findByRole('dialog'))
  await input.type(dialog.getByRole('textbox', { name: '거절 사유' }), '거절 사유')
  await input.click(dialog.getByRole('button', { name: '거절' }))
  await waitFor(() => expect(queryClient.getQueryState(['proposal', user.id, proposalId])?.status).toBe('error'))
  const message = await screen.findByText('이미 결정된 제안입니다. 최신 결과를 확인하세요.')
  await waitFor(() => expect(message).toHaveFocus())
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.getByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(screen.queryByText('대기')).not.toBeInTheDocument()
  expect(screen.queryByText(/승인하면/)).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '승인' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '거절' })).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { name: '제안 P-18' })).toBeVisible()
  failed = false
  refetchOnFocus()
  expect(await screen.findByRole('heading', { name: '거절 사유' })).toBeVisible()
  expect(decisionResult()).toHaveTextContent('거절')
  expect(screen.queryByText('대기')).not.toBeInTheDocument()
})

function pendingUpdate(
  proposalId: string,
  proposalKey: string,
  entity: 'tc' | 'tool',
  targetKey: string,
  name: string,
  baseRevision = 2,
): ProposalSummary {
  return {
    ...approvedUpdate,
    proposalId,
    proposalKey,
    entity,
    operation: 'update',
    state: 'pending',
    canDecide: true,
    decidedBy: null,
    decidedAt: null,
    decidedByEmail: undefined,
    rejectionReason: null,
    applied: null,
    targetId: applied.id,
    targetKey,
    baseRevision,
    name,
    reason: '사유',
  }
}

test.each([
  {
    label: 'TC 이름이 다르면 키만 (정순)',
    items: [
      pendingUpdate('41000000-0000-4000-8000-000000000001', 'P-41', 'tc', 'TC-107', '환불 이력 조회'),
      pendingUpdate('41000000-0000-4000-8000-000000000002', 'P-42', 'tc', 'TC-107', '환불 이력 상세 조회'),
    ],
    title: 'TC · TC-107',
  },
  {
    label: 'TC 이름이 다르면 키만 (역순)',
    items: [
      pendingUpdate('41000000-0000-4000-8000-000000000002', 'P-42', 'tc', 'TC-107', '환불 이력 상세 조회'),
      pendingUpdate('41000000-0000-4000-8000-000000000001', 'P-41', 'tc', 'TC-107', '환불 이력 조회'),
    ],
    title: 'TC · TC-107',
  },
  {
    label: 'TC 이름이 같으면 이름까지',
    items: [
      pendingUpdate('41000000-0000-4000-8000-000000000001', 'P-41', 'tc', 'TC-107', '환불 이력 조회'),
      pendingUpdate('41000000-0000-4000-8000-000000000002', 'P-42', 'tc', 'TC-107', '환불 이력 조회'),
    ],
    title: 'TC · TC-107 · 환불 이력 조회',
  },
  {
    label: 'Tool 이름이 다르면 키만 (정순)',
    items: [
      pendingUpdate('41000000-0000-4000-8000-000000000003', 'P-43', 'tool', '배송 조회', '배송 상태 조회'),
      pendingUpdate('41000000-0000-4000-8000-000000000004', 'P-44', 'tool', '배송 조회', '배송 취소 조회'),
    ],
    title: 'Tool · 배송 조회',
  },
  {
    label: 'Tool 이름이 다르면 키만 (역순)',
    items: [
      pendingUpdate('41000000-0000-4000-8000-000000000004', 'P-44', 'tool', '배송 조회', '배송 취소 조회'),
      pendingUpdate('41000000-0000-4000-8000-000000000003', 'P-43', 'tool', '배송 조회', '배송 상태 조회'),
    ],
    title: 'Tool · 배송 조회',
  },
  {
    label: 'Tool 이름이 같으면 이름까지',
    items: [
      pendingUpdate('41000000-0000-4000-8000-000000000003', 'P-43', 'tool', '배송 조회', '배송 상태 조회'),
      pendingUpdate('41000000-0000-4000-8000-000000000004', 'P-44', 'tool', '배송 조회', '배송 상태 조회'),
    ],
    title: 'Tool · 배송 조회 · 배송 상태 조회',
  },
  {
    label: '기준 저장 버전이 가장 큰 제안의 키를 쓴다 (정순)',
    items: [
      pendingUpdate('41000000-0000-4000-8000-000000000005', 'P-45', 'tc', 'TC-107', '환불 이력 조회', 2),
      pendingUpdate('41000000-0000-4000-8000-000000000006', 'P-46', 'tc', 'TC-110', '환불 이력 상세 조회', 3),
    ],
    title: 'TC · TC-110',
  },
  {
    label: '기준 저장 버전이 가장 큰 제안의 키를 쓴다 (역순)',
    items: [
      pendingUpdate('41000000-0000-4000-8000-000000000006', 'P-46', 'tc', 'TC-110', '환불 이력 상세 조회', 3),
      pendingUpdate('41000000-0000-4000-8000-000000000005', 'P-45', 'tc', 'TC-107', '환불 이력 조회', 2),
    ],
    title: 'TC · TC-110',
  },
])('같은 항목의 대기 카드 제목은 제안 이름에 따라 달라진다 ($label)', async ({ items, title }) => {
  server.use(http.get(endpoint(`/projects/${project.id}/proposals`), () => HttpResponse.json<ProposalList>({ items })))
  await showList(`/proposals?project=${project.id}&tab=pending`)
  const heading = await screen.findByRole('heading', { name: title })
  expect(heading).toBeVisible()
  expect(within(heading).getByRole('link', { name: title })).toBeVisible()
  expect(await screen.findByRole('table', { name: title })).toBeVisible()
  expect(screen.getByRole('link', { name: items[0]!.proposalKey })).toBeVisible()
  expect(screen.getByRole('link', { name: items[1]!.proposalKey })).toBeVisible()
})

const forbiddenPost = () => HttpResponse.json({ code: 'FORBIDDEN', retryable: false }, { status: 403 })

test('403 뒤 다시 읽은 제안이 권한을 되찾으면 처리 권한 오류 글을 지운다', async () => {
  let stage = 0
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json(stage === 1 ? { ...proposal, canDecide: false } : { ...proposal, canDecide: true }),
    ),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      stage = 1
      return forbiddenPost()
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  expect(await screen.findByText('이 제안을 처리할 권한이 없습니다.')).toBeVisible()
  expect(within(decisionCard()).getByText('이 제안을 결정할 권한이 없습니다.')).toBeVisible()
  stage = 2
  refetchOnFocus()
  await waitFor(() => expect(screen.queryByText('이 제안을 처리할 권한이 없습니다.')).not.toBeInTheDocument())
  expect(within(decisionCard()).getByRole('button', { name: '승인' })).toBeEnabled()
})

test('403 직후 다시 읽은 제안에 아직 결정 권한이 있으면 오류 글을 남긴다', async () => {
  const refetch = holdResponse()
  let forbidden = false
  let refetchRequests = 0
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (!forbidden) return HttpResponse.json(proposal)
      refetchRequests += 1
      await refetch.pending
      return HttpResponse.json({ ...proposal, canDecide: true })
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      forbidden = true
      return forbiddenPost()
    }),
  )
  const { queryClient, input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  await waitFor(() => expect(refetchRequests).toBe(1))
  refetch.release()
  try {
    await waitFor(() => expect(queryClient.getQueryState(['proposal', user.id, proposalId])?.fetchStatus).toBe('idle'))
    expect(await screen.findByText('이 제안을 처리할 권한이 없습니다.')).toBeVisible()
  } finally {
    refetch.release()
  }
})

test('409를 받은 직후 최신 결과를 읽는 동안에도 안내 글이 보이고 그 글로 초점을 옮긴다', async () => {
  const refetch = holdResponse()
  let conflict = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (!conflict) return HttpResponse.json(proposal)
      await refetch.pending
      return HttpResponse.json(decidedProposal)
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      conflict = true
      return HttpResponse.json({ code: 'ALREADY_DECIDED', retryable: false }, { status: 409 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  const message = await screen.findByText('이미 결정된 제안입니다. 최신 결과를 확인하세요.')
  await waitFor(() => expect(message).toHaveFocus())
  expect(screen.queryByRole('button', { name: '승인' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '거절' })).not.toBeInTheDocument()
  try {
    refetch.release()
    expect(await screen.findByRole('heading', { name: '거절 사유' })).toBeVisible()
    await waitFor(() => expect(decisionResult()).toHaveFocus())
  } finally {
    refetch.release()
  }
})

test('409 뒤 사용자가 X로 초점을 옮기면 결과로 초점을 옮기지 않는다', async () => {
  const refetch = holdResponse()
  let conflict = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (!conflict) return HttpResponse.json(proposal)
      await refetch.pending
      return HttpResponse.json(decidedProposal)
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      conflict = true
      return HttpResponse.json({ code: 'ALREADY_DECIDED', retryable: false }, { status: 409 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  const message = await screen.findByText('이미 결정된 제안입니다. 최신 결과를 확인하세요.')
  await waitFor(() => expect(message).toHaveFocus())
  const close = screen.getByRole('link', { name: '닫기 · 제안 목록으로 돌아가기' })
  close.focus()
  expect(close).toHaveFocus()
  try {
    refetch.release()
    expect(await screen.findByRole('heading', { name: '거절 사유' })).toBeVisible()
    await waitFor(() => expect(close).toHaveFocus())
    expect(decisionResult()).not.toHaveFocus()
  } finally {
    refetch.release()
  }
})

test('409 응답 전에 사용자가 X로 초점을 옮기면 안내 글과 결과 어느 쪽으로도 초점을 옮기지 않는다', async () => {
  const response = holdResponse()
  const refetch = holdResponse()
  let conflict = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (!conflict) return HttpResponse.json(proposal)
      await refetch.pending
      return HttpResponse.json(decidedProposal)
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async () => {
      await response.pending
      conflict = true
      return HttpResponse.json({ code: 'ALREADY_DECIDED', retryable: false }, { status: 409 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  await waitFor(() => expect(screen.getByRole('button', { name: '승인' })).toHaveAttribute('aria-disabled', 'true'))
  const close = screen.getByRole('link', { name: '닫기 · 제안 목록으로 돌아가기' })
  close.focus()
  expect(close).toHaveFocus()
  try {
    response.release()
    expect(await screen.findByText('이미 결정된 제안입니다. 최신 결과를 확인하세요.')).toBeVisible()
    await waitFor(() => expect(close).toHaveFocus())
    expect(screen.queryByRole('button', { name: '승인' })).not.toBeInTheDocument()
    refetch.release()
    expect(await screen.findByRole('heading', { name: '거절 사유' })).toBeVisible()
    await waitFor(() => expect(close).toHaveFocus())
    expect(decisionResult()).not.toHaveFocus()
  } finally {
    response.release()
    refetch.release()
  }
})

test('409 뒤 다시 읽기가 실패하는 동안 X로 옮긴 초점을 그대로 둔다', async () => {
  const refetch = holdResponse()
  let conflict = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (!conflict) return HttpResponse.json(proposal)
      await refetch.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 500 })
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      conflict = true
      return HttpResponse.json({ code: 'ALREADY_DECIDED', retryable: false }, { status: 409 })
    }),
  )
  const { queryClient, input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  const message = await screen.findByText('이미 결정된 제안입니다. 최신 결과를 확인하세요.')
  await waitFor(() => expect(message).toHaveFocus())
  const close = screen.getByRole('link', { name: '닫기 · 제안 목록으로 돌아가기' })
  close.focus()
  try {
    refetch.release()
    await waitFor(() => expect(queryClient.getQueryState(['proposal', user.id, proposalId])?.status).toBe('error'))
    await waitFor(() => expect(close).toHaveFocus())
    expect(message).not.toHaveFocus()
  } finally {
    refetch.release()
  }
})

test.each([
  { code: 'FORBIDDEN', status: 403, message: '이 제안을 처리할 권한이 없습니다.' },
  { code: 'NOT_FOUND', status: 404, message: '제안을 찾을 수 없습니다.' },
])(
  '제안 상세 다시 읽기가 $code 뒤 503이어도 옛 내용을 숨기고 다시 성공하면 보여 준다',
  async ({ code, status, message }) => {
    let phase: 'initial' | 'denied' | 'unavailable' | 'restored' = 'initial'
    let requests = 0
    server.use(
      http.get(endpoint(`/proposals/${proposalId}`), () => {
        requests += 1
        if (phase === 'initial' || phase === 'restored') return HttpResponse.json(proposal)
        if (phase === 'denied') return HttpResponse.json({ code, reason: code, retryable: false }, { status })
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }),
    )
    const { queryClient } = show(`/proposals/${proposalId}?project=${project.id}`)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
    expect(screen.getByText('화면을 확인합니다.')).toBeVisible()

    phase = 'denied'
    refetchOnFocus()
    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    expect(requests).toBe(2)
    expect(screen.getByRole('heading', { name: '제안' })).toBeVisible()
    expect(screen.queryByRole('heading', { name: '제안 P-18' })).not.toBeInTheDocument()
    expect(screen.queryByText('화면을 확인합니다.')).not.toBeInTheDocument()

    phase = 'unavailable'
    refetchOnFocus()
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.'),
    )
    expect(screen.getByRole('heading', { name: '제안' })).toBeVisible()
    expect(screen.queryByRole('heading', { name: '제안 P-18' })).not.toBeInTheDocument()
    expect(screen.queryByText('화면을 확인합니다.')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '승인' })).not.toBeInTheDocument()
    await waitFor(() => expect(queryClient.getQueryState(['proposal', user.id, proposalId])?.fetchStatus).toBe('idle'))

    phase = 'restored'
    refetchOnFocus()
    expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
    expect(await screen.findByText('화면을 확인합니다.')).toBeVisible()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '승인' })).toBeVisible()
  },
)

test('제안 상세에서 접근 거절 뒤 다른 화면에 갔다 돌아와 다시 읽기가 503이어도 옛 내용을 보이지 않는다', async () => {
  let phase: 'initial' | 'denied' | 'unavailable' = 'initial'
  let detailRequests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), () =>
      HttpResponse.json<ProposalList>({ items: [proposal] }),
    ),
    http.get(endpoint(`/proposals/${proposalId}`), () => {
      detailRequests += 1
      if (phase === 'initial') return HttpResponse.json(proposal)
      if (phase === 'denied')
        return HttpResponse.json({ code: 'FORBIDDEN', reason: 'forbidden', retryable: false }, { status: 403 })
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input } = show(`/proposals/${proposalId}?project=${project.id}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  expect(screen.getByText('화면을 확인합니다.')).toBeVisible()
  phase = 'denied'
  refetchOnFocus()
  expect(await screen.findByRole('alert')).toHaveTextContent('이 제안을 처리할 권한이 없습니다.')
  expect(screen.queryByText('화면을 확인합니다.')).not.toBeInTheDocument()

  await input.click(screen.getByRole('link', { name: '닫기 · 제안 목록으로 돌아가기' }))
  const link = await screen.findByRole('link', { name: 'P-18' })
  phase = 'unavailable'
  await input.click(link)
  await waitFor(() => expect(detailRequests).toBeGreaterThanOrEqual(3))
  await waitFor(() => expect(queryClient.getQueryState(['proposal', user.id, proposalId])?.fetchStatus).toBe('idle'))
  await waitFor(() =>
    expect(screen.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.'),
  )
  expect(screen.getByRole('heading', { name: '제안' })).toBeVisible()
  expect(screen.queryByRole('heading', { name: '제안 P-18' })).not.toBeInTheDocument()
  expect(screen.queryByText('화면을 확인합니다.')).not.toBeInTheDocument()
})

test('제안 상세 다시 읽기가 거절 없이 503이면 내용을 유지한다', async () => {
  let phase: 'initial' | 'unavailable' = 'initial'
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      phase === 'initial'
        ? HttpResponse.json(proposal)
        : HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 }),
    ),
  )
  const { queryClient } = show(`/proposals/${proposalId}?project=${project.id}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  phase = 'unavailable'
  refetchOnFocus()
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(screen.getByRole('heading', { name: '제안 P-18' })).toBeVisible()
  expect(screen.getByText('화면을 확인합니다.')).toBeVisible()
  expect(screen.getByRole('heading', { name: '결정' })).toBeVisible()
})

test('제안 결정 중 403으로 숨겨진 뒤 결정이 성공하고 다음 조회가 503이어도 옛 내용을 보이지 않는다', async () => {
  const decisionStarted = holdResponse()
  const decisionHeld = holdResponse()
  const nextStarted = holdResponse()
  const nextHeld = holdResponse()
  let phase: 'initial' | 'denied' | 'unavailable' | 'restored' = 'initial'
  let heldNext = false
  const approved: DecisionResult = {
    proposalId,
    state: 'approved',
    decidedBy: user.id,
    decidedAt: localDateTime(currentYear, 12, 15, 14, 20),
    rejectionReason: null,
    applied,
  }
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (phase === 'initial') return HttpResponse.json(proposal)
      if (phase === 'denied')
        return HttpResponse.json({ code: 'FORBIDDEN', reason: 'forbidden', retryable: false }, { status: 403 })
      if (phase === 'unavailable') {
        if (!heldNext) {
          heldNext = true
          nextStarted.release()
          await nextHeld.pending
        }
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }
      return HttpResponse.json(decidedProposal)
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async () => {
      decisionStarted.release()
      await decisionHeld.pending
      return HttpResponse.json(approved)
    }),
  )
  const { queryClient, input } = show(`/proposals/${proposalId}?project=${project.id}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '승인' }))
  await decisionStarted.pending
  phase = 'denied'
  refetchOnFocus()
  expect(await screen.findByRole('alert')).toHaveTextContent('이 제안을 처리할 권한이 없습니다.')
  expect(screen.queryByRole('heading', { name: '제안 P-18' })).not.toBeInTheDocument()
  expect(screen.queryByText('화면을 확인합니다.')).not.toBeInTheDocument()

  phase = 'unavailable'
  decisionHeld.release()
  await nextStarted.pending
  expect(await screen.findByRole('status')).toHaveTextContent('제안을 불러오는 중')
  expect(screen.queryByRole('heading', { name: '제안 P-18' })).not.toBeInTheDocument()
  expect(screen.queryByText('화면을 확인합니다.')).not.toBeInTheDocument()

  nextHeld.release()
  await waitFor(() => expect(queryClient.getQueryState(['proposal', user.id, proposalId])?.fetchStatus).toBe('idle'))
  await waitFor(() =>
    expect(screen.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.'),
  )
  expect(screen.queryByRole('heading', { name: '제안 P-18' })).not.toBeInTheDocument()
  expect(screen.queryByText('화면을 확인합니다.')).not.toBeInTheDocument()

  phase = 'restored'
  refetchOnFocus()
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('다른 제안으로 바로 바뀌면 거절 창과 쓰던 사유를 남기지 않는다', async () => {
  const otherProposalId = '55555555-5555-4555-8555-555555555555'
  const otherProposal: Proposal = {
    ...proposal,
    proposalId: otherProposalId,
    proposalKey: 'P-19',
    name: '다른 제안',
    reason: '다른 사유입니다.',
  }
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(proposal)),
    http.get(endpoint(`/proposals/${otherProposalId}`), () => HttpResponse.json(otherProposal)),
  )
  const { queryClient, input, router } = show(`/proposals/${proposalId}?project=${project.id}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '거절' }))
  const dialog = within(await screen.findByRole('dialog', { name: '제안 P-18을 거절할까요?' }))
  await input.type(dialog.getByRole('textbox', { name: '거절 사유' }), '쓰던 사유')
  act(() => {
    void router.navigate({
      to: '/proposals/$proposalId',
      params: { proposalId: otherProposalId },
      search: { project: project.id },
    })
  })
  expect(await screen.findByRole('heading', { name: '제안 P-19' })).toBeVisible()
  expect(screen.queryByRole('dialog', { name: '제안 P-19를 거절할까요?' })).not.toBeInTheDocument()
  expect(screen.queryByDisplayValue('쓰던 사유')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '승인' })).toBeVisible()
  expect(screen.getByRole('button', { name: '거절' })).toBeVisible()
})

test('다른 제안으로 바로 바뀌면 결정 오류와 충돌 상태를 남기지 않는다', async () => {
  const otherProposalId = '66666666-6666-4666-8666-666666666666'
  const otherProposal: Proposal = {
    ...proposal,
    proposalId: otherProposalId,
    proposalKey: 'P-20',
    name: '또 다른 제안',
    reason: '또 다른 사유입니다.',
  }
  const conflictStarted = holdResponse()
  const conflictHeld = holdResponse()
  let conflict = false
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (!conflict) return HttpResponse.json(proposal)
      conflictStarted.release()
      await conflictHeld.pending
      return HttpResponse.json(decidedProposal)
    }),
    http.get(endpoint(`/proposals/${otherProposalId}`), () => HttpResponse.json(otherProposal)),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      conflict = true
      return HttpResponse.json({ code: 'ALREADY_DECIDED', retryable: false }, { status: 409 })
    }),
  )
  const { queryClient, input, router } = show(`/proposals/${proposalId}?project=${project.id}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '승인' }))
  await conflictStarted.pending
  expect(await screen.findByText('이미 결정된 제안입니다. 최신 결과를 확인하세요.')).toBeVisible()
  try {
    act(() => {
      void router.navigate({
        to: '/proposals/$proposalId',
        params: { proposalId: otherProposalId },
        search: { project: project.id },
      })
    })
    expect(await screen.findByRole('heading', { name: '제안 P-20' })).toBeVisible()
    expect(screen.queryByText('이미 결정된 제안입니다. 최신 결과를 확인하세요.')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '승인' })).toBeVisible()
    expect(screen.getByRole('button', { name: '거절' })).toBeVisible()
  } finally {
    conflictHeld.release()
  }
})

// 이 화면은 effect 의존성에서 proposal.isFetching을 읽어 조회 종료만으로 다시 그려진다.
test('제안 결정 중 403 뒤 결정 성공과 같은 데이터 조회 성공으로 거절이 풀리면 내용을 보여 준다', async () => {
  const decisionStarted = holdResponse()
  const decisionHeld = holdResponse()
  const nextStarted = holdResponse()
  const nextHeld = holdResponse()
  let phase: 'initial' | 'denied' | 'sameSuccess' = 'initial'
  const decidedAt = localDateTime(currentYear, 12, 15, 14, 20)
  const decidedRow: Proposal = {
    ...proposal,
    state: 'approved',
    decidedBy: user.id,
    decidedAt,
    rejectionReason: null,
    applied,
    canDecide: false,
  }
  const approved: DecisionResult = {
    proposalId,
    state: 'approved',
    decidedBy: user.id,
    decidedAt,
    rejectionReason: null,
    applied,
  }
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), async () => {
      if (phase === 'initial') return HttpResponse.json(proposal)
      if (phase === 'denied')
        return HttpResponse.json({ code: 'FORBIDDEN', reason: 'forbidden', retryable: false }, { status: 403 })
      nextStarted.release()
      await nextHeld.pending
      return HttpResponse.json(decidedRow)
    }),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async () => {
      decisionStarted.release()
      await decisionHeld.pending
      return HttpResponse.json(approved)
    }),
  )
  const { queryClient, input } = show(`/proposals/${proposalId}?project=${project.id}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '승인' }))
  await decisionStarted.pending
  phase = 'denied'
  refetchOnFocus()
  expect(await screen.findByRole('alert')).toHaveTextContent('이 제안을 처리할 권한이 없습니다.')
  expect(screen.queryByRole('heading', { name: '제안 P-18' })).not.toBeInTheDocument()

  phase = 'sameSuccess'
  decisionHeld.release()
  await nextStarted.pending
  expect(await screen.findByRole('status')).toHaveTextContent('제안을 불러오는 중')
  expect(queryClient.getQueryData<Proposal>(['proposal', user.id, proposalId])?.state).toBe('approved')
  expect(screen.queryByRole('heading', { name: '제안 P-18' })).not.toBeInTheDocument()
  nextHeld.release()
  expect(await screen.findByRole('heading', { name: '제안 P-18' })).toBeVisible()
  expect(screen.queryByRole('status')).not.toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test.each(sessionsWithExpiry.flatMap((session) => ['승인', '거절'].map((action) => ({ action, session }))))(
  '제안 $action 요청이 거절되면 세션을 확인한다 · $session',
  async ({ session, action }) => {
    const { deny, check } = forbidWrite(server, user, session)
    server.use(
      http.get(endpoint('/proposals/' + proposalId), () => HttpResponse.json(proposal)),
      http.post(endpoint('/proposals/' + proposalId + '/decision'), deny),
    )
    const { input } = show('/proposals/' + proposalId)
    await input.click(await screen.findByRole('button', { name: action }))
    if (action === '거절') {
      const dialog = within(await screen.findByRole('dialog'))
      await input.type(dialog.getByRole('textbox', { name: '거절 사유' }), '검토')
      await input.click(dialog.getByRole('button', { name: action }))
    }
    await check('이 제안을 처리할 권한이 없습니다.', '요청을 완료하지 못했습니다. 다시 시도하세요.')
  },
)

test.each([
  { row: blankToolCreate, reason: '사용법이 비어 있어 승인할 수 없습니다.' },
  { row: update, reason: '기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.' },
  { row: tcCreate, reason: '삭제된 분류가 있어 승인할 수 없습니다. 판촉' },
])('끊겨도 승인할 수 없는 이유를 유지한다 · $reason', async ({ row, reason }) => {
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(row)),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json<ToolListItem[]>([])),
  )
  show(`/proposals/${proposalId}`)
  const approve = await screen.findByRole('button', { name: '승인' })
  await waitFor(() => expect(approve).toHaveAccessibleDescription(reason))
  await waitFor(() => expect(streams.current()?.opened).toBe(true))
  streams.autoOpen = false
  act(() => streams.current()?.fail())
  await screen.findByText(/^서버 연결 끊김/)
  expect(approve).toHaveAccessibleDescription(reason)
  expect(approve).toBeDisabled()
})
