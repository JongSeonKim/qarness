import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type { ContractError, CurrentUser, EnvironmentView } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { connectedEnvironment, environmentHandler } from '@/test/environment'
import { helpHtml, helpHtmlWithInstallLink } from '@/test/help-html'
import { holdResponse } from '@/test/hold-response'
import { setViewportWidth } from '@/test/setup'

const endpoint = (path: string) => `*/api/v1/console${path}`
const requestId = '00000000-0000-4000-8000-000000000012'
const pairingPath = endpoint(`/daemon/pairings/${requestId}`)
const firstAdminCommand = 'qarness users create --role admin --email admin@example.invalid'
const passwordResetCommand = 'qarness users reset-password --email admin@example.invalid'
const admin: CurrentUser = {
  id: '11111111-1111-4111-8111-111111111111',
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}

const server = setupServer(
  environmentHandler,
  http.get(endpoint('/me'), () => HttpResponse.json(admin)),
  http.get(endpoint('/projects'), () => HttpResponse.json([])),
  http.get(endpoint('/admin/projects'), () => HttpResponse.json([])),
  http.get('*/settings/help', () => HttpResponse.html(helpHtmlWithInstallLink)),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  sessionStorage.clear()
  localStorage.clear()
  server.resetHandlers()
  setViewportWidth(1024)
  Reflect.deleteProperty(navigator, 'clipboard')
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

function anonymous() {
  server.use(
    http.get(endpoint('/me'), () =>
      HttpResponse.json<ContractError>(
        { code: 'SESSION_EXPIRED', reason: 'session expired', retryable: false },
        { status: 401 },
      ),
    ),
  )
}

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  const input = userEvent.setup()
  const view = render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { input, router, view }
}

function setClipboard(value: unknown) {
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value })
}

function topicLinks() {
  return ['문제 해결', '설치와 업데이트', '첫 관리자', '관리자 암호 복구'].map((name) =>
    screen.getByRole('link', { name }),
  )
}

test.each([
  ['로그인하지 않은 화면', anonymous, false],
  ['일반 세션 화면', () => undefined, true],
])('네 주제를 순서대로 전환하고 뒤로 가기와 제목 초점이 동작한다 (%s)', async (_name, setSession, signedIn) => {
  setSession()
  const { input, router } = renderAt('/settings/help')
  if (signedIn) await screen.findByRole('navigation', { name: '사이드바' })
  const links = await waitFor(() => topicLinks())
  expect(links[0]!.compareDocumentPosition(links[1]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(links[1]!.compareDocumentPosition(links[2]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(links[2]!.compareDocumentPosition(links[3]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(links[0]!).toHaveAttribute('aria-current', 'true')
  expect(links.slice(1).every((link) => !link.hasAttribute('aria-current'))).toBe(true)
  expect(screen.getByRole('heading', { level: 1, name: '도움말' })).toBeVisible()
  expect(screen.getByRole('navigation', { name: '도움말 주제' })).toBeVisible()
  expect(screen.getByRole('heading', { level: 2, name: '문제 해결' })).toBeVisible()
  expect(document.activeElement).toBe(document.body)

  await input.click(links[1]!)
  expect(await screen.findByRole('heading', { level: 2, name: '설치와 업데이트' })).toHaveFocus()
  expect(screen.getByRole('link', { name: '설치와 업데이트' })).toHaveAttribute('aria-current', 'true')
  expect(screen.getByRole('link', { name: '설치 도구 받기' })).toHaveAttribute(
    'href',
    'https://downloads.example.org/qarness',
  )
  expect(screen.getByRole('link', { name: '설치 도구 받기' })).toHaveAttribute('rel', 'noopener noreferrer')

  await input.click(screen.getByRole('link', { name: '첫 관리자' }))
  expect(await screen.findByRole('heading', { level: 2, name: '첫 관리자' })).toHaveFocus()
  expect(screen.getByRole('link', { name: '첫 관리자' })).toHaveAttribute('aria-current', 'true')

  await input.click(screen.getByRole('link', { name: '관리자 암호 복구' }))
  expect(await screen.findByRole('heading', { level: 2, name: '관리자 암호 복구' })).toHaveFocus()
  expect(screen.getByRole('link', { name: '관리자 암호 복구' })).toHaveAttribute('aria-current', 'true')

  act(() => router.history.back())
  expect(await screen.findByRole('heading', { level: 2, name: '첫 관리자' })).toHaveFocus()
  expect(screen.getByRole('link', { name: '첫 관리자' })).toHaveAttribute('aria-current', 'true')
  act(() => router.history.forward())
  expect(await screen.findByRole('heading', { level: 2, name: '관리자 암호 복구' })).toHaveFocus()
})

test('세션 확인이 끝나 앱 틀 안으로 바뀌어도 주제와 증상, 검색 조건을 유지한다', async () => {
  const response = holdResponse()
  server.use(
    http.get(endpoint('/me'), async () => {
      await response.pending
      return HttpResponse.json(admin)
    }),
  )
  const { input, router } = renderAt('/settings/help')
  await waitFor(() => expect(screen.getByRole('link', { name: '문제 해결' })).toBeVisible())
  const search = await screen.findByLabelText('증상 검색')
  await input.type(search, '작업 폴더')
  await input.click(screen.getByRole('combobox', { name: '주제' }))
  await input.click(await screen.findByRole('option', { name: '실행 환경 상태' }))
  await input.click(screen.getByRole('link', { name: '작업 폴더를 쓸 수 없습니다' }))
  expect(await screen.findByRole('heading', { level: 3, name: '작업 폴더를 쓸 수 없습니다' })).toHaveFocus()
  expect(screen.queryByRole('navigation', { name: '사이드바' })).not.toBeInTheDocument()

  response.release()
  expect(await screen.findByRole('navigation', { name: '사이드바' })).toBeVisible()
  expect(await screen.findByLabelText('증상 검색')).toHaveValue('작업 폴더')
  expect(screen.getByRole('combobox', { name: '주제' })).toHaveTextContent('실행 환경 상태')
  expect(screen.getByRole('link', { name: '작업 폴더를 쓸 수 없습니다' })).toHaveAttribute('aria-current', 'true')
  expect(screen.getByRole('heading', { level: 3, name: '작업 폴더를 쓸 수 없습니다' })).toBeVisible()
  expect(router.state.location.hash).toBe('isolation-work_dir_unavailable')
})

test('세션 확인이 끝나도 고른 설치 주제를 유지한다', async () => {
  const response = holdResponse()
  server.use(
    http.get(endpoint('/me'), async () => {
      await response.pending
      return HttpResponse.json(admin)
    }),
  )
  renderAt('/settings/help#s-install')
  expect(await screen.findByRole('heading', { level: 2, name: '설치와 업데이트' })).toBeVisible()
  response.release()
  await screen.findByRole('navigation', { name: '사이드바' })
  expect(await screen.findByRole('heading', { level: 2, name: '설치와 업데이트' })).toHaveFocus()
  expect(screen.getByRole('link', { name: '설치와 업데이트' })).toHaveAttribute('aria-current', 'true')
})

test.each([
  ['s-install', '설치와 업데이트', 2],
  ['s-update', '업데이트', 3],
  ['update-recovery', '실행 환경 갱신 실패', 3],
] as const)('로그인 전 공개 도움말을 떠났다가 다시 열어도 %s 제목에 초점을 준다', async (hash, heading, level) => {
  anonymous()
  const { router } = renderAt(`/settings/help#${hash}`)
  expect(await screen.findByRole('heading', { level, name: heading })).toHaveFocus()

  await act(async () => {
    await router.navigate({ to: '/' })
  })
  expect(await screen.findByRole('heading', { level: 1, name: '로그인' })).toBeVisible()
  expect(screen.queryByRole('heading', { name: heading })).not.toBeInTheDocument()

  await act(async () => {
    await router.navigate({ to: '/settings/help', hash })
  })
  expect(await screen.findByRole('heading', { level, name: heading })).toHaveFocus()
})

test.each([
  ['공개 도움말', false],
  ['앱 안 도움말', true],
])('%s에서 #s-update로 들어가면 「설치와 업데이트」의 업데이트 절을 연다', async (_, signedIn) => {
  if (signedIn) sessionStorage.setItem('qarness-web:tab-user', admin.id)
  else anonymous()
  const { router } = renderAt('/settings/help#s-update')
  if (signedIn) await screen.findByRole('navigation', { name: '사이드바' })
  expect(await screen.findByRole('heading', { level: 2, name: '설치와 업데이트' })).toBeVisible()
  const update = await screen.findByRole('heading', { level: 3, name: '업데이트' })
  await waitFor(() => expect(update).toHaveFocus())
  expect(screen.getByRole('link', { name: '설치와 업데이트' })).toHaveAttribute('aria-current', 'true')
  expect(
    screen.getByText(
      '업데이트는 PC에서 직접 합니다. 웹이 PC를 업데이트하지 않습니다. 「업데이트 필요」가 보이면 실행 환경을 새 버전으로 바꾸고 다시 켜세요.',
    ),
  ).toBeVisible()
  expect(router.state.location.hash).toBe('s-update')
})

test('검색은 제목, 본문, 이전 제목, 코드를 대상으로 하고 대소문자와 앞뒤 공백을 무시한다', async () => {
  anonymous()
  const { input } = renderAt('/settings/help')
  const search = await screen.findByLabelText('증상 검색')
  expect(search).toHaveAttribute('type', 'search')
  expect(search).toHaveAttribute('placeholder', '증상 또는 오류 문구')
  expect(screen.getByRole('status')).toHaveTextContent('20개 결과')

  await input.type(search, '작업 폴더를 쓸 수')
  expect(screen.getByRole('status')).toHaveTextContent('1개 결과')
  expect(screen.getByRole('link', { name: '작업 폴더를 쓸 수 없습니다' })).toBeVisible()

  await input.clear(search)
  await input.type(search, '상단 띠에서 화면이')
  expect(screen.getByRole('status')).toHaveTextContent('1개 결과')
  expect(screen.getByRole('link', { name: '서버 연결이 끊겼습니다' })).toBeVisible()

  await input.clear(search)
  await input.type(search, '실시간 연결 끊김')
  expect(screen.getByRole('status')).toHaveTextContent('1개 결과')
  expect(screen.getByRole('link', { name: '서버 연결이 끊겼습니다' })).toBeVisible()

  await input.clear(search)
  await input.type(search, '  WORK_DIR_UNAVAILABLE  ')
  expect(screen.getByRole('status')).toHaveTextContent('1개 결과')
  expect(screen.getByRole('link', { name: '작업 폴더를 쓸 수 없습니다' })).toBeVisible()

  await input.clear(search)
  await input.type(search, 'isolation_not_ready')
  expect(screen.getByRole('status')).toHaveTextContent('1개 결과')
  expect(screen.getByRole('link', { name: '실행 환경 문제로 새 실행이 막혔습니다' })).toBeVisible()

  await input.clear(search)
  await input.type(search, '격리 공간')
  expect(screen.getByRole('status')).toHaveTextContent('6개 결과')
  expect(screen.getByRole('link', { name: '실행 환경 문제로 새 실행이 막혔습니다' })).toBeVisible()

  await input.clear(search)
  await input.type(search, 'PC 점검')
  expect(screen.getByRole('status')).toHaveTextContent('6개 결과')

  await input.clear(search)
  await input.type(search, '연결 요청의 기한이 지났습니다')
  expect(screen.getByRole('status')).toHaveTextContent('1개 결과')
  expect(screen.getByRole('link', { name: 'PC를 연결할 수 없습니다' })).toBeVisible()

  await input.clear(search)
  await input.type(search, 'PC의 신호가 없습니다')
  expect(screen.getByRole('status')).toHaveTextContent('1개 결과')
  expect(screen.getByRole('link', { name: 'PC 신호가 없거나 다시 로그인해야 합니다' })).toBeVisible()

  await input.clear(search)
  await input.type(search, 'PC를 업데이트하세요')
  expect(screen.getByRole('status')).toHaveTextContent('1개 결과')
  expect(screen.getByRole('link', { name: '업데이트해야 새 실행을 시작할 수 있습니다' })).toBeVisible()
})

test('주제 선택으로 거르고 결과가 없으면 조건을 지우고 검색 입력에 초점을 준다', async () => {
  anonymous()
  const { input } = renderAt('/settings/help')
  const search = await screen.findByLabelText('증상 검색')
  await input.click(await screen.findByRole('combobox', { name: '주제' }))
  const listbox = await screen.findByRole('listbox', { name: '주제' })
  expect(
    within(listbox)
      .getAllByRole('option')
      .map((option) => option.textContent?.trim()),
  ).toEqual(['모든 주제', '실행 환경 상태', '연결', '로그인', '모델', '실행 환경 업데이트', '업데이트'])
  await input.click(within(listbox).getByRole('option', { name: '실행 환경 상태' }))
  expect(screen.getByRole('status')).toHaveTextContent('6개 결과')
  expect(screen.queryByRole('link', { name: '실행 환경 갱신 실패' })).not.toBeInTheDocument()

  await input.click(screen.getByRole('combobox', { name: '주제' }))
  await input.click(await screen.findByRole('option', { name: '실행 환경 업데이트' }))
  expect(screen.getByRole('status')).toHaveTextContent('1개 결과')
  expect(screen.getByRole('link', { name: '실행 환경 갱신 실패' })).toBeVisible()

  await input.type(search, '없는 증상')
  expect(screen.getByRole('status')).toHaveTextContent('0개 결과')
  expect(screen.getByText('검색 조건에 맞는 증상이 없습니다.')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '검색 조건 지우기' }))
  expect(search).toHaveValue('')
  expect(search).toHaveFocus()
  expect(screen.getByRole('combobox', { name: '주제' })).toHaveTextContent('모든 주제')
  expect(screen.getByRole('status')).toHaveTextContent('20개 결과')
})

test('행을 고르면 주소가 바뀌고 상세 제목에 초점을 주며 고른 증상만 보인다', async () => {
  anonymous()
  const { input, router } = renderAt('/settings/help')
  const search = await screen.findByLabelText('증상 검색')
  await input.type(search, '격리')
  await input.click(await screen.findByRole('link', { name: '작업 폴더를 쓸 수 없습니다' }))
  const detail = await screen.findByRole('heading', { level: 3, name: '작업 폴더를 쓸 수 없습니다' })
  expect(detail).toHaveFocus()
  expect(router.state.location.hash).toBe('isolation-work_dir_unavailable')
  expect(screen.getByText('디스크 공간과 폴더 권한을 확인하세요.')).toBeVisible()
  expect(
    screen.queryByRole('heading', { level: 3, name: '실행 환경 문제로 새 실행이 막혔습니다' }),
  ).not.toBeInTheDocument()
  expect(screen.getByRole('link', { name: '작업 폴더를 쓸 수 없습니다' })).toHaveAttribute('aria-current', 'true')
  expect(search).toHaveValue('격리')
  const ids = Array.from(document.querySelectorAll('[id]')).map((element) => element.id)
  expect(new Set(ids).size).toBe(ids.length)
})

test('다른 화면에서 온 증상 바로가기는 검색과 주제를 풀고 해당 증상을 고른다', async () => {
  anonymous()
  const update = renderAt('/settings/help#update-recovery')
  expect(await screen.findByRole('heading', { level: 3, name: '실행 환경 갱신 실패' })).toHaveFocus()
  expect(update.router.state.location.hash).toBe('update-recovery')
  expect(
    screen.getByText(
      '「실행 환경」에 갱신 실패가 표시되면 마지막으로 확인된 버전과 화면의 확인 방법을 먼저 살펴보세요.',
    ),
  ).toBeVisible()
  expect(screen.queryByText('디스크 공간과 폴더 권한을 확인하세요.')).not.toBeInTheDocument()
  cleanup()

  const isolation = renderAt('/settings/help#isolation')
  expect(await screen.findByRole('heading', { level: 3, name: '실행 환경 문제로 새 실행이 막혔습니다' })).toHaveFocus()
  expect(isolation.router.state.location.hash).toBe('isolation')
  expect(
    screen.getByText(
      '실행 환경은 작업 폴더, 실행 기록 저장, 실행 제어를 확인합니다. 하나라도 안 되면 새 작업을 시작하지 않습니다. PC의 다른 파일을 막는 기능은 아닙니다.',
    ),
  ).toBeVisible()
  expect(screen.getByRole('link', { name: '실행 환경' })).toHaveAttribute('href', '/environment')
  cleanup()

  const knownReason = renderAt('/settings/help?reason=ledger_unavailable#isolation')
  const reasonDetail = await screen.findByRole('heading', { level: 3, name: '실행 기록을 저장할 수 없습니다' })
  expect(reasonDetail).toHaveFocus()
  expect(knownReason.router.state.location.hash).toBe('isolation-ledger_unavailable')
  const search = screen.getByLabelText('증상 검색')
  expect(search).toHaveValue('')
  expect(screen.getByRole('combobox', { name: '주제' })).toHaveTextContent('모든 주제')
  cleanup()

  const leftoverReason = renderAt('/settings/help?reason=ledger_unavailable#isolation')
  expect(await screen.findByRole('heading', { level: 3, name: '실행 기록을 저장할 수 없습니다' })).toBeVisible()
  const otherRow = screen.getByRole('link', { name: '실행 환경 갱신 실패' })
  const user = userEvent.setup()
  await user.click(otherRow)
  expect(await screen.findByRole('heading', { level: 3, name: '실행 환경 갱신 실패' })).toHaveFocus()
  expect(leftoverReason.router.state.location.hash).toBe('update-recovery')
  expect(screen.queryByRole('heading', { level: 3, name: '실행 기록을 저장할 수 없습니다' })).not.toBeInTheDocument()
  cleanup()

  renderAt('/settings/help?reason=unknown_code#isolation')
  expect(await screen.findByRole('heading', { level: 3, name: '실행 환경 문제로 새 실행이 막혔습니다' })).toHaveFocus()
})

test('troubleshooting 앵커는 검색 입력에 초점을 주고 없는 앵커는 목록과 안내를 보인다', async () => {
  anonymous()
  renderAt('/settings/help#troubleshooting')
  const search = await screen.findByLabelText('증상 검색')
  await waitFor(() => expect(search).toHaveFocus())
  expect(screen.getByRole('status')).toHaveTextContent('20개 결과')
  cleanup()

  renderAt('/settings/help#missing-anchor')
  expect(await screen.findByRole('status')).toHaveTextContent('20개 결과')
  const notice = screen.getByText('항목을 찾을 수 없습니다.')
  expect(notice).toHaveFocus()
  expect(screen.getByRole('link', { name: '실행 환경 문제로 새 실행이 막혔습니다' })).toBeVisible()
})

test('연결 화면과 실행 환경의 도움말 링크가 실제 증상 항목을 연다', async () => {
  const environment = (change: Partial<EnvironmentView>) =>
    http.get(endpoint('/me/daemon'), () =>
      HttpResponse.json<EnvironmentView>({ ...connectedEnvironment, isolation: undefined, ...change }),
    )
  const scenarios = [
    {
      path: `/daemon/connect?request=${requestId}`,
      handler: http.get(pairingPath, () =>
        HttpResponse.json<ContractError>({ code: 'NOT_FOUND', reason: 'not found', retryable: false }, { status: 404 }),
      ),
      link: '연결이 안 될 때',
      hash: 'connect-failed',
      heading: 'PC를 연결할 수 없습니다',
    },
    {
      path: '/environment',
      handler: environment({
        connection: 'reconnect_required',
        reconnectReason: 'no_first_hello',
        tcExecution: { state: 'blocked', reason: 'reconnect_required' },
      }),
      link: '도움말 보기',
      hash: 'reconnect-device',
      heading: 'PC 신호가 없거나 다시 로그인해야 합니다',
    },
    {
      path: '/environment',
      handler: environment({
        connection: 'update_required',
        tcExecution: { state: 'blocked', reason: 'update_required' },
      }),
      link: '도움말 보기',
      hash: 'update-required',
      heading: '업데이트해야 새 실행을 시작할 수 있습니다',
    },
  ]

  for (const scenario of scenarios) {
    server.use(scenario.handler)
    const { input, router } = renderAt(scenario.path)
    const link = await screen.findByRole('link', { name: scenario.link })
    expect(link).toHaveAttribute('href', `/settings/help#${scenario.hash}`)
    await input.click(link)
    expect(await screen.findByRole('heading', { level: 3, name: scenario.heading })).toHaveFocus()
    expect(router.state.location.pathname).toBe('/settings/help')
    expect(router.state.location.hash).toBe(scenario.hash)
    cleanup()
  }
})

test('두 관리자 주제에서 정확한 단일 명령을 복사하고 성공 안내를 보인다', async () => {
  anonymous()
  const writeText = vi.fn().mockResolvedValue(undefined)
  const { input } = renderAt('/settings/help#first-admin')
  setClipboard({ writeText })
  const firstCopy = await screen.findByRole('button', { name: '명령 복사, 첫 관리자' })
  await input.click(firstCopy)
  await waitFor(() => expect(writeText).toHaveBeenLastCalledWith(firstAdminCommand))
  expect(await screen.findByRole('status')).toHaveTextContent('명령을 복사했습니다.')
  expect(
    screen.getByText('컨트롤러가 실행되는 서버에서 명령을 실행한 뒤, 표시되지 않는 프롬프트에 암호를 입력하세요.'),
  ).toBeVisible()

  await input.click(screen.getByRole('link', { name: '관리자 암호 복구' }))
  expect(await screen.findByRole('heading', { level: 2, name: '관리자 암호 복구' })).toHaveFocus()
  const resetCopy = await screen.findByRole('button', { name: '명령 복사, 관리자 암호 복구' })
  await input.click(resetCopy)
  expect(writeText).toHaveBeenLastCalledWith(passwordResetCommand)
  expect(await screen.findByRole('status')).toHaveTextContent('명령을 복사했습니다.')
  expect(screen.getByText('발급된 임시 암호로 로그인하면 암호를 바꿔야 합니다.')).toBeVisible()
  expect(
    screen.getByText('출력이 기록되지 않는 개인 터미널에서 암호를 재설정하세요. 기존 세션은 종료됩니다.'),
  ).toBeVisible()
})

test('복사가 거절되거나 클립보드를 쓸 수 없으면 직접 복사 안내를 보이고 주제를 바꾸면 지운다', async () => {
  anonymous()
  const writeText = vi.fn().mockRejectedValue(new Error('denied'))
  const { input } = renderAt('/settings/help#first-admin')
  setClipboard({ writeText })
  await input.click(await screen.findByRole('button', { name: '명령 복사, 첫 관리자' }))
  expect(await screen.findByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
  expect(screen.getByText(firstAdminCommand)).toBeVisible()

  await input.click(screen.getByRole('link', { name: '관리자 암호 복구' }))
  expect(screen.queryByText('명령을 선택해 직접 복사하세요.')).not.toBeInTheDocument()
  await input.click(screen.getByRole('link', { name: '첫 관리자' }))
  expect(screen.queryByText('명령을 선택해 직접 복사하세요.')).not.toBeInTheDocument()

  setClipboard(undefined)
  await input.click(await screen.findByRole('button', { name: '명령 복사, 첫 관리자' }))
  expect(await screen.findByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
})

test('빠르게 여러 번 복사하면 늦게 끝난 앞선 결과가 마지막 결과를 덮지 않는다', async () => {
  anonymous()
  let resolveFirst!: () => void
  const first = new Promise<void>((resolve) => {
    resolveFirst = resolve
  })
  const writeText = vi.fn().mockReturnValueOnce(first).mockRejectedValueOnce(new Error('denied'))
  const { input } = renderAt('/settings/help#first-admin')
  setClipboard({ writeText })
  const copy = await screen.findByRole('button', { name: '명령 복사, 첫 관리자' })
  await input.click(copy)
  await input.click(copy)
  expect(await screen.findByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
  await act(async () => {
    resolveFirst()
    await Promise.resolve()
  })
  expect(screen.getByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
})

test('도움말 본문을 불러오지 못하면 다시 열기 안내를 보인다', async () => {
  anonymous()
  server.use(http.get('*/settings/help', () => new HttpResponse(null, { status: 500 })))
  renderAt('/settings/help')
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('도움말을 열 수 없습니다.')
  expect(within(alert).getByRole('link', { name: '다시 열기' })).toHaveAttribute('href', '/settings/help')
})

test('좁은 화면에서는 증상 상세만 보이고 증상 목록으로 돌아오면 검색과 초점과 스크롤을 되돌린다', async () => {
  setViewportWidth(640)
  const response = holdResponse()
  server.use(
    http.get(endpoint('/me'), async () => {
      await response.pending
      return HttpResponse.json(admin)
    }),
  )
  const { input, router } = renderAt('/settings/help')
  await waitFor(() => expect(screen.getByRole('link', { name: '문제 해결' })).toBeVisible())
  response.release()
  await screen.findByRole('navigation', { name: '사이드바' })
  const main = document.querySelector<HTMLElement>('main[data-scroll-restoration-id="main"]')
  expect(main).not.toBeNull()
  const search = screen.getByLabelText('증상 검색')
  await input.type(search, '격리')
  main!.scrollTop = 180

  const row = screen.getByRole('link', { name: '작업 폴더를 쓸 수 없습니다' })
  await input.click(row)
  expect(await screen.findByRole('heading', { level: 3, name: '작업 폴더를 쓸 수 없습니다' })).toHaveFocus()
  expect(screen.queryByLabelText('증상 검색')).not.toBeInTheDocument()
  const back = screen.getByRole('link', { name: '증상 목록' })
  expect(back).toBeVisible()

  await input.click(back)
  expect(await screen.findByLabelText('증상 검색')).toHaveValue('격리')
  await waitFor(() => expect(screen.getByRole('link', { name: '작업 폴더를 쓸 수 없습니다' })).toHaveFocus())
  expect(main!.scrollTop).toBe(180)

  await input.click(screen.getByRole('link', { name: '작업 폴더를 쓸 수 없습니다' }))
  expect(await screen.findByRole('heading', { level: 3, name: '작업 폴더를 쓸 수 없습니다' })).toHaveFocus()
  act(() => router.history.back())
  await waitFor(() => expect(screen.getByRole('link', { name: '작업 폴더를 쓸 수 없습니다' })).toHaveFocus())
  expect(screen.getByLabelText('증상 검색')).toHaveValue('격리')
  expect(main!.scrollTop).toBe(180)
})

test('아는 reason으로 들어온 뒤 isolation을 고르면 주소에 reason이 없고 다시 열어도 isolation이다', async () => {
  anonymous()
  const first = renderAt('/settings/help?reason=ledger_unavailable#isolation')
  const reasonDetail = await screen.findByRole('heading', { level: 3, name: '실행 기록을 저장할 수 없습니다' })
  expect(reasonDetail).toHaveFocus()
  await waitFor(() => expect(first.router.state.location.searchStr).not.toContain('reason'))
  expect(first.router.state.location.hash).toBe('isolation-ledger_unavailable')

  await first.input.click(screen.getByRole('link', { name: '실행 환경 문제로 새 실행이 막혔습니다' }))
  expect(await screen.findByRole('heading', { level: 3, name: '실행 환경 문제로 새 실행이 막혔습니다' })).toHaveFocus()
  expect(first.router.state.location.hash).toBe('isolation')
  expect(first.router.state.location.searchStr).not.toContain('reason')
  cleanup()

  const reopened = renderAt('/settings/help#isolation')
  expect(await screen.findByRole('heading', { level: 3, name: '실행 환경 문제로 새 실행이 막혔습니다' })).toHaveFocus()
  expect(reopened.router.state.location.hash).toBe('isolation')
  expect(reopened.router.state.location.searchStr).toBe('')
})

test('공개 본문으로 열면 세션 흔적에 따라 세션을 조회하지 않거나 조회해 앱 안 화면으로 바꾼다', async () => {
  let meRequests = 0
  server.use(
    http.get(endpoint('/me'), () => {
      meRequests += 1
      return HttpResponse.json(admin)
    }),
  )
  const publicHelp = new DOMParser().parseFromString(helpHtml, 'text/html').getElementById('public-help')!
  const fallback = document.createElement('main')
  fallback.id = 'help-fallback'
  fallback.innerHTML = publicHelp.outerHTML
  document.body.append(fallback)

  renderAt('/settings/help')
  expect(await screen.findByRole('navigation', { name: '도움말 주제' })).toBeVisible()
  expect(screen.getByRole('heading', { level: 2, name: '문제 해결' })).toBeVisible()
  await act(async () => {
    await Promise.resolve()
  })
  expect(meRequests).toBe(0)
  expect(screen.queryByRole('navigation', { name: '사이드바' })).not.toBeInTheDocument()
  cleanup()
  fallback.remove()

  sessionStorage.setItem('qarness-web:tab-user', admin.id)
  const traced = document.createElement('main')
  traced.id = 'help-fallback'
  traced.innerHTML = publicHelp.outerHTML
  document.body.append(traced)
  renderAt('/settings/help')
  expect(await screen.findByRole('navigation', { name: '사이드바' })).toBeVisible()
  expect(screen.getByRole('heading', { level: 2, name: '문제 해결' })).toBeVisible()
  expect(meRequests).toBeGreaterThan(0)
  cleanup()
  traced.remove()
})

async function restorePage() {
  await act(async () => {
    const event = new Event('pageshow')
    Object.defineProperty(event, 'persisted', { value: true })
    window.dispatchEvent(event)
    await Promise.resolve()
  })
}

test('로그인한 도움말을 같은 계정으로 복원하면 세션을 다시 읽는다', async () => {
  let meRequests = 0
  server.use(
    http.get(endpoint('/me'), () => {
      meRequests += 1
      return HttpResponse.json(admin)
    }),
  )
  sessionStorage.setItem('qarness-web:tab-user', admin.id)
  renderAt('/settings/help')
  expect(await screen.findByRole('navigation', { name: '사이드바' })).toBeVisible()
  const before = meRequests
  await restorePage()
  await waitFor(() => expect(meRequests).toBe(before + 1))
  expect(screen.getByRole('navigation', { name: '사이드바' })).toBeVisible()
})

test('로그인한 도움말 복원 중 세션이 끝났으면 앱 틀을 걷고 공개 도움말을 보인다', async () => {
  let meRequests = 0
  let expired = false
  server.use(
    http.get(endpoint('/me'), () => {
      meRequests += 1
      if (!expired) return HttpResponse.json(admin)
      return HttpResponse.json<ContractError>(
        { code: 'SESSION_EXPIRED', reason: 'expired', retryable: false },
        { status: 401 },
      )
    }),
  )
  sessionStorage.setItem('qarness-web:tab-user', admin.id)
  renderAt('/settings/help')
  expect(await screen.findByRole('navigation', { name: '사이드바' })).toBeVisible()
  const before = meRequests
  expired = true
  await restorePage()
  await waitFor(() => expect(meRequests).toBe(before + 1))
  await waitFor(() => expect(screen.queryByRole('navigation', { name: '사이드바' })).not.toBeInTheDocument())
  expect(await screen.findByRole('navigation', { name: '도움말 주제' })).toBeVisible()
  expect(screen.getByRole('heading', { level: 1, name: '도움말' })).toBeVisible()
})

test('세션을 확인하는 동안 검색어를 입력하면 세션이 끝나도 검색 입력의 초점과 검색어가 남는다', async () => {
  const response = holdResponse()
  server.use(
    http.get(endpoint('/me'), async () => {
      await response.pending
      return HttpResponse.json(admin)
    }),
  )
  const { input } = renderAt('/settings/help')
  const search = await screen.findByLabelText('증상 검색')
  await input.type(search, '격리')
  expect(search).toHaveFocus()

  response.release()
  await screen.findByRole('navigation', { name: '사이드바' })
  const appSearch = await screen.findByLabelText('증상 검색')
  expect(appSearch).toHaveValue('격리')
  expect(appSearch).toHaveFocus()
})

test('검색에서 빠진 행을 좁은 화면에서 목록으로 돌아오면 검색 입력에 초점을 주고 검색어를 지워도 옮기지 않는다', async () => {
  setViewportWidth(640)
  anonymous()
  const { input, router } = renderAt('/settings/help')
  const search = await screen.findByLabelText('증상 검색')
  await input.type(search, '격리')
  act(() => {
    void router.navigate({ hash: 'update-recovery' })
  })
  expect(await screen.findByRole('heading', { level: 3, name: '실행 환경 갱신 실패' })).toHaveFocus()
  await input.click(screen.getByRole('link', { name: '증상 목록' }))
  const returnedSearch = await screen.findByLabelText('증상 검색')
  expect(returnedSearch).toHaveValue('격리')
  await waitFor(() => expect(returnedSearch).toHaveFocus())
  expect(screen.queryByRole('link', { name: '실행 환경 갱신 실패' })).not.toBeInTheDocument()

  await input.clear(returnedSearch)
  expect(await screen.findByRole('link', { name: '실행 환경 갱신 실패' })).toBeVisible()
  expect(returnedSearch).toHaveFocus()
})

test('복사가 진행되는 동안 주제를 바꾸면 늦은 결과가 새 주제에 보이지 않는다', async () => {
  anonymous()
  let resolveCopy!: () => void
  const pending = new Promise<void>((resolve) => {
    resolveCopy = resolve
  })
  const writeText = vi.fn().mockReturnValue(pending)
  const { input } = renderAt('/settings/help#first-admin')
  setClipboard({ writeText })
  await input.click(await screen.findByRole('button', { name: '명령 복사, 첫 관리자' }))
  expect(screen.getByRole('status')).toBeEmptyDOMElement()

  await input.click(screen.getByRole('link', { name: '관리자 암호 복구' }))
  expect(await screen.findByRole('heading', { level: 2, name: '관리자 암호 복구' })).toHaveFocus()
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
  await act(async () => {
    resolveCopy()
    await pending
    await Promise.resolve()
  })
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
  expect(screen.queryByText('명령을 복사했습니다.')).not.toBeInTheDocument()
})

test.each([
  ['작업 폴더', '작업 폴더를 쓸 수 없습니다', 'isolation-work_dir_unavailable'],
  ['실행 기록 저장', '실행 기록을 저장할 수 없습니다', 'isolation-ledger_unavailable'],
  ['실행 제어', '실행을 시작하거나 멈출 수 없습니다', 'isolation-process_control_unavailable'],
  ['원인 확인 불가', '실행 환경 문제의 원인을 알 수 없습니다', 'isolation-undetermined'],
])('실행 환경 상태 본문의 사유 링크 %s를 누르면 그 증상이 열린다', async (label, heading, hash) => {
  anonymous()
  const { input, router } = renderAt('/settings/help#isolation')
  expect(await screen.findByRole('heading', { level: 3, name: '실행 환경 문제로 새 실행이 막혔습니다' })).toHaveFocus()
  await input.click(screen.getByRole('link', { name: label }))
  expect(await screen.findByRole('heading', { level: 3, name: heading })).toHaveFocus()
  expect(router.state.location.hash).toBe(hash)
})

test('주소 앵커가 바뀐 뒤 브라우저가 초점을 지우고 hashchange를 보내도 새 제목으로 초점을 되돌린다', async () => {
  anonymous()
  const { router } = renderAt('/settings/help#update-recovery')
  expect(await screen.findByRole('heading', { level: 3, name: '실행 환경 갱신 실패' })).toHaveFocus()
  await act(async () => {
    await router.navigate({ hash: 'isolation' })
  })
  const isolation = await screen.findByRole('heading', { level: 3, name: '실행 환경 문제로 새 실행이 막혔습니다' })
  expect(isolation).toHaveFocus()
  act(() => {
    isolation.blur()
    window.dispatchEvent(new Event('hashchange'))
  })
  expect(isolation).toHaveFocus()

  const search = screen.getByLabelText('증상 검색')
  search.focus()
  act(() => {
    window.dispatchEvent(new Event('hashchange'))
  })
  expect(search).toHaveFocus()
})
