import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type { ContractError, CurrentUser, EnvironmentView, ProjectView } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { helpHtml } from '@/test/help-html'
import { holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const endpoint = (path: string) => `*/api/v1/console${path}`
const person: CurrentUser = {
  id: '11111111-1111-4111-8111-111111111111',
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}
const member: CurrentUser = {
  ...person,
  role: 'user',
  isAdmin: false,
  allProjectsAccess: false,
  adminCounts: null,
}
const project: ProjectView = { id: '22222222-2222-4222-8222-222222222222', key: 'QA', name: '웹 검사', tcCount: 1 }
const secondProject: ProjectView = {
  id: '33333333-3333-4333-8333-333333333333',
  key: 'QB',
  name: '모바일 검사',
  tcCount: 0,
}
const provider: EnvironmentView['providers']['codex'] = {
  cliVersion: null,
  revision: 0,
  enabled: true,
  installation: 'unknown',
  login: 'unknown',
  quota: 'unknown',
  models: [],
  efforts: {},
  checkedAt: null,
}
const none: EnvironmentView = {
  connection: 'none',
  deviceId: null,
  generation: 0,
  lastSeenAt: null,
  history: [],
  version: 0,
  pendingPairing: null,
  installations: [],
  tcExecution: { state: 'blocked', reason: 'not_connected' },
  update: null,
  sourceMatch: 'unknown',
  providers: { codex: provider, claude: provider },
  profiles: [],
}
const server = setupServer(
  http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),
  http.get(endpoint('/me'), () => HttpResponse.json(person)),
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
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

function show(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { client, input: userEvent.setup(), router }
}

test('프로젝트를 읽는 동안 시작 체크리스트 대신 불러오는 상태를 표시한다', async () => {
  const requested = holdResponse()
  const projects = holdResponse()
  server.use(
    http.get(endpoint('/projects'), async () => {
      requested.release()
      await projects.pending
      return HttpResponse.json([project])
    }),
  )
  const { client } = show('/')
  try {
    await requested.pending
    expect(screen.getByRole('heading', { name: '홈', level: 1 })).toBeVisible()
    const loading = await screen.findByText('시작 상태를 확인하는 중')
    expect(loading).toBeVisible()
    expect(loading).toHaveAttribute('role', 'status')
    expect(screen.queryByRole('list')).not.toBeInTheDocument()
  } finally {
    projects.release()
  }
  await waitForProjects(client, person.id)
  expect(await screen.findByRole('heading', { name: '홈', level: 1 })).toBeVisible()
  expect(screen.getByRole('heading', { name: '시작 체크리스트', level: 2 })).toBeVisible()
  expect(screen.queryByText('시작 상태를 확인하는 중')).not.toBeInTheDocument()
  expect(within(screen.getByRole('main')).getByText(project.name)).toBeVisible()
})

test('홈은 프로젝트 조회에 실패해도 제목을 유지하고 오류를 알린다', async () => {
  server.use(
    http.get(endpoint('/projects'), () =>
      HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
        { status: 503 },
      ),
    ),
  )
  show('/')
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(screen.getByRole('heading', { name: '홈', level: 1 })).toBeVisible()
  expect(screen.queryByRole('heading', { name: '시작 체크리스트' })).not.toBeInTheDocument()
})

test.each([
  ['/tcs', 'TC 목록'],
  ['/tools', 'Tool 목록'],
])('%s 화면은 제목 %s을 표시한다', async (path, title) => {
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project])),
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([])),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
  )
  show(path)
  expect(await screen.findByRole('heading', { name: title, level: 1 })).toBeVisible()
})

test('Tool 만들기에서 브라우저 세션을 고르지 않으면 만들지 않고 고친 칸의 오류만 지운다', async () => {
  const saved = vi.fn()
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project])),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.post(endpoint(`/projects/${project.id}/tools`), () => {
      saved()
      return HttpResponse.json({}, { status: 201 })
    }),
  )
  const { input } = show('/tools')
  await input.click(await screen.findByRole('link', { name: 'Tool 만들기' }))
  expect(await screen.findByRole('heading', { name: '새 Tool', level: 1 })).toBeVisible()
  await input.type(screen.getByLabelText('이름'), '브라우저')
  await input.type(screen.getByLabelText('용도'), '화면 확인')
  const browser = screen.getByRole('combobox', { name: '실행에 필요한 브라우저' })
  await input.click(screen.getByRole('button', { name: '만들기' }))
  const message = await screen.findByText('브라우저가 필요한지 선택하세요')
  expect(message).toBeVisible()
  expect(screen.getByText('사용법을 입력하세요')).toBeVisible()
  expect(browser).toHaveAttribute('aria-invalid', 'true')
  expect(browser).toHaveAttribute('aria-describedby', message.id)
  expect(browser).toHaveFocus()
  expect(saved).not.toHaveBeenCalled()
  await input.click(browser)
  expect(await screen.findByRole('listbox', { name: '실행에 필요한 브라우저' })).toBeVisible()
  await input.click(await screen.findByRole('option', { name: '불필요' }))
  expect(screen.queryByText('브라우저가 필요한지 선택하세요')).not.toBeInTheDocument()
  expect(screen.getByText('사용법을 입력하세요')).toBeVisible()
  expect(browser).not.toHaveAttribute('aria-invalid')
  expect(browser).not.toHaveAttribute('aria-describedby')
  expect(saved).not.toHaveBeenCalled()
})

async function showChecklist(user: CurrentUser, projects: ProjectView[]) {
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(user)),
    http.get(endpoint('/projects'), () => HttpResponse.json(projects)),
  )
  const { client } = show('/')
  await waitForProjects(client, person.id)
  return await screen.findByRole('list')
}

function checklistRows(list: HTMLElement) {
  const rows = within(list).getAllByRole('listitem')
  expect(rows).toHaveLength(4)
  const [first, second, third, fourth] = rows
  if (!first || !second || !third || !fourth) throw new Error('체크리스트에 네 항목이 없습니다.')
  return [first, second, third, fourth] as const
}

function expectRow(row: HTMLElement, title: string, status: '완료' | '미완료') {
  expect(within(row).getByText(title, { exact: true })).toBeVisible()
  expect(within(row).getByRole('img', { name: status })).toBeVisible()
}

function expectNoAction(row: HTMLElement) {
  expect(within(row).queryByRole('link')).not.toBeInTheDocument()
  expect(within(row).queryByRole('button')).not.toBeInTheDocument()
}

function expectBlockedButtons(
  rows: readonly [HTMLElement, HTMLElement, HTMLElement, HTMLElement],
  device: string,
  round = device,
) {
  const connect = within(rows[2]).getByRole('button', { name: '실행 환경 연결하기' })
  expect(connect).toBeDisabled()
  expect(connect).toHaveAccessibleDescription(device)
  const create = within(rows[3]).getByRole('button', { name: '새 회차' })
  expect(create).toBeDisabled()
  expect(create).toHaveAccessibleDescription(round)
}

test('프로젝트가 없는 관리자는 네 항목을 순서대로 보고 프로젝트를 만들 수 있다', async () => {
  const list = await showChecklist(person, [])
  const rows = checklistRows(list)
  expectRow(rows[0], '프로젝트', '미완료')
  expectRow(rows[1], 'TC', '미완료')
  expectRow(rows[2], '실행 환경', '미완료')
  expectRow(rows[3], '첫 회차', '미완료')
  expect(within(rows[0]).getByText('프로젝트가 아직 없습니다.', { exact: true })).toBeVisible()
  expect(within(rows[0]).getByRole('link', { name: '프로젝트 만들기' })).toHaveAttribute('href', '/admin/projects/new')
  expect(rows[1].textContent).toBe('TC')
  expectNoAction(rows[1])
  for (const row of rows.slice(2)) {
    expect(within(row).getByText('프로젝트가 아직 없습니다.', { exact: true })).toBeVisible()
  }
  expectBlockedButtons(rows, '프로젝트가 아직 없습니다.')
  expect(within(list).queryByText('완료')).not.toBeInTheDocument()
  expect(within(list).queryByText('미완료')).not.toBeInTheDocument()
})

test('프로젝트가 없는 일반 사용자는 동작 없이 안내만 본다', async () => {
  const list = await showChecklist(member, [])
  const rows = checklistRows(list)
  expectRow(rows[0], '프로젝트', '미완료')
  expectRow(rows[1], 'TC', '미완료')
  expectRow(rows[2], '실행 환경', '미완료')
  expectRow(rows[3], '첫 회차', '미완료')
  const noProjects = '참여한 프로젝트가 없습니다. 관리자에게 프로젝트 접근 권한을 요청하세요.'
  expect(within(rows[0]).getByText(noProjects, { exact: true })).toBeVisible()
  expectNoAction(rows[0])
  expect(rows[1].textContent).toBe('TC')
  expectNoAction(rows[1])
  for (const row of rows.slice(2)) {
    expect(within(row).getByText(noProjects, { exact: true })).toBeVisible()
  }
  expectBlockedButtons(rows, noProjects)
})

test('프로젝트가 있고 TC가 없으면 TC 행에서 다음 할 일을 안내한다', async () => {
  const list = await showChecklist(person, [{ ...project, tcCount: 0 }])
  const rows = checklistRows(list)
  expectRow(rows[0], '프로젝트', '완료')
  expect(within(rows[0]).getByText('웹 검사', { exact: true })).toBeVisible()
  expectNoAction(rows[0])
  expectRow(rows[1], 'TC', '미완료')
  expect(within(rows[1]).getByText('이 프로젝트에 TC가 없습니다.', { exact: true })).toBeVisible()
  const authorGuide = within(rows[1]).getByText(/작성 Agent로 TC를 제안받으려면/)
  expect(authorGuide).toHaveTextContent('작성 Agent로 TC를 제안받으려면 계정 설정의 작성 키가 필요합니다.')
  expect(within(authorGuide).getByRole('link', { name: '계정 설정' })).toHaveAttribute('href', '/account')
  expect(within(rows[1]).getByRole('link', { name: 'TC 만들기' })).toHaveAttribute('href', '/tcs?project=QA')
  for (const row of rows.slice(2)) {
    expectRow(row, row === rows[2] ? '실행 환경' : '첫 회차', '미완료')
    expect(within(row).getByText('먼저 TC를 하나 이상 준비하세요.', { exact: true })).toBeVisible()
  }
  expectBlockedButtons(rows, '먼저 TC를 하나 이상 준비하세요.')
})

test('프로젝트와 TC가 있으면 TC 행은 완료로 표시하고 동작을 두지 않는다', async () => {
  const list = await showChecklist(person, [project, secondProject])
  const rows = checklistRows(list)
  expectRow(rows[0], '프로젝트', '완료')
  expect(within(rows[0]).getByText('웹 검사, 모바일 검사', { exact: true })).toBeVisible()
  expectNoAction(rows[0])
  expectRow(rows[1], 'TC', '완료')
  expect(rows[1].textContent).toBe('TC')
  expectNoAction(rows[1])
  expectRow(rows[2], '실행 환경', '미완료')
  expect(within(rows[2]).getByText('이 환경에서는 아직 실행 환경을 연결할 수 없습니다.', { exact: true })).toBeVisible()
  expectRow(rows[3], '첫 회차', '미완료')
  expect(within(rows[3]).getByText('이 환경에서는 아직 회차를 만들 수 없습니다.', { exact: true })).toBeVisible()
  expectBlockedButtons(
    rows,
    '이 환경에서는 아직 실행 환경을 연결할 수 없습니다.',
    '이 환경에서는 아직 회차를 만들 수 없습니다.',
  )
})

test('두 번째 프로젝트에만 TC가 있으면 TC 행을 완료로 표시한다', async () => {
  const list = await showChecklist(person, [
    { ...project, tcCount: 0 },
    { ...secondProject, tcCount: 2 },
  ])
  const rows = checklistRows(list)
  expectRow(rows[1], 'TC', '완료')
  expect(rows[1].textContent).toBe('TC')
  expectNoAction(rows[1])
})

test('TC가 없는 프로젝트가 둘이면 첫 프로젝트 key로 TC를 만든다', async () => {
  const list = await showChecklist(person, [
    { ...project, tcCount: 0 },
    { ...secondProject, tcCount: 0 },
  ])
  const rows = checklistRows(list)
  expectRow(rows[1], 'TC', '미완료')
  expect(within(rows[1]).getByRole('link', { name: 'TC 만들기' })).toHaveAttribute('href', '/tcs?project=QA')
})

test('프로젝트가 둘이어도 홈은 프로젝트 목록 외에 TC 목록을 요청하지 않는다', async () => {
  const requested = vi.fn()
  const record = () => {
    requested()
    return HttpResponse.json([])
  }
  server.use(
    http.get(endpoint('/projects'), () =>
      HttpResponse.json([
        { ...project, tcCount: 1 },
        { ...secondProject, tcCount: 1 },
      ]),
    ),
    http.get(endpoint(`/projects/${project.id}/test-cases`), record),
    http.get(endpoint(`/projects/${secondProject.id}/test-cases`), record),
  )
  const { client } = show('/')
  await waitForProjects(client, person.id)
  const list = await screen.findByRole('list')
  const rows = checklistRows(list)
  expectRow(rows[1], 'TC', '완료')
  expect(requested).not.toHaveBeenCalled()
})

test('미할당 사용자의 시작 화면에는 프로젝트 이름이나 관리자 메뉴가 없다', async () => {
  server.use(
    http.get(endpoint('/me'), () =>
      HttpResponse.json<CurrentUser>({
        ...person,
        isAdmin: false,
        allProjectsAccess: false,
        role: 'user',
        adminCounts: null,
      }),
    ),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
  )
  const { client } = show('/')
  await waitForProjects(client, person.id)
  expect(
    (await screen.findAllByText('참여한 프로젝트가 없습니다. 관리자에게 프로젝트 접근 권한을 요청하세요.'))[0],
  ).toBeVisible()
  expect(screen.queryByRole('group', { name: '관리자' })).not.toBeInTheDocument()
})

test.each([
  [none, '외부 호환 정보가 제공되지 않았습니다.', '정보가 제공되지 않았습니다.'],
  [
    {
      ...none,
      installations: [
        {
          linuxPlatform: 'platform-a',
          channel: 'test',
          environmentVersion: 'v1',
          recordUrl: 'https://release.example.org/v1',
          releaseNotes: '시험 버전 안내',
        },
      ],
      update: { phase: 'in_progress', error: null },
    },
    '시험 버전 안내',
    '갱신 중',
  ],
  [
    {
      ...none,
      update: { phase: 'failed', error: { reason: '설치가 중단되었습니다.', action: '운영자에게 문의하세요.' } },
    },
    '외부 호환 정보가 제공되지 않았습니다.',
    '갱신 실패',
  ],
] satisfies [EnvironmentView, string, string][])(
  '외부 정보는 관측된 값과 미제공을 구분한다 (%#)',
  async (result, installation, update) => {
    server.use(http.get(endpoint('/me/daemon'), () => HttpResponse.json(result)))
    show('/environment')
    expect(await screen.findByText(installation)).toBeVisible()
    expect(screen.getByText(update)).toBeVisible()
    expect(screen.getByRole('link', { name: '설치 안내' })).toHaveAttribute('href', '/settings/help#s-install')
    if (result.installations.length > 0) {
      expect(screen.getByText('platform-a · v1')).toBeVisible()
    }
    if (result.update?.phase === 'failed') {
      const updateCard = screen
        .getByRole('heading', { level: 2, name: '갱신과 복구 정보' })
        .closest<HTMLElement>('section')
      expect(updateCard).not.toBeNull()
      expect(within(updateCard!).getByRole('link', { name: '도움말 보기' })).toHaveAttribute(
        'href',
        '/settings/help#update-recovery',
      )
    }
    expect(screen.getByText('연결된 PC가 없습니다.')).toBeVisible()
  },
)

test('연결되지 않은 실행 환경은 연결 상태 카드와 설치 도움말을 보여 준다', async () => {
  server.use(http.get(endpoint('/me/daemon'), () => HttpResponse.json(none)))
  show('/environment')
  const card = (await screen.findByRole('heading', { level: 2, name: '연결 상태' })).closest<HTMLElement>('section')
  expect(card).not.toBeNull()
  expect(within(card!).getByText('연결 안 됨')).toBeVisible()
  expect(within(card!).getByText('연결된 PC가 없습니다.')).toBeVisible()
  expect(within(card!).getByRole('link', { name: '도움말 보기' })).toBeVisible()
})

test('실행 환경 도움말 링크는 같은 화면에서 열고 다시 들어와도 제목에 초점을 준다', async () => {
  server.use(
    http.get(endpoint('/me/daemon'), () =>
      HttpResponse.json({
        ...none,
        update: { phase: 'failed', error: { reason: '설치가 중단되었습니다.', action: '운영자에게 문의하세요.' } },
      } satisfies EnvironmentView),
    ),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
    http.get('*/settings/help', () => HttpResponse.html(helpHtml)),
  )
  const { input, router } = show('/environment')
  const card = async (name: string) => {
    const section = (await screen.findByRole('heading', { level: 2, name })).closest<HTMLElement>('section')
    if (!section) throw new Error(`${name} 카드를 찾지 못했습니다.`)
    return section
  }
  const installCard = await card('설치 대상과 호환 정보')

  await input.click(within(installCard).getByRole('link', { name: '설치 안내' }))
  expect(await screen.findByRole('heading', { level: 2, name: '설치와 업데이트' })).toHaveFocus()
  expect(router.state.location.pathname).toBe('/settings/help')
  expect(router.state.location.hash).toBe('s-install')
  expect(screen.getByRole('navigation', { name: '사이드바' })).toBeVisible()

  act(() => router.history.back())
  await input.click(within(await card('설치 대상과 호환 정보')).getByRole('link', { name: '설치 안내' }))
  expect(await screen.findByRole('heading', { level: 2, name: '설치와 업데이트' })).toHaveFocus()

  act(() => router.history.back())
  await input.click(within(await card('갱신과 복구 정보')).getByRole('link', { name: '도움말 보기' }))
  expect(await screen.findByRole('heading', { level: 3, name: '실행 환경 갱신 실패' })).toHaveFocus()
  expect(router.state.location.hash).toBe('update-recovery')

  act(() => router.history.back())
  await input.click(within(await card('연결 상태')).getByRole('link', { name: '도움말 보기' }))
  expect(await screen.findByRole('heading', { level: 2, name: '설치와 업데이트' })).toHaveFocus()
  expect(router.state.location.hash).toBe('s-install')
})

test('상단바 도움말은 같은 공개 본문을 일반 세션의 앱 틀 안에서 연다', async () => {
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project])),
    http.get('*/settings/help', () => HttpResponse.html(helpHtml)),
  )
  const { input } = show('/')
  await input.click(await screen.findByRole('link', { name: '도움말' }))
  expect(await screen.findByRole('heading', { level: 2, name: '문제 해결' })).toBeVisible()
  expect(screen.getByLabelText('증상 검색')).toBeVisible()
  expect(screen.getByRole('link', { name: '도움말' })).toHaveAttribute('aria-current', 'page')
  expect(
    within(screen.getByRole('navigation', { name: '사이드바' })).getByRole('link', { name: '홈' }),
  ).not.toHaveAttribute('aria-current', 'page')
})

test('제한 세션의 도움말은 암호 변경 창 대신 공개 본문을 읽게 한다', async () => {
  server.use(
    http.get(endpoint('/me'), () =>
      HttpResponse.json<ContractError>(
        { code: 'PASSWORD_CHANGE_REQUIRED', reason: 'Password change required', retryable: false },
        { status: 403 },
      ),
    ),
    http.get('*/settings/help', () => HttpResponse.html(helpHtml)),
  )
  show('/settings/help')
  expect(await screen.findByRole('heading', { name: '도움말' })).toBeVisible()
  expect(screen.getByRole('heading', { level: 2, name: '문제 해결' })).toBeVisible()
  expect(screen.queryByRole('navigation', { name: '계정' })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: '암호 바꾸기' })).not.toBeInTheDocument()
})
