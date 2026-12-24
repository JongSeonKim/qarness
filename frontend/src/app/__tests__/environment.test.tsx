import '@testing-library/jest-dom/vitest'

import { focusManager, onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest'

import type { ContractError, CurrentUser, EnvironmentView, ExecutionView, ProjectView } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { noEnvironment } from '@/test/environment'

const endpoint = (path: string) => `*/api/v1/console${path}`
const user: CurrentUser = {
  id: '2bfb72c0-e61f-434a-b00a-afc512a1c1c9',
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}
const project: ProjectView = { id: '11111111-1111-4111-8111-111111111111', key: 'QA', name: '웹 검사', tcCount: 1 }
const connected: EnvironmentView = {
  ...noEnvironment,
  connection: 'connected',
  deviceId: 'device',
  deviceName: '모의 · dev',
  os: 'macos',
  arch: 'arm64',
  environmentVersion: '0.1.0+mock',
  generation: 2,
  lastSeenAt: '2026-12-24T05:02:31Z',
  isolation: { state: 'ready', reason: null },
  slots: { used: 0, total: 2, byProvider: { codex: null, claude: null }, observedAt: '2026-12-24T05:02:31Z' },
  tcExecution: { state: 'ready', reason: null },
  history: [
    {
      deviceId: 'device',
      generation: 2,
      name: '모의 · dev',
      approvedAt: '2026-12-24T04:00:00Z',
      revokedAt: null,
      stoppedTc: 0,
      stoppedReview: 0,
      canDisconnect: true,
    },
    {
      deviceId: 'old',
      generation: 1,
      name: '이전 노트북',
      approvedAt: '2026-12-20T04:00:00Z',
      revokedAt: '2026-12-24T04:00:00Z',
      stoppedTc: 1,
      stoppedReview: 0,
      canDisconnect: false,
    },
  ],
}

let view = connected
let reads = 0
const server = setupServer(
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/me/daemon'), () => {
    reads += 1
    return HttpResponse.json(view)
  }),
  http.get(endpoint('/projects'), () => HttpResponse.json([project])),
  http.get(endpoint('/projects/:projectId/execution-view'), () =>
    HttpResponse.json<ExecutionView>({ screen: 'S4', rounds: [], canWriteRounds: true }),
  ),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
beforeEach(() => {
  view = connected
  reads = 0
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  onlineManager.setOnline(true)
  focusManager.setFocused(undefined)
  sessionStorage.clear()
  localStorage.clear()
  server.resetHandlers()
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

function show(path: string) {
  const client = new QueryClient()
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { input: userEvent.setup(), router }
}

const chip = (name: string | RegExp) => screen.findByRole('button', { name })
const lost = () => screen.queryByText(/^서버 연결 끊김/)

test('현황과 칩이 한 조회를 함께 쓰고 이전 PC를 따로 보인다', async () => {
  show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
  const main = within(screen.getByRole('main'))
  expect(await main.findByText('실행 가능')).toBeVisible()
  expect(main.getByText('macOS · arm64')).toBeVisible()
  expect(within(main.getByRole('table', { name: '이전 기기' })).getByText('이전 노트북')).toBeVisible()
  expect(main.queryByRole('button', { name: '연결 해제' })).not.toBeInTheDocument()
  // StrictMode의 재장착까지 더해도 화면마다 따로 읽지 않는다.
  expect(reads).toBeLessThanOrEqual(2)
})

test('15초마다, 그리고 화면으로 돌아오면 다시 읽어 바뀐 상태를 보인다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()

  view = { ...connected, connection: 'offline', slots: null }
  await act(() => vi.advanceTimersByTimeAsync(15_000))
  expect(await chip(/^실행 환경 · 오프라인 · \d\d:\d\d$/)).toBeVisible()

  view = connected
  act(() => focusManager.setFocused(false))
  act(() => focusManager.setFocused(true))
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
})

test('서버에 닿지 않으면 띠와 슬롯 미확인을 보이고 다시 시도로 복구한다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const { input } = show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
  expect(lost()).not.toBeInTheDocument()

  // 중계기가 계약의 오류 코드 없이 답한 경우다.
  server.use(http.get(endpoint('/me/daemon'), () => new HttpResponse('Bad Gateway', { status: 502 })))
  await act(() => vi.advanceTimersByTimeAsync(15_000))
  expect(await screen.findByText(/^서버 연결 끊김/)).toHaveTextContent(/서버 연결 끊김 · \d\d:\d\d 기준/)
  expect(await chip('실행 환경 · 슬롯 미확인')).toBeVisible()
  const main = within(screen.getByRole('main'))
  expect(main.getByText('서버 연결이 복구되면 새 실행 여부를 확인할 수 있습니다.')).toBeVisible()
  expect(main.queryByRole('alert')).not.toBeInTheDocument()

  server.resetHandlers()
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(lost()).not.toBeInTheDocument())
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
})

test('서버에 닿지 않는 동안 화면으로 돌아와도 보던 화면과 띠를 둔다', async () => {
  show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()

  let sessionReads = 0
  server.use(
    http.get(endpoint('/me'), () => {
      sessionReads += 1
      return HttpResponse.error()
    }),
    http.get(endpoint('/me/daemon'), () => HttpResponse.error()),
  )
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })

  expect(await screen.findByText(/^서버 연결 끊김/)).toBeVisible()
  await waitFor(() => expect(sessionReads).toBeGreaterThan(0))
  expect(screen.getByRole('heading', { name: '실행 환경' })).toBeVisible()
  expect(screen.queryByRole('heading', { name: '서버 상태를 확인할 수 없습니다' })).not.toBeInTheDocument()
})

test('첫 조회부터 닿지 않으면 다시 읽는 동안에도 띠와 오류를 유지한다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  let release = () => undefined as void
  server.use(http.get(endpoint('/me/daemon'), () => HttpResponse.error()))
  show('/environment')
  expect(await screen.findByText('서버 연결 끊김')).toBeVisible()

  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  server.use(
    http.get(endpoint('/me/daemon'), async () => {
      await held
      return HttpResponse.json(connected)
    }),
  )
  await act(() => vi.advanceTimersByTimeAsync(15_000))
  expect(screen.getByText('서버 연결 끊김')).toBeVisible()
  expect(screen.getByRole('alert')).toHaveTextContent('실행 환경 화면을 불러오지 못했습니다.')
  expect(screen.queryByText('실행 환경을 확인하는 중')).not.toBeInTheDocument()
  act(() => release())
  await waitFor(() => expect(lost()).not.toBeInTheDocument())
})

test.each([
  ['서버가 상태를 알 수 없다고 답하면', 'UNAVAILABLE', 503, '서버 상태를 확인할 수 없습니다'],
  ['읽기가 거절되면', 'FORBIDDEN', 403, '접근 권한이 없습니다.'],
])('%s 끊김으로 보지 않고 앞서 읽은 상태를 숨긴다', async (_, code, status, message) => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()

  server.use(
    http.get(endpoint('/me/daemon'), () =>
      HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status }),
    ),
  )
  await act(() => vi.advanceTimersByTimeAsync(15_000))
  expect(await screen.findByText(message)).toBeVisible()
  expect(await chip('실행 환경 · 확인할 수 없음')).toBeVisible()
  expect(screen.queryByText('모의 · dev')).not.toBeInTheDocument()
  expect(lost()).not.toBeInTheDocument()
})

test('브라우저가 오프라인이면 띠를 보이고 다시 온라인이 되어 읽으면 내린다', async () => {
  show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
  act(() => onlineManager.setOnline(false))
  expect(await screen.findByText(/^서버 연결 끊김/)).toBeVisible()
  act(() => onlineManager.setOnline(true))
  await waitFor(() => expect(lost()).not.toBeInTheDocument())
})

test('칩을 펼치면 PC 이름과 준비 상태를 보이고 실행 환경 화면을 연다', async () => {
  const { input, router } = show('/')
  await input.click(await chip('실행 환경 · 슬롯 0/2'))
  const popover = within(await screen.findByRole('dialog', { name: '실행 환경' }))
  expect(popover.getByText('모의 · dev')).toBeVisible()
  expect(popover.getByText('마지막 확인')).toBeVisible()
  await input.click(popover.getByRole('link', { name: '실행 환경 열기' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/environment'))
})

test('연결한 PC가 없으면 칩이 곧바로 실행 환경 화면을 연다', async () => {
  view = noEnvironment
  const { input, router } = show('/')
  await input.click(await screen.findByRole('link', { name: '실행 환경 · 연결 안 됨' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/environment'))
})

test('설정을 마치면 오프라인이어도 첫 회차를 열고, 서버가 끊긴 동안에는 막는다', async () => {
  view = { ...connected, connection: 'offline', setupCompletedAt: '2026-12-24T04:00:00Z' }
  show('/')
  const create = await screen.findByRole('link', { name: '새 회차' })
  expect(create).toHaveAttribute('href', '/rounds/new?project=QA')

  act(() => onlineManager.setOnline(false))
  const blocked = await screen.findByRole('button', { name: '새 회차' })
  expect(blocked).toBeDisabled()
  expect(blocked).toHaveAccessibleDescription(/^서버 연결 끊김/)
})

test('끝난 실행 환경 줄은 TC가 없어도 막지 않고, 끝나지 않은 첫 회차만 막는다', async () => {
  view = { ...connected, setupCompletedAt: '2026-12-24T04:00:00Z' }
  server.use(http.get(endpoint('/projects'), () => HttpResponse.json([{ ...project, tcCount: 0 }])))
  show('/')

  const open = await screen.findByRole('link', { name: '실행 환경 열기' })
  expect(open).toHaveAttribute('href', '/environment')
  expect(screen.getByRole('button', { name: '새 회차' })).toBeDisabled()
})

test('만든 회차가 있으면 첫 회차 줄을 완료로 표시한다', async () => {
  view = { ...connected, setupCompletedAt: '2026-12-24T04:00:00Z' }
  server.use(
    http.get(endpoint('/projects/:projectId/execution-view'), () =>
      HttpResponse.json({ screen: 'S4', canWriteRounds: true, rounds: [{ roundId: 'round' }] }),
    ),
  )
  show('/')
  await screen.findByRole('link', { name: '새 회차' })
  expect(screen.getAllByRole('img', { name: '완료' })).toHaveLength(4)
})

test.each(['work_dir_unavailable', 'ledger_unavailable', 'process_control_unavailable', 'undetermined'] as const)(
  '점검 사유 %s의 링크는 해당 도움말 항목을 연다',
  async (reason) => {
    const { helpHtml } = await import('@/test/help-html')
    server.use(http.get('*/settings/help', () => HttpResponse.html(helpHtml)))
    view = {
      ...connected,
      isolation: { state: 'not_ready', reason },
      tcExecution: { state: 'blocked', reason: 'isolation_not_ready' },
    }
    const { input, router } = show('/environment')
    await input.click(await screen.findByRole('link', { name: /^(해결|점검) 방법$/ }))
    await waitFor(() => expect(router.state.location.hash).toBe(`isolation-${reason}`))
    expect(await screen.findByRole('heading', { level: 3 })).toHaveFocus()
  },
)

test.each(['offline', 'unconfirmed', 'review-held', 'tc-unknown', 'isolation-unknown'])(
  '도움말 %s 항목이 열린다',
  async (anchor) => {
    const { helpHtml } = await import('@/test/help-html')
    server.use(http.get('*/settings/help', () => HttpResponse.html(helpHtml)))
    show(`/settings/help#${anchor}`)
    await screen.findByRole('navigation', { name: '사이드바' })
    await waitFor(() => expect(screen.getByRole('heading', { level: 3 })).toHaveFocus())
  },
)
