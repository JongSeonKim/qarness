import '@testing-library/jest-dom/vitest'

import { focusManager, onlineManager, QueryClient } from '@tanstack/react-query'
import { act, cleanup, screen, waitFor, within } from '@testing-library/react'
import { delay, http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest'

import { projectList } from '@/api/catalog'
import type { EnvironmentView, ExecutionView, ProjectView, Workload } from '@/api/schema.gen'
import { owner as user, signIn } from '@/test/account'
import { caseRunsBody, caseRunsPath } from '@/test/case-runs'
import { refusal } from '@/test/contract-error'
import { connectedEnvironment, noEnvironment, noWorkload } from '@/test/environment'
import { environmentChanged, returnToTab, streamPosition, streams } from '@/test/event-source'
import { holdRequest, holdResponse } from '@/test/hold-response'
import { emptyInbox, inboxHandler } from '@/test/inbox'
import { renderRoute as show } from '@/test/render-route'

const endpoint = (path: string) => `*/api/v1/console${path}`
const project: ProjectView = { id: '11111111-1111-4111-8111-111111111111', key: 'QA', name: '웹 검사', tcCount: 1 }
const connected: EnvironmentView = {
  ...connectedEnvironment,
  slots: { used: 0, total: 2, byProvider: { codex: null, claude: null }, observedAt: '2026-12-24T05:02:31Z' },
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
  inboxHandler,
  // 슬롯과 연결은 같은 PC의 값이다.
  http.get(endpoint('/me/workload'), () =>
    HttpResponse.json<Workload>({ ...noWorkload, connection: view.connection, slots: view.slots }),
  ),
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/me/daemon'), () => {
    reads += 1
    return HttpResponse.json(view)
  }),
  http.get(endpoint('/projects'), () => HttpResponse.json([project])),
  http.get(endpoint('/projects/:projectId/execution-view'), () =>
    HttpResponse.json<ExecutionView>({
      ...streamPosition,
      screen: 'S4',
      rounds: [],
      canWriteRounds: true,
    }),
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

const chip = (name: string | RegExp) => screen.findByRole('button', { name })
const lost = () => screen.queryByText(/^서버 연결 끊김/)
/** PC 상태가 바뀌었다는 신호다. */
const changed = () => environmentChanged(user.id)

test('TC 목록을 처음 열 때 프로젝트 범위로 한 번 연결하고 개인 상태를 한 번 읽는다', async () => {
  let workloadReads = 0
  let inboxReads = 0
  let caseRunsAfterOpen = false
  server.use(
    http.get(endpoint('/projects'), async () => {
      await delay(100)
      return HttpResponse.json([project])
    }),
    http.get(endpoint('/projects/:projectId/test-cases'), () => HttpResponse.json([])),
    http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),
    http.get(caseRunsPath, async () => {
      caseRunsAfterOpen ||= streams.current()?.opened === true
      await delay(100)
      return HttpResponse.json(caseRunsBody())
    }),
    http.get(endpoint('/me/workload'), () => {
      workloadReads += 1
      return HttpResponse.json(noWorkload)
    }),
    http.get(endpoint('/projects/:projectId/inbox'), () => {
      inboxReads += 1
      return HttpResponse.json(emptyInbox)
    }),
  )

  const { client } = show('/tcs')
  await waitFor(() => {
    const stream = streams.current()
    expect(stream?.opened).toBe(true)
    expect(stream?.url.searchParams.get('projectId')).toBe(project.id)
    expect(reads).toBeGreaterThan(0)
    expect(workloadReads).toBeGreaterThan(0)
    expect(inboxReads).toBeGreaterThan(0)
    expect(client.isFetching()).toBe(0)
  })
  expect({ connections: streams.all.length, daemon: reads, workload: workloadReads, inbox: inboxReads }).toEqual({
    connections: 1,
    daemon: 1,
    workload: 1,
    inbox: 1,
  })
  expect(caseRunsAfterOpen).toBe(true)
  expect(lost()).not.toBeInTheDocument()
})

test('프로젝트 목록이 2초 늦으면 개인 신호를 먼저 받고 목록이 오면 프로젝트 신호를 받는다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const projects = holdRequest()
  server.use(
    http.get(endpoint('/projects'), async () => {
      await projects.waitForRelease()
      return HttpResponse.json([project])
    }),
    http.get(endpoint('/projects/:projectId/test-cases'), () => HttpResponse.json([])),
    http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),
    http.get(caseRunsPath, () => HttpResponse.json(caseRunsBody())),
  )

  show('/tcs')
  await projects.started
  await act(() => vi.advanceTimersByTimeAsync(1_900))
  expect(streams.all).toHaveLength(0)
  expect(reads).toBe(0)
  expect(lost()).not.toBeInTheDocument()
  await act(() => vi.advanceTimersByTimeAsync(150))
  expect(streams.all.map(({ url }) => url.searchParams.get('projectId'))).toEqual([null])
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
  expect(lost()).not.toBeInTheDocument()

  act(() => projects.release())
  await waitFor(() => expect(streams.current()?.url.searchParams.get('projectId')).toBe(project.id))
  expect(streams.all.map(({ url }) => url.searchParams.get('projectId'))).toEqual([null, project.id])
})

test.each([
  ['프로젝트가 없으면', () => HttpResponse.json([])],
  ['프로젝트 조회가 실패하면', () => new HttpResponse(null, { status: 500 })],
])('%s 바로 개인 신호를 받는다', async (_label, response) => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  server.use(http.get(endpoint('/projects'), response))
  show('/tcs')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
  expect(streams.all.map(({ url }) => url.searchParams.get('projectId'))).toEqual([null])
  expect(lost()).not.toBeInTheDocument()
})

test('캐시에 프로젝트가 있으면 목록을 다시 읽는 동안에도 프로젝트 신호를 받는다', async () => {
  const projects = holdRequest()
  server.use(
    http.get(endpoint('/projects'), async () => {
      await projects.waitForRelease()
      return HttpResponse.json([project])
    }),
    http.get(endpoint('/projects/:projectId/test-cases'), () => HttpResponse.json([])),
    http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),
    http.get(caseRunsPath, () => HttpResponse.json(caseRunsBody())),
  )
  const client = new QueryClient()
  client.setQueryData(projectList(user.id).queryKey, [project])
  show('/tcs', client)
  try {
    expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
    expect(streams.all.map(({ url }) => url.searchParams.get('projectId'))).toEqual([project.id])
  } finally {
    act(() => projects.release())
  }
})

test('현황과 칩이 한 조회를 함께 쓰고 이전 PC를 따로 보인다', async () => {
  show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
  const main = within(screen.getByRole('main'))
  expect(await main.findByText('실행 가능')).toBeVisible()
  expect(main.getByText('macOS · arm64')).toBeVisible()
  expect(within(main.getByRole('table', { name: '이전 PC' })).getByText('이전 노트북')).toBeVisible()
  // StrictMode의 재장착까지 더해도 화면마다 따로 읽지 않는다.
  expect(reads).toBeLessThanOrEqual(2)
})

test('신호를 받거나 화면으로 돌아오면 다시 읽고, 그 밖에는 시간이 지나도 읽지 않는다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
  const first = reads
  await act(() => vi.advanceTimersByTimeAsync(60_000))
  expect(reads).toBe(first)

  view = { ...connected, connection: 'offline', slots: null }
  changed()
  expect(await chip(/^실행 환경 · 오프라인 · \d\d:\d\d$/)).toBeVisible()

  view = connected
  returnToTab()
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
})

test('서버에 닿지 않으면 띠와 슬롯 미확인을 보이고 다시 시도로 복구한다', async () => {
  const { input } = show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
  expect(lost()).not.toBeInTheDocument()

  // 중계기가 계약의 오류 코드 없이 답한 경우다.
  server.use(http.get(endpoint('/me/daemon'), () => new HttpResponse('Bad Gateway', { status: 502 })))
  changed()
  expect(await screen.findByText(/^서버 연결 끊김/)).toHaveTextContent(/서버 연결 끊김 · \d\d:\d\d 기준/)
  expect(await chip('실행 환경 · 슬롯 미확인 · 남은 작업 0건')).toBeVisible()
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
  returnToTab()

  expect(await screen.findByText(/^서버 연결 끊김/)).toBeVisible()
  await waitFor(() => expect(sessionReads).toBeGreaterThan(0))
  expect(screen.getByRole('heading', { name: '실행 환경' })).toBeVisible()
  expect(screen.queryByRole('heading', { name: '서버 상태를 확인할 수 없습니다' })).not.toBeInTheDocument()
})

test('첫 조회부터 닿지 않으면 다시 열어 읽는 동안에도 띠와 오류를 유지한다', async () => {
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
  await act(() => vi.advanceTimersByTimeAsync(1_000))
  expect(await screen.findByText('서버에 다시 연결 중')).toBeVisible()
  expect(screen.getByRole('alert')).toHaveTextContent('실행 환경 화면을 불러오지 못했습니다.')
  expect(screen.queryByText('실행 환경을 확인하는 중')).not.toBeInTheDocument()
  act(() => release())
  await waitFor(() => expect(screen.queryByText('서버에 다시 연결 중')).not.toBeInTheDocument())
  expect(lost()).not.toBeInTheDocument()
})

test.each([
  ['서버가 상태를 알 수 없다고 답하면', 'UNAVAILABLE', 503, '서버 상태를 확인할 수 없습니다'],
  ['읽기가 거절되면', 'FORBIDDEN', 403, '접근 권한이 없습니다.'],
])('%s 끊김으로 보지 않고 앞서 읽은 상태를 숨긴다', async (_, code, status, message) => {
  show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()

  server.use(http.get(endpoint('/me/daemon'), () => refusal(code, status)))
  changed()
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
  const popover = within(await screen.findByRole('dialog', { name: '내 PC 작업' }))
  expect(popover.getByText('모의 · dev · 연결됨')).toBeVisible()
  expect(popover.getByText(/^마지막 확인 /)).toBeVisible()
  await input.click(popover.getByRole('link', { name: '실행 환경 자세히 보기' }))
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
  server.use(
    http.get(endpoint('/projects/:projectId/execution-view'), () =>
      HttpResponse.json({ screen: 'S4', canWriteRounds: true, rounds: [{ roundId: 'round' }] }),
    ),
  )
  show('/')
  await waitFor(() => expect(screen.getAllByRole('img', { name: '완료' })).toHaveLength(3))
})

test('AI 검토 설명은 눌러서 열고, Esc나 바깥을 눌러 닫으면 초점이 아이콘에 돌아온다', async () => {
  const { input } = show('/environment')
  const icon = await screen.findByRole('button', { name: 'AI 검토 설명' })
  const popover = () => screen.queryByRole('dialog', { name: 'AI 검토 설명' })
  await input.hover(icon)
  expect(popover()).not.toBeInTheDocument()

  icon.focus()
  await input.keyboard('{Enter}')
  expect(popover()).toHaveFocus()
  await input.tab()
  expect(within(popover()!).getByRole('link', { name: '도움말 보기' })).toHaveFocus()
  await input.keyboard('{Escape}')
  await waitFor(() => expect(icon).toHaveFocus())

  await input.click(icon)
  await input.click(screen.getByRole('heading', { name: '연결 상태' }))
  expect(popover()).not.toBeInTheDocument()
  await waitFor(() => expect(icon).toHaveFocus())

  // 다른 조작을 눌러 닫으면 초점을 빼앗지 않는다.
  await input.click(icon)
  await input.click(await chip('실행 환경 · 슬롯 0/2'))
  expect(popover()).not.toBeInTheDocument()
  await new Promise((resolve) => setTimeout(resolve, 0))
  expect(icon).not.toHaveFocus()
})

test('AI 검토를 제공하면 설명 아이콘을 두지 않는다', async () => {
  view = { ...connected, reviewHeld: false }
  show('/environment')
  expect(await screen.findByText('AI 검토 기본 모델')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'AI 검토 설명' })).not.toBeInTheDocument()
})

test.each(['work_dir_unavailable', 'ledger_unavailable', 'process_control_unavailable', 'undetermined'] as const)(
  '실행 환경 상태 사유 %s의 링크는 해당 도움말 항목을 연다',
  async (reason) => {
    const { helpHtml } = await import('@/test/help-html')
    server.use(http.get('*/settings/help', () => HttpResponse.html(helpHtml)))
    view = {
      ...connected,
      isolation: { state: 'not_ready', reason },
      tcExecution: { state: 'blocked', reason: 'isolation_not_ready' },
    }
    const { input, router } = show('/environment')
    await input.click(await screen.findByRole('link', { name: '해결 방법' }))
    await waitFor(() => expect(router.state.location.hash).toBe(`isolation-${reason}`))
    expect(await screen.findByRole('heading', { level: 3 })).toHaveFocus()
  },
)

test.each(['offline', 'unconfirmed', 'review-held', 'tc-unknown', 'isolation-unknown', 'server-offline', 'clock'])(
  '도움말 %s 항목이 열린다',
  async (anchor) => {
    const { helpHtml } = await import('@/test/help-html')
    server.use(http.get('*/settings/help', () => HttpResponse.html(helpHtml)))
    show(`/settings/help#${anchor}`)
    await screen.findByRole('navigation', { name: '사이드바' })
    await waitFor(() => expect(screen.getByRole('heading', { level: 3 })).toHaveFocus())
  },
)

const liveText = () => document.querySelector('[aria-live="polite"]')?.textContent
test('중계기가 코드 없는 503을 주면 보던 화면과 입력을 남긴다', async () => {
  const { input } = show('/account')
  const current = await screen.findByLabelText('현재 암호')
  await input.type(current, 'typed-value')

  let sessionReads = 0
  server.use(
    http.get(endpoint('/me'), () => {
      sessionReads += 1
      return new HttpResponse(null, { status: 503 })
    }),
    http.get(endpoint('/me/daemon'), () => new HttpResponse(null, { status: 503 })),
  )
  returnToTab()

  expect(await screen.findByText(/^서버 연결 끊김/)).toBeVisible()
  await waitFor(() => expect(sessionReads).toBeGreaterThan(0))
  expect(screen.getByLabelText('현재 암호')).toHaveValue('typed-value')
})

test('브라우저가 먼저 돌아오고 서버가 나중에 살아나도 열린 화면을 다시 읽고, 읽는 동안만 다시 연결 중이다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  show('/')
  expect(await screen.findByText('웹 검사', { selector: 'div' })).toBeVisible()

  act(() => onlineManager.setOnline(false))
  streams.autoOpen = false
  const down = () => HttpResponse.error()
  server.use(
    ...['/me', '/me/daemon', '/projects', '/projects/:projectId/execution-view'].map((path) =>
      http.get(endpoint(path), down),
    ),
  )
  act(() => onlineManager.setOnline(true))
  expect(await screen.findByText(/^서버 연결 끊김/)).toBeVisible()

  // 서버가 아직 죽어 있으면 다시 여는 간격이 늘고 띠 문구는 그대로다.
  for (const delay of [1_000, 2_000, 4_000, 8_000, 16_000, 30_000, 30_000]) {
    await act(() => vi.advanceTimersByTimeAsync(10))
    const opened = streams.all.length
    act(() => streams.current()!.fail())
    await act(() => vi.advanceTimersByTimeAsync(delay - 100))
    expect(streams.all).toHaveLength(opened)
    await act(() => vi.advanceTimersByTimeAsync(100))
    expect(streams.all).toHaveLength(opened + 1)
    expect(screen.getByText(/^서버 연결 끊김/)).toBeVisible()
    expect(screen.queryByText('서버에 다시 연결 중')).not.toBeInTheDocument()
  }

  const projects = holdResponse()
  server.resetHandlers()
  server.use(
    http.get(endpoint('/projects'), async () => {
      await projects.pending
      return HttpResponse.json([{ ...project, name: '바뀐 이름' }])
    }),
  )
  act(() => streams.current()!.open())
  expect(await screen.findByText('서버에 다시 연결 중')).toBeVisible()
  projects.release()
  expect(await screen.findByText('바뀐 이름', { selector: 'div' })).toBeVisible()
  await waitFor(() => expect(screen.queryByText('서버에 다시 연결 중')).not.toBeInTheDocument())
  expect(lost()).not.toBeInTheDocument()
})

test('상태 이름이 바뀔 때와 복구될 때만 읽는다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const reread = async () => {
    changed()
    await act(() => vi.advanceTimersByTimeAsync(100))
  }
  show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
  expect(liveText()).toBe('')

  view = { ...connected, slots: { ...connected.slots!, used: 1 } }
  await reread()
  expect(await chip('실행 환경 · 슬롯 1/2')).toBeVisible()
  expect(liveText()).toBe('')

  view = { ...connected, connection: 'unconfirmed', slots: null }
  await reread()
  await waitFor(() => expect(liveText()).toBe('상태 미확인'))

  view = connected
  await reread()
  await waitFor(() => expect(liveText()).toBe('연결됨'))

  server.use(http.get(endpoint('/me/daemon'), () => HttpResponse.error()))
  await reread()
  await waitFor(() => expect(liveText()).toBe(''))
  server.resetHandlers()
  await act(() => vi.advanceTimersByTimeAsync(2_000))
  await waitFor(() => expect(liveText()).toBe('연결됨'))
})

test.each([
  ['버튼에 둔 채', false],
  ['빈 곳을 누른 뒤', true],
])('초점을 「다시 시도」 %s 복구되면 있던 곳에 맞춰 옮긴다', async (_, clickedAway) => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const { input } = show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()
  server.use(http.get(endpoint('/me/daemon'), () => HttpResponse.error()))
  streams.autoOpen = false
  changed()

  const again = await screen.findByRole('button', { name: '다시 시도' })
  await input.click(again)
  await waitFor(() => expect(again).toHaveAttribute('aria-disabled', 'true'))
  await act(() => vi.advanceTimersByTimeAsync(10))
  act(() => streams.current()!.fail())
  await waitFor(() => expect(again).toHaveAttribute('aria-disabled', 'false'))
  if (clickedAway) await input.click(document.body)
  server.resetHandlers()
  streams.autoOpen = true
  await act(() => vi.advanceTimersByTimeAsync(2_000))
  await waitFor(() => expect(lost()).not.toBeInTheDocument())

  const heading = screen.getByRole('heading', { level: 1, name: '실행 환경' })
  if (clickedAway) expect(document.body).toHaveFocus()
  else expect(heading).toHaveFocus()
})

test.each([
  ['서버에 닿지 않으면', () => HttpResponse.error()],
  [
    '서버가 상태를 알 수 없다고 답하면',
    () => HttpResponse.json({ code: 'UNAVAILABLE', reason: 'unavailable', retryable: true }, { status: 503 }),
  ],
])('홈에서 상태를 %s 연결 여부를 단정하지 않는다', async (_, answer) => {
  server.use(http.get(endpoint('/me/daemon'), answer))
  show('/')

  const open = await screen.findByRole('link', { name: '실행 환경 열기' })
  expect(open).toHaveAttribute('href', '/environment')
  expect(open.closest('li')).toHaveTextContent('확인할 수 없음')
  const create = screen.getByRole('button', { name: '새 회차' })
  expect(create).toBeDisabled()
  expect(create).toHaveAccessibleDescription('확인할 수 없음')
  expect(screen.queryByText('PC 연결 필요')).not.toBeInTheDocument()
})

test('설정을 마치기 전에는 실행을 막는 사유를 두 줄에 함께 적는다', async () => {
  view = { ...connected, tcExecution: { state: 'blocked', reason: 'login_required' } }
  show('/')
  const create = await screen.findByRole('button', { name: '새 회차' })
  expect(create).toHaveAccessibleDescription('실행할 수 없습니다. 실행 Agent 로그인 필요')
  expect(screen.getByRole('link', { name: '실행 환경 열기' }).closest('li')).toHaveTextContent(
    '실행할 수 없습니다. 실행 Agent 로그인 필요',
  )
})

test.each([
  [
    { connection: 'unconfirmed', pendingPairing: { kind: 'initial', phase: 'connecting' } },
    '모의 · dev의 연결을 기다리고 있습니다. PC에서 실행 환경을 켜면 자동으로 연결됩니다.',
  ],
  [{ connection: 'update_required' }, '업데이트 필요'],
  [{ connection: 'reconnect_required' }, '사용할 PC에서 다시 로그인하세요.'],
  [{ connection: 'disconnected' }, '사용할 PC에서 새로 연결하세요.'],
  [{ connection: 'offline' }, 'PC 연결 필요'],
  [{ connection: 'unconfirmed' }, 'PC 연결 필요'],
] as const)('첫 회차 줄은 연결 상태 %o에서 이유를 「%s」로 적는다', async (change, reason) => {
  view = { ...connected, ...change, isolation: undefined }
  show('/')
  const create = await screen.findByRole('button', { name: '새 회차' })
  expect(create).toHaveAccessibleDescription(reason)
})

test('회차를 볼 수만 있는 프로젝트에서는 첫 회차를 열지 않는다', async () => {
  view = { ...connected, setupCompletedAt: '2026-12-24T04:00:00Z' }
  server.use(
    http.get(endpoint('/projects/:projectId/execution-view'), () =>
      HttpResponse.json<ExecutionView>({
        ...streamPosition,
        screen: 'S4',
        rounds: [],
        canWriteRounds: false,
      }),
    ),
  )
  show('/')
  const create = await screen.findByRole('button', { name: '새 회차' })
  expect(create).toBeDisabled()
  expect(create).toHaveAccessibleDescription('회차를 만들 권한이 없습니다.')
})

test('상태를 읽다가 세션이 끝난 것을 알면 로그인 화면으로 간다', async () => {
  show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()

  const expired = () => refusal('SESSION_EXPIRED', 401)
  server.use(http.get(endpoint('/me'), expired), http.get(endpoint('/me/daemon'), expired))
  changed()

  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(screen.queryByText('모의 · dev')).not.toBeInTheDocument()
})

test('계정을 바꾸면 앞 계정의 PC를 보이지 않는다', async () => {
  const { input } = show('/environment')
  expect(await chip('실행 환경 · 슬롯 0/2')).toBeVisible()

  const other = { ...user, id: '3c0e9b5a-2f0e-4a53-9a43-5d2f6f7c8a10', email: 'other@example.org' }
  const expired = () => refusal('SESSION_EXPIRED', 401)
  const held = holdResponse()
  server.use(
    http.delete(endpoint('/session'), () => {
      server.use(http.get(endpoint('/me'), expired))
      return new HttpResponse(null, { status: 204 })
    }),
    http.post(endpoint('/login'), () => {
      server.use(
        http.get(endpoint('/me'), () => HttpResponse.json(other)),
        http.get(endpoint('/me/daemon'), async () => {
          await held.pending
          return HttpResponse.json(noEnvironment)
        }),
      )
      return HttpResponse.json({ userId: other.id, mustChangePassword: false })
    }),
  )
  await input.click(screen.getByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '로그아웃' }))
  await signIn(input, other.email, 'Synthetic-Other-1!')

  expect(await screen.findByRole('navigation', { name: '사이드바' })).toBeVisible()
  expect(screen.queryByText('모의 · dev')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /슬롯 0\/2/ })).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByRole('link', { name: '실행 환경 · 연결 안 됨' })).toBeVisible()
  expect(screen.queryByText('모의 · dev')).not.toBeInTheDocument()
})

const waiting: Partial<EnvironmentView> = {
  connection: 'unconfirmed',
  pendingPairing: { kind: 'initial', phase: 'connecting' },
  isolation: undefined,
  tcExecution: { state: 'blocked', reason: 'pairing_pending' },
}

test('첫 신호가 없었던 PC와 자격이 끝난 PC는 실행 환경에서 할 일이 다르고 둘 다 해제할 수 있다', async () => {
  view = {
    ...connected,
    connection: 'reconnect_required',
    reconnectReason: 'no_first_hello',
    lastSeenAt: null,
    isolation: undefined,
    tcExecution: { state: 'blocked', reason: 'reconnect_required' },
  }
  const first = show('/environment')
  expect(await chip('실행 환경 · PC 신호 없음')).toBeVisible()
  expect(
    screen.getByText(
      'PC에서 실행 환경이 켜져 있는지 확인하세요. 켜져 있는데도 연결되지 않으면 PC에서 다시 로그인하세요.',
    ),
  ).toBeVisible()
  expect(screen.getByRole('button', { name: '연결 해제' })).toBeEnabled()
  first.view.unmount()

  view = { ...view, reconnectReason: 'credential_expired' }
  show('/environment')
  expect(await chip('실행 환경 · 다시 로그인 필요')).toBeVisible()
  expect(screen.getByText('사용할 PC에서 다시 로그인하세요.')).toBeVisible()
  expect(screen.getByRole('button', { name: '연결 해제' })).toBeEnabled()
})

const checkPc = 'PC에서 실행 환경이 켜져 있는지 확인하세요.'
const waitingText = '모의 · dev의 연결을 기다리고 있습니다. PC에서 실행 환경을 켜면 자동으로 연결됩니다.'
const noSignal: Partial<EnvironmentView> = {
  connection: 'reconnect_required',
  reconnectReason: 'no_first_hello',
  isolation: undefined,
  tcExecution: { state: 'blocked', reason: 'reconnect_required' },
}
const done = { setupCompletedAt: '2026-12-24T04:00:00Z' }

test.each([
  ['설정 전의 연결 중', waiting, waitingText, '실행 환경 열기', true],
  ['설정 뒤의 연결 중', { ...waiting, ...done }, waitingText, '실행 환경 보기', true],
  ['설정 전의 신호 없음', noSignal, checkPc, '실행 환경 열기', true],
  ['설정 뒤의 신호 없음', { ...noSignal, ...done }, `PC 신호 없음 · ${checkPc}`, '실행 환경 보기', false],
] as const)('홈은 %s 상태에 기다리는 문장과 할 일을 보인다', async (_, change, text, open, help) => {
  view = { ...connected, ...change }
  show('/')
  const row = (await screen.findByRole('link', { name: open })).closest('li')!
  expect(row).toHaveTextContent(text)
  const guide = within(row).queryByRole('link', { name: '켜는 방법 보기' })
  if (help) expect(guide).toHaveAttribute('href', '/settings/help#reconnect-device')
  else expect(guide).not.toBeInTheDocument()
})

test('연결됐는데 TC 실행 기본 모델이 없으면 홈에서 그 프로필을 고르러 간다', async () => {
  view = {
    ...connected,
    tcExecution: { state: 'blocked', reason: 'tc_unset' },
    profiles: [{ profileId: 'profile-tc', kind: 'tc_default', revision: 0, value: null }],
  }
  show('/')
  const pick = await screen.findByRole('link', { name: '모델 고르기' })
  expect(pick).toHaveAttribute('href', '/environment/profiles?profile=profile-tc')
  expect(pick.closest('li')).toHaveTextContent('TC 실행 기본 모델을 고르세요.')
})
