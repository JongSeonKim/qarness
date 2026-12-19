import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type { ContractError, CurrentUser, EnvironmentView, ProjectView } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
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
const project: ProjectView = { id: '22222222-2222-4222-8222-222222222222', key: 'QA', name: '웹 검사', tcCount: 1 }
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
const server = setupServer(http.get(endpoint('/me'), () => HttpResponse.json(person)))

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
  return { client, input: userEvent.setup() }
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
  expect(screen.getByText(project.name)).toBeVisible()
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

test('Tool의 브라우저 세션을 고르지 않으면 저장하지 않는다', async () => {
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
  await input.click(await screen.findByRole('button', { name: 'Tool 정의 만들기' }))
  await input.type(screen.getByLabelText('이름'), '브라우저')
  await input.type(screen.getByLabelText('용도'), '화면 확인')
  const browser = screen.getByRole('combobox', { name: '브라우저 세션' })
  await input.click(screen.getByRole('button', { name: '저장' }))
  const message = await screen.findByText('브라우저가 필요한지 선택하세요')
  expect(message).toBeVisible()
  expect(browser).toHaveAttribute('aria-invalid', 'true')
  expect(browser).toHaveAttribute('aria-describedby', message.id)
  expect(browser).toHaveFocus()
  expect(saved).not.toHaveBeenCalled()
  await input.click(browser)
  expect(await screen.findByRole('listbox', { name: '브라우저 세션' })).toBeVisible()
  await input.click(await screen.findByRole('option', { name: '필요 없음' }))
  expect(screen.queryByText('브라우저가 필요한지 선택하세요')).not.toBeInTheDocument()
  expect(browser).not.toHaveAttribute('aria-invalid')
  expect(browser).not.toHaveAttribute('aria-describedby')
  expect(saved).not.toHaveBeenCalled()
})

test.each([
  [1, '완료', '이 환경에서는 아직 실행 환경을 연결할 수 없습니다.', '이 환경에서는 아직 회차를 만들 수 없습니다.'],
  [0, '미완료', '먼저 TC를 하나 이상 준비하세요.', '먼저 TC를 하나 이상 준비하세요.'],
])('시작 체크리스트는 TC 수 %i에 맞춰 항목 상태와 차단 사유를 표시한다', async (tcCount, tc, device, round) => {
  server.use(http.get(endpoint('/projects'), () => HttpResponse.json([{ ...project, tcCount }])))
  const { client } = show('/')
  await waitForProjects(client, person.id)
  const list = await screen.findByRole('list')
  expect(within(list).getAllByRole('listitem')).toHaveLength(4)
  for (const [name, status] of [
    ['프로젝트', '완료'],
    ['TC', tc],
    ['실행 환경', '미완료'],
    ['첫 회차', '미완료'],
  ] as const) {
    const line = within(list).getByText(name, { exact: true }).closest('li')
    if (!line) throw new Error(`체크리스트에 ${name} 항목이 없습니다.`)
    expect(within(line).getByText(status, { exact: true })).toBeVisible()
  }
  const connect = within(list).getByRole('button', { name: '실행 환경 연결하기' })
  const create = within(list).getByRole('button', { name: '새 회차' })
  expect(connect).toBeDisabled()
  expect(connect).toHaveAccessibleDescription(device)
  expect(create).toBeDisabled()
  expect(create).toHaveAccessibleDescription(round)
  if (tcCount === 0) {
    expect(within(list).getByRole('link', { name: 'TC 만들기' })).toBeVisible()
    const authorGuide = within(list).getByText(/작성 Agent로 TC를 제안받으려면/)
    expect(authorGuide).toHaveTextContent('작성 Agent로 TC를 제안받으려면 계정 설정의 작성 키가 필요합니다.')
    expect(within(authorGuide).getByRole('link', { name: '계정 설정' })).toHaveAttribute('href', '/account')
  }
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
    if (result.installations.length > 0) {
      expect(screen.getByText('platform-a · v1')).toBeVisible()
    }
    if (result.update?.phase === 'failed') {
      expect(screen.getByRole('link', { name: '도움말 보기' })).toHaveAttribute(
        'href',
        '/settings/help#update-recovery',
      )
    }
    expect(screen.getByText('연결된 실행 환경이 없습니다.')).toBeVisible()
  },
)

test('상단바 도움말은 같은 공개 본문을 일반 세션의 앱 틀 안에서 연다', async () => {
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project])),
    http.get('*/settings/help', () =>
      HttpResponse.html('<article id="public-help"><h1>도움말</h1><p>공개 설치 안내</p></article>'),
    ),
  )
  const { input } = show('/')
  await input.click(await screen.findByRole('link', { name: '도움말' }))
  expect(await screen.findByText('공개 설치 안내')).toBeVisible()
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
    http.get('*/settings/help', () => HttpResponse.html('<article id="public-help"><h1>도움말</h1></article>')),
  )
  show('/settings/help')
  expect(await screen.findByRole('heading', { name: '도움말' })).toBeVisible()
  expect(screen.queryByRole('navigation', { name: '계정' })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: '암호 바꾸기' })).not.toBeInTheDocument()
})
