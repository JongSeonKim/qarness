import '@testing-library/jest-dom/vitest'

import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type { DecisionResult, Proposal, UserAccess } from '@/api/schema.gen'
import { caseRunHandlers } from '@/test/case-runs'
import {
  caseDetailResponse,
  caseEditor,
  caseOutput,
  endpoint,
  project,
  toolDetailOutput,
  toolDetailResponse,
  toolEditor,
  user,
} from '@/test/catalog-page'
import { environmentHandler, noEnvironment, workloadHandler } from '@/test/environment'
import { returnToTab, streams } from '@/test/event-source'
import { holdRequest } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'
import { renderRoute } from '@/test/render-route'

const admin = { ...user, role: 'admin', isAdmin: true, allProjectsAccess: true } as const
const member: UserAccess = {
  id: 'ed2dedf8-825e-494c-a377-dbd662dd3738',
  email: 'tester@example.org',
  role: 'user',
  projectIds: [],
}
const proposal: Proposal = {
  proposalId: 'c4d650f6-4438-47c0-be1b-1b3a5ca4137e',
  proposalKey: 'P-18',
  projectId: project.id,
  submitterKind: 'author_agent',
  originRoundId: null,
  entity: 'tool',
  operation: 'create',
  targetId: null,
  targetKey: null,
  baseRevision: null,
  name: toolDetailOutput.name,
  reason: '화면을 확인합니다.',
  submittedAt: '2026-12-16T00:00:00Z',
  state: 'pending',
  canDecide: true,
  base: null,
  current: null,
  replacement: toolDetailOutput,
}
const proposalPath = '/proposals/' + proposal.proposalId
const server = setupServer(
  inboxHandler,
  workloadHandler,
  environmentHandler,
  ...caseRunHandlers,
  caseDetailResponse(),
  toolDetailResponse(),
  http.get(endpoint('/me'), () => HttpResponse.json(admin)),
  http.get(endpoint('/projects'), () => HttpResponse.json([project])),
  http.get(endpoint(caseEditor.listPath), () => HttpResponse.json([])),
  http.get(endpoint(toolEditor.listPath), () => HttpResponse.json([])),
  http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),
  http.get(endpoint('/permissions'), () => HttpResponse.json([member])),
  http.get(endpoint(proposalPath), () => HttpResponse.json(proposal)),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  server.resetHandlers()
  sessionStorage.clear()
  localStorage.clear()
})
afterAll(() => {
  server.close()
  vi.unstubAllGlobals()
})

const draft = '연결이 끊겼을 때 쓴 내용'
type Input = ReturnType<typeof renderRoute>['input']

const actions = [
  {
    name: 'TC 편집',
    path: caseEditor.path,
    method: http.put,
    endpoint: caseEditor.detailPath,
    prepare: async () => ({ area: screen, field: await screen.findByRole('textbox', { name: '이름' }) }),
    button: '저장',
    shortcut: true,
    body: { name: draft },
    response: () => HttpResponse.json({ ...caseOutput, name: draft, revision: 2 }),
  },
  {
    name: 'Tool 편집',
    path: toolEditor.path,
    method: http.put,
    endpoint: toolEditor.detailPath,
    prepare: async () => ({ area: screen, field: await screen.findByRole('textbox', { name: '이름' }) }),
    button: '저장',
    shortcut: true,
    body: { name: draft },
    response: () => HttpResponse.json({ ...toolDetailOutput, name: draft, revision: 2 }),
  },
  {
    name: '권한 설정',
    path: '/admin/permissions',
    method: http.put,
    endpoint: '/users/' + member.id + '/projects',
    prepare: async (input: Input) => {
      await input.click(await screen.findByRole('button', { name: member.email + ' 권한 설정' }))
      const area = within(await screen.findByRole('dialog', { name: '권한 설정' }))
      return { area, field: area.getByRole('checkbox', { name: project.name }) }
    },
    button: '접근 범위 저장',
    body: { projectIds: [project.id], expectedProjectIds: [] },
    response: () => new HttpResponse(null, { status: 204 }),
  },
  {
    name: '제안 거절',
    path: proposalPath,
    method: http.post,
    endpoint: proposalPath + '/decision',
    prepare: async (input: Input) => {
      await input.click(await screen.findByRole('button', { name: '거절' }))
      const area = within(await screen.findByRole('dialog'))
      return { area, field: area.getByRole('textbox', { name: '거절 사유' }) }
    },
    button: '거절',
    body: { decision: 'reject', reason: draft },
    response: () =>
      HttpResponse.json<DecisionResult>({
        proposalId: proposal.proposalId,
        state: 'rejected',
        decidedBy: user.id,
        decidedAt: '2026-12-16T01:00:00Z',
        rejectionReason: draft,
        applied: null,
      }),
  },
]

test.each(actions)('$name 쓰기는 재동기화가 끝나야 입력한 값으로 보낸다', async (action) => {
  sessionStorage.setItem('qarness-web:tab-user', user.id)
  const writes: unknown[] = []
  server.use(
    action.method(endpoint(action.endpoint), async ({ request }) => {
      writes.push(await request.json())
      return action.response()
    }),
  )
  const { input } = renderRoute(action.path)
  const { area, field } = await action.prepare(input)
  const button = area.getByRole('button', { name: action.button })
  await waitFor(() => expect(streams.current()?.opened).toBe(true))
  streams.autoOpen = false
  const returningToTab = action.path === caseEditor.path
  if (returningToTab) {
    await input.clear(field)
    await input.type(field, draft)
    vi.useFakeTimers()
    returnToTab()
    await act(() => vi.advanceTimersByTimeAsync(100))
    expect(area.queryByText(/^서버 연결 끊김/)).not.toBeInTheDocument()
    expect(button).not.toHaveAttribute('aria-disabled', 'true')
    fireEvent.keyDown(field, { key: 'Enter', ctrlKey: true })
    expect(area.getByText(/^서버 연결 끊김/)).toHaveFocus()
    expect(writes).toEqual([])
    vi.useRealTimers()
  } else act(() => streams.current()?.fail())

  const notice = await area.findByText(/^서버 연결 끊김/)
  const checkbox = field.getAttribute('role') === 'checkbox'
  if (checkbox) await input.click(field)
  expect(button).toHaveAttribute('aria-disabled', 'true')
  expect(button).toHaveAttribute('aria-describedby', notice.id)
  await input.click(button)
  expect(notice).toHaveFocus()

  if (!checkbox && !returningToTab) {
    await input.clear(field)
    await input.type(field, draft)
  }
  if (action.shortcut) {
    await input.keyboard('{Control>}{Enter}{/Control}')
    expect(notice).toHaveFocus()
    await input.click(field)
    await input.keyboard('{Enter}')
    expect(notice).toHaveFocus()
  }
  expect(writes).toEqual([])

  const reread = holdRequest()
  const fieldFocus = action.path === toolEditor.path ? vi.spyOn(field, 'focus') : undefined
  server.use(
    http.get(endpoint('/me/daemon'), async () => {
      await reread.waitForRelease()
      return HttpResponse.json(noEnvironment)
    }),
  )
  try {
    if (!returningToTab) await input.click(area.getByRole('button', { name: '다시 시도' }))
    await waitFor(() => expect(streams.current()).toBeDefined())
    act(() => streams.current()?.open())
    const reconnecting = await area.findByText('서버에 다시 연결 중')
    await reread.started
    if (action.shortcut) {
      await input.click(field)
      await input.keyboard('{Control>}{Enter}{/Control}')
    } else {
      await input.click(button)
    }
    expect(reconnecting).toHaveFocus()
    if (returningToTab) {
      // 다른 탭에 갔다 돌아오면 앞서 초점을 받은 요소 없이 안내가 다시 초점을 받는다.
      act(() => {
        reconnecting.blur()
        reconnecting.focus()
      })
    }
    if (action.path === proposalPath) await input.click(field)
    expect(writes).toEqual([])
    fieldFocus?.mockClear()
  } finally {
    reread.release()
  }
  await waitFor(() => expect(area.queryByText('서버에 다시 연결 중')).not.toBeInTheDocument())
  expect(action.shortcut || action.path === proposalPath ? field : button).toHaveFocus()
  if (fieldFocus) {
    expect(fieldFocus).toHaveBeenCalledWith({ preventScroll: true })
    fieldFocus.mockRestore()
  }
  await input.click(button)
  await waitFor(() => expect(writes).toEqual([expect.objectContaining(action.body)]))
})

test.each(['거절에 초점이 있을 때', '거절 창에서 Esc를 눌렀을 때'])(
  '제안을 다시 읽는 동안 %s 거절에 초점을 유지하고 결정 요청은 보내지 않는다',
  async (scenario) => {
    sessionStorage.setItem('qarness-web:tab-user', user.id)
    const { input } = renderRoute(proposalPath)
    const reject = await screen.findByRole('button', { name: '거절' })
    const approve = screen.getByRole('button', { name: '승인' })
    if (scenario === '거절 창에서 Esc를 눌렀을 때') {
      await input.click(reject)
      await screen.findByRole('dialog')
    } else {
      reject.focus()
    }
    await waitFor(() => expect(streams.current()?.opened).toBe(true))

    const reread = holdRequest()
    const decide = vi.fn(() => new HttpResponse(null, { status: 500 }))
    server.use(
      http.get(endpoint(proposalPath), async () => {
        await reread.waitForRelease()
        return HttpResponse.json(proposal)
      }),
      http.post(endpoint(proposalPath + '/decision'), decide),
    )
    try {
      returnToTab()
      await reread.started
      if (scenario === '거절 창에서 Esc를 눌렀을 때') {
        await input.keyboard('{Escape}')
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
      }
      expect(reject).toHaveFocus()
      expect(screen.queryByText('서버에 다시 연결 중')).not.toBeInTheDocument()
      expect(approve).not.toHaveAttribute('aria-disabled', 'true')
      await input.click(approve)
      const notice = await screen.findByText('서버에 다시 연결 중')
      expect(notice).toHaveFocus()
      expect(reject).toHaveAccessibleDescription('서버에 다시 연결 중')
      await input.click(reject)
      expect(notice).toHaveFocus()
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
      expect(decide).not.toHaveBeenCalled()
    } finally {
      reread.release()
    }
  },
)
