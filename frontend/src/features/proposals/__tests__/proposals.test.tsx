import '@testing-library/jest-dom/vitest'

import { focusManager, onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type { CurrentUser, DecisionResult, Proposal, ProposalList, ToolDetail } from '@/api/schema.gen'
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
const project = { id: 'ed2dedf8-825e-494c-a377-dbd662dd3739', name: '프로젝트', key: 'QA', tcCount: 0 }
const otherProject = { id: 'de0f21fa-8b41-4127-ab84-95045a3ab1ab', name: '다른 프로젝트', key: 'OTHER', tcCount: 0 }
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
const decidedProposal: Proposal = {
  ...proposal,
  canDecide: false,
  state: 'rejected',
  decidedBy: user.id,
  decidedAt: '2026-12-18T00:00:00Z',
  rejectionReason: '다른 사람이 결정한 사유입니다.',
  applied: null,
}
const server = setupServer(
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
  expect(await screen.findByRole('link', { name: 'P-18 브라우저' })).toBeVisible()
  expect(requests).toEqual([{ path: listPath, projectsReleased: true }])
  expect(screen.queryByText('프로젝트를 불러오는 중')).not.toBeInTheDocument()
})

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
  await input.click(await screen.findByRole('link', { name: 'P-18 브라우저' }))
  expect(await screen.findByRole('heading', { name: 'P-18 브라우저' })).toBeVisible()
  expect(screen.getByText('작성 Agent')).toBeVisible()
  expect(screen.getByRole('heading', { name: '사용 방법' })).toBeVisible()
  expect(screen.queryByRole('button', { name: '위조 승인' })).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '승인' }))
  const link = await screen.findByRole('link', { name: '브라우저 · 리비전 3 보기' })
  await input.click(link)
  expect(await screen.findByRole('heading', { name: '브라우저', level: 1 })).toBeVisible()
  expect(await screen.findByText('승인 당시 내용')).toBeVisible()
})

test('거절 창은 결정 영향을 알리고 범위를 벗어난 사유를 차단하며 취소 뒤 초점을 돌려준다', async () => {
  const decide = vi.fn()
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(proposal)),
    http.post(endpoint(`/proposals/${proposalId}/decision`), () => {
      decide()
      return HttpResponse.json({ code: 'UNAVAILABLE' }, { status: 503 })
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  const trigger = await screen.findByRole('button', { name: '거절' })
  await input.click(trigger)
  const dialog = await screen.findByRole('dialog', { name: '제안 P-18을 거절할까요?' })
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
  let rejected: DecisionResult | undefined
  let requests = 0
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () =>
      HttpResponse.json(rejected ? { ...proposal, ...rejected, canDecide: false } : proposal),
    ),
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
  if (length > 160) {
    const collapsed = await screen.findByText('거절 사유 보기')
    expect(collapsed.closest('details')).not.toHaveAttribute('open')
    await input.click(collapsed)
  }
  expect(await screen.findByText(rejectionReason)).toBeVisible()
  expect(requests).toBe(1)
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

test('결정 권한이 없는 대기 제안에는 승인과 거절 버튼이 없다', async () => {
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json({ ...proposal, canDecide: false })))
  show(`/proposals/${proposalId}`)
  expect(await screen.findByRole('heading', { name: 'P-18 브라우저' })).toBeVisible()
  expect(screen.queryByRole('button', { name: '승인' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '거절' })).not.toBeInTheDocument()
})

test('기준 리비전이 바뀌면 승인만 비활성화한다', async () => {
  server.use(http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(update)))
  show(`/proposals/${proposalId}`)
  expect(await screen.findByRole('button', { name: '승인' })).toBeDisabled()
  expect(screen.getByRole('button', { name: '거절' })).toBeEnabled()
  expect(screen.getByText('기준 리비전이 바뀌었습니다. 현재 내용과 비교하세요.')).toBeVisible()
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
    expect(await screen.findByRole('heading', { name: '대기 중인 Agent 제안이 없습니다.' })).toBeVisible()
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
  expect(requests).toEqual([filters, { tab: 'decided' }])
  await input.click(screen.getByRole('button', { name: '필터 초기화' }))
  expect(await screen.findByRole('link', { name: 'P-18 브라우저' })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherProject.name} · 프로젝트 선택` })).toBeVisible()
  expect(screen.getByRole('button', { name: '결정 완료' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('combobox', { name: '대상' })).toHaveTextContent('전체')
  expect(screen.getByRole('combobox', { name: '제출 주체' })).toHaveTextContent('전체')
  expect(screen.getByRole('link', { name: 'P-18 브라우저' })).toHaveAttribute(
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
  expect(await screen.findByRole('link', { name: 'P-18 브라우저' })).toBeVisible()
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
    expect(await screen.findByText('제안을 불러오는 중')).toBeVisible()
    await act(() => {
      filtered.release()
      return filtered.pending
    })
    await waitFor(() => expect(requests).toEqual(['tool', '전체', 'tool', '전체']))
    expect(screen.getByText('제안을 불러오는 중')).toBeVisible()
    await act(() => {
      unfiltered.release()
      return unfiltered.pending
    })
    expect(await screen.findByRole('heading', noMatches)).toBeVisible()
    expect(requests).toEqual(['tool', '전체', 'tool', '전체'])

    reactivate()
    expect(await screen.findByRole('link', { name: 'P-18 브라우저' })).toBeVisible()
    expect(requests).toEqual(['tool', '전체', 'tool', '전체', 'tool'])
  } finally {
    filtered.release()
    unfiltered.release()
  }
})

test('필터 없는 조회에 실패하면 오류를 표시하고 그 조회만 다시 시도한다', async () => {
  const requests: string[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), ({ request }) => {
      const entity = new URL(request.url).searchParams.get('entity')
      requests.push(entity ?? '전체')
      if (!entity && requests.length === 2)
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json<ProposalList>({ items: entity ? [] : [proposal] })
    }),
  )
  const input = await showList('/proposals?entity=tc')
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(requests).toEqual(['tc', '전체'])
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('heading', { name: '조건에 맞는 제안이 없습니다' })).toBeVisible()
  expect(requests).toEqual(['tc', '전체', '전체'])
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
    await chooseOption(input, '대상', 'Tool')
    await screen.findByRole('link', { name: 'P-18 브라우저' })
    await act(async () => {
      unfiltered.release()
      await responded.pending
    })
    expect(screen.getByRole('link', { name: 'P-18 브라우저' })).toBeVisible()
    expect(screen.queryByText('제안을 불러오는 중')).not.toBeInTheDocument()
    expect(requests).toEqual(['tc', '전체', 'tool'])
  } finally {
    unfiltered.release()
  }
})

test('탭과 필터를 바꾸면 선택한 조건으로 목록을 다시 읽는다', async () => {
  const requests: Record<string, string>[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/proposals`), ({ request }) => {
      const search = Object.fromEntries(new URL(request.url).searchParams)
      requests.push(search)
      return HttpResponse.json({ items: search.tab === 'pending' ? [proposal] : [] })
    }),
  )
  const input = await showList(`/proposals?targetId=${applied.id}`)
  expect(await screen.findByRole('link', { name: 'P-18 브라우저' })).toBeVisible()
  expect(requests).toEqual([{ tab: 'pending', targetId: applied.id }])
  await input.click(screen.getByRole('button', { name: '결정 완료' }))
  expect(await screen.findByText('결정된 제안이 없습니다.')).toBeVisible()
  expect(screen.getByRole('button', { name: '결정 완료' })).toHaveAttribute('aria-pressed', 'true')
  await chooseOption(input, '대상', 'Tool')
  await chooseOption(input, '제출 주체', '작성 Agent')
  expect(await screen.findByText('결정된 제안이 없습니다.')).toBeVisible()
  expect(requests).toContainEqual({
    tab: 'decided',
    targetId: applied.id,
    entity: 'tool',
    submitterKind: 'author_agent',
  })
  await input.click(screen.getByRole('button', { name: '대상 필터 지우기' }))
  expect(await screen.findByText('결정된 제안이 없습니다.')).toBeVisible()
  expect(requests).toContainEqual({ tab: 'decided', entity: 'tool', submitterKind: 'author_agent' })
  await input.click(screen.getByRole('button', { name: '대기' }))
  expect(await screen.findByRole('link', { name: 'P-18 브라우저' })).toBeVisible()
  expect(requests.at(-1)).toEqual({ tab: 'pending', entity: 'tool', submitterKind: 'author_agent' })
})

test('같은 승인 요청을 다시 보내면 멱등 키를 재사용한다', async () => {
  const keys: (string | null)[] = []
  const result: DecisionResult = {
    proposalId,
    state: 'approved',
    decidedBy: user.id,
    decidedAt: '2026-12-18T00:00:00Z',
    rejectionReason: null,
    applied,
  }
  server.use(
    http.get(endpoint(`/proposals/${proposalId}`), () => HttpResponse.json(proposal)),
    http.post(endpoint(`/proposals/${proposalId}/decision`), async ({ request }) => {
      expect(await request.json()).toEqual({ decision: 'approve' })
      keys.push(request.headers.get('Idempotency-Key'))
      return keys.length === 1
        ? HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
        : HttpResponse.json(result)
    }),
  )
  const { input } = show(`/proposals/${proposalId}`)
  await input.click(await screen.findByRole('button', { name: '승인' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  await input.click(screen.getByRole('button', { name: '승인' }))
  expect(await screen.findByRole('link', { name: '브라우저 · 리비전 3 보기' })).toBeVisible()
  expect(keys[0]).toMatch(/^[0-9a-f-]+$/)
  expect(keys).toEqual([keys[0], keys[0]])
})
