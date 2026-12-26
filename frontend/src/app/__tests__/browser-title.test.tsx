import { act, cleanup, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse, type RequestHandler } from 'msw'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import { resetTabUserPage } from '@/api/accounts'
import { catalogDetailQuery } from '@/api/catalog'
import type { ExecutionView } from '@/api/schema.gen'
import { caseRunHandlers } from '@/test/case-runs'
import {
  caseDetailResponse,
  caseEditor,
  endpoint,
  item,
  project,
  tool,
  toolDetailOutput,
  toolDetailResponse,
  toolEditor,
  user,
} from '@/test/catalog-page'
import { refusal } from '@/test/contract-error'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { streamPosition } from '@/test/event-source'
import { helpHtml } from '@/test/help-html'
import { holdRequest } from '@/test/hold-response'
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
  toolDetailResponse({ ...toolDetailOutput, key: toolDetailOutput.name }),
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

const casePath = `/tcs/${item.id}`
const toolPath = `/tools/${tool.id}`
const projectFailure = '요청을 완료하지 못했습니다. 다시 시도하세요.'
const emptyProjects = '참여한 프로젝트가 없습니다. 관리자에게 프로젝트 접근 권한을 요청하세요.'
const projectStates = [
  {
    paths: [casePath, caseEditor.path, toolPath, toolEditor.path],
    message: projectFailure,
    respond: () => new HttpResponse(null, { status: 500 }),
  },
  { paths: [casePath], message: projectFailure, respond: () => HttpResponse.error() },
  { paths: [casePath], message: '이 화면에 접근할 권한이 없습니다.', respond: () => refusal('FORBIDDEN', 403) },
  { paths: [casePath, toolPath, toolEditor.path], message: emptyProjects, respond: () => HttpResponse.json([]) },
]
const routes: { path: string; title: string; message?: string; tabTitle?: string; handlers?: RequestHandler[] }[] = [
  { path: '/tcs', title: 'TC 목록' },
  { path: casePath, title: item.name, tabTitle: `${item.key} ${item.name}` },
  { path: caseEditor.path, title: caseEditor.heading },
  { path: '/tools', title: 'Tool 목록' },
  { path: toolEditor.path, title: toolEditor.heading },
  { path: `/rounds/${round.roundNo}`, title: roundName },
  { path: '/daemon/connect', title: 'PC 연결' },
  { path: '/없는-주소', title: '페이지를 찾을 수 없습니다' },
  {
    path: casePath,
    title: 'TC를 찾을 수 없습니다',
    handlers: [http.get(endpoint(caseEditor.detailPath), () => refusal('NOT_FOUND', 404))],
  },
  {
    path: '/login',
    title: '로그인',
    handlers: [http.get(endpoint('/me'), () => refusal('SESSION_EXPIRED', 401))],
  },
  {
    path: '/',
    title: '암호 변경',
    handlers: [http.get(endpoint('/me'), () => refusal('PASSWORD_CHANGE_REQUIRED', 403))],
  },
  {
    path: '/',
    title: '서버 상태를 확인할 수 없습니다',
    handlers: [http.get(endpoint('/me'), () => refusal('FORBIDDEN', 403))],
  },
  { path: '/admin/system', title: '시스템 정보를 볼 권한이 없습니다.', message: '시스템 정보를 볼 권한이 없습니다.' },
  ...projectStates.flatMap(({ paths, message, respond }) =>
    paths.map((path) => ({
      path,
      title: message,
      message,
      handlers: [http.get(endpoint('/projects'), respond)],
    })),
  ),
  {
    path: casePath,
    title: '프로젝트가 아직 없습니다.',
    message: '프로젝트가 아직 없습니다.',
    handlers: [
      http.get(endpoint('/me'), () => HttpResponse.json({ ...user, isAdmin: true, role: 'admin' })),
      http.get(endpoint('/projects'), () => HttpResponse.json([])),
    ],
  },
  {
    path: '/tcs',
    title: 'TC 목록',
    message: projectFailure,
    handlers: [http.get(endpoint('/projects'), () => new HttpResponse(null, { status: 500 }))],
  },
]

test.each(routes)(
  '$path 화면의 제목을 탭에 표시한다 · $title',
  async ({ path, title, tabTitle, message, handlers }) => {
    sessionStorage.setItem('qarness-web:tab-user', user.id)
    if (handlers) server.use(...handlers)
    renderRoute(path)
    if (message) await screen.findByText(message)
    if (message !== title) await screen.findByRole('heading', { name: title })
    await waitFor(() => expect(document.title).toBe(`${tabTitle ?? title} | qarness`))
  },
)

test('세션을 확인하는 동안에만 확인 중 제목을 쓰고 도움말을 불러올 때는 qarness를 표시한다', async () => {
  sessionStorage.setItem('qarness-web:tab-user', user.id)
  const session = holdRequest()
  const help = holdRequest()
  server.use(
    http.get(endpoint('/me'), async () => {
      await session.waitForRelease()
      return HttpResponse.json(user)
    }),
    http.get('*/settings/help', async () => {
      await help.waitForRelease()
      return HttpResponse.html(helpHtml)
    }),
  )
  const { router } = renderRoute('/tcs')
  try {
    await screen.findByText('세션 확인 중')
    expect(document.title).toBe('세션 확인 중 | qarness')
    session.release()
    await screen.findByRole('heading', { name: 'TC 목록' })
    expect(document.title).toBe('TC 목록 | qarness')
    await act(() => router.navigate({ to: '/settings/help' }))
    await help.started
    expect(document.title).toBe('qarness')
    help.release()
    await screen.findByRole('heading', { name: '도움말' })
    expect(document.title).toBe('도움말 | qarness')
  } finally {
    session.release()
    help.release()
  }
})

test('Tool 이름이 바뀌면 새 이름을 탭에 한 번만 표시한다', async () => {
  sessionStorage.setItem('qarness-web:tab-user', user.id)
  const { client } = renderRoute(toolPath)
  const heading = await screen.findByRole('heading', { name: tool.name, level: 1 })
  expect(document.title).toBe(`${tool.name} | qarness`)
  const name = '브라우저 검사'
  server.use(toolDetailResponse({ ...toolDetailOutput, key: name, name }))
  await act(() =>
    client.refetchQueries({ queryKey: catalogDetailQuery(user.id, project.id, 'tool', tool.id).queryKey }),
  )
  await waitFor(() => expect(document.title).toBe(`${name} | qarness`))
  expect(screen.getByRole('heading', { name, level: 1 })).toBe(heading)
})
