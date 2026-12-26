import { cleanup, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse, type RequestHandler } from 'msw'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { resetTabUserPage } from '@/api/accounts'
import type { ExecutionView } from '@/api/schema.gen'
import { caseRunHandlers } from '@/test/case-runs'
import {
  caseDetailResponse,
  caseEditor,
  endpoint,
  item,
  project,
  toolDetailResponse,
  toolEditor,
  user,
} from '@/test/catalog-page'
import { refusal } from '@/test/contract-error'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { streamPosition } from '@/test/event-source'
import { inboxHandler } from '@/test/inbox'
import { renderRoute } from '@/test/render-route'
import { runRound } from '@/test/runs'

const roundName = '주문 처리 QA'
const round = runRound({ name: roundName })
const server = setupServer(
  environmentHandler,
  workloadHandler,
  inboxHandler,
  ...caseRunHandlers,
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/projects'), () => HttpResponse.json([project])),
  http.get(endpoint('/projects/:projectId/test-cases'), () => HttpResponse.json([item])),
  http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),
  http.get(endpoint('/projects/:projectId/tools'), () => HttpResponse.json([])),
  http.get(endpoint('/projects/:projectId/proposals'), () => HttpResponse.json({ items: [] })),
  http.get(endpoint('/projects/:projectId/execution-view'), () =>
    HttpResponse.json<ExecutionView>({ ...streamPosition, screen: 'S6', canWriteRounds: true, rounds: [round] }),
  ),
  caseDetailResponse(),
  toolDetailResponse(),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  resetTabUserPage()
  server.resetHandlers()
})
afterAll(() => {
  server.close()
  vi.unstubAllGlobals()
})

const routes: { path: string; title: string; handler?: RequestHandler }[] = [
  { path: '/tcs', title: 'TC 목록' },
  { path: `/tcs/${item.id}`, title: item.name },
  { path: caseEditor.path, title: caseEditor.heading },
  { path: '/tools', title: 'Tool 목록' },
  { path: toolEditor.path, title: toolEditor.heading },
  { path: `/rounds/${round.roundNo}`, title: roundName },
  { path: '/daemon/connect', title: 'PC 연결' },
  { path: '/없는-주소', title: '페이지를 찾을 수 없습니다' },
  {
    path: `/tcs/${item.id}`,
    title: 'TC를 찾을 수 없습니다',
    handler: http.get(endpoint(caseEditor.detailPath), () => refusal('NOT_FOUND', 404)),
  },
  {
    path: '/login',
    title: '로그인',
    handler: http.get(endpoint('/me'), () => refusal('SESSION_EXPIRED', 401)),
  },
  {
    path: '/',
    title: '암호 변경',
    handler: http.get(endpoint('/me'), () => refusal('PASSWORD_CHANGE_REQUIRED', 403)),
  },
  {
    path: '/',
    title: '서버 상태를 확인할 수 없습니다',
    handler: http.get(endpoint('/me'), () => refusal('FORBIDDEN', 403)),
  },
]

test.each(routes)('$path 화면의 제목을 탭에 표시한다 · $title', async ({ path, title, handler }) => {
  sessionStorage.setItem('qarness-web:tab-user', user.id)
  if (handler) server.use(handler)
  renderRoute(path)
  await screen.findByRole('heading', { name: title })
  await waitFor(() => expect(document.title).toBe(`${title} | qarness`))
})
