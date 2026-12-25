import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type { AuditItem, AuditPage, ContractError, CurrentUser, ProjectView, User } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { holdResponse } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'

const endpoint = (path: string) => `*/api/v1/console${path}`
const requestId = '22222222-2222-4222-8222-222222222222'
const userId = '11111111-1111-4111-8111-111111111111'
const projectId = '33333333-3333-4333-8333-333333333333'
const secondProjectId = '44444444-4444-4444-8444-444444444444'
const currentEmail = 'current@example.org'
const subjectEmail = 'user@example.org'
const short = (id: string) => `${id.slice(0, 8)}…`
const contractError = (code: string, status: number) =>
  HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status })

const admin: CurrentUser = {
  id: '2bfb72c0-e61f-434a-b00a-afc512a1c1c9',
  email: 'operator@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}
const member: CurrentUser = {
  ...admin,
  role: 'user',
  isAdmin: false,
  allProjectsAccess: false,
  adminCounts: null,
}

const people: User[] = [
  {
    userId: requestId,
    email: currentEmail,
    role: 'user',
    status: 'active',
    mustChangePassword: false,
    expiresAt: null,
    version: 1,
  },
  {
    userId,
    email: subjectEmail,
    role: 'admin',
    status: 'active',
    mustChangePassword: false,
    expiresAt: null,
    version: 1,
  },
]

const audit: AuditItem = {
  id: '55555555-5555-4555-8555-555555555555',
  at: '2026-12-16T00:00:00Z',
  event: 'password_reset_cli',
  source: 'server_cli',
  actorId: null,
  actorRole: null,
  projectName: null,
  subjectType: 'user',
  subjectId: userId,
  projectId: null,
  requestId,
  outcome: 'success',
  reasonCode: null,
}
const access: AuditItem = {
  ...audit,
  id: '66666666-6666-4666-8666-666666666666',
  event: 'project_access_changed',
  source: 's13',
  actorId: requestId,
  actorRole: 'admin',
  projectId,
  projectName: '주문 처리 QA',
}
const projectAudit: AuditItem = {
  ...access,
  event: 'project_updated',
  subjectType: 'project',
  subjectId: projectId,
  projectName: 'QA@서울',
}
const keyAudit: AuditItem = {
  ...audit,
  event: 'author_key_revoked',
  source: 'web',
  actorId: requestId,
  actorRole: 'user',
  subjectType: 'author_key',
}

const project: ProjectView = { id: projectId, key: 'QA', name: '새 이름', tcCount: 1 }

const server = setupServer(
  inboxHandler,
  workloadHandler,
  environmentHandler,
  http.get(endpoint('/me'), () => HttpResponse.json(admin)),
  http.get(endpoint('/users'), () => HttpResponse.json<User[]>(people)),
  http.get(endpoint('/projects'), () => HttpResponse.json<ProjectView[]>([project])),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  server.resetHandlers()
  sessionStorage.clear()
  localStorage.clear()
})
afterAll(() => {
  server.close()
  vi.unstubAllGlobals()
})

function showRoute(path = '/admin/audit', user: CurrentUser = admin) {
  sessionStorage.setItem('qarness-web:tab-user', user.id)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { input: userEvent.setup(), client, router }
}

function showAuditPage(item: AuditItem = audit, nextCursor: string | null = null) {
  server.use(http.get(endpoint('/audit-events'), () => HttpResponse.json<AuditPage>({ items: [item], nextCursor })))
  return showRoute()
}

function chooseOption(input: ReturnType<typeof userEvent.setup>, label: string, option: string) {
  return (async () => {
    await input.click(screen.getByRole('combobox', { name: label }))
    const listbox = await screen.findByRole('listbox', { name: label })
    await input.click(within(listbox).getByRole('option', { name: option }))
  })()
}

function auditRow(table: HTMLElement, name: RegExp) {
  return within(table).getByRole('rowheader', { name }).closest('tr')!
}

const resetHeader = /^서버에서 암호 재설정\s*서버 CLI$/
const accessHeader = /^프로젝트 접근 변경\s*웹 관리$/
const loginHeader = /^로그인\s*서버 CLI$/

const displayCases: {
  title: string
  row: AuditItem
  header: RegExp
  users: User[] | 'failed'
  actor: string
  subject: string
  subjectIsId: boolean
  badge: string | null
}[] = [
  {
    title: '사용자 목록의 현재 이메일과 사건 당시 역할을 표시한다',
    row: access,
    header: accessHeader,
    users: people,
    actor: currentEmail,
    subject: subjectEmail,
    subjectIsId: false,
    badge: '관리자',
  },
  {
    title: '행위자가 사용자 목록에 없으면 축약 ID만 보인다',
    row: access,
    header: accessHeader,
    users: [people[1]!],
    actor: short(requestId),
    subject: subjectEmail,
    subjectIsId: false,
    badge: '관리자',
  },
  {
    title: '사용자 목록 조회에 실패하면 행위자와 대상을 축약 ID만 보인다',
    row: access,
    header: accessHeader,
    users: 'failed' as const,
    actor: short(requestId),
    subject: short(userId),
    subjectIsId: true,
    badge: '관리자',
  },
  {
    title: '역할 미상은 배지를 보이지 않는다',
    row: { ...access, actorRole: 'unknown' },
    header: accessHeader,
    users: people,
    actor: currentEmail,
    subject: subjectEmail,
    subjectIsId: false,
    badge: null,
  },
  {
    title: '계정 없는 행위자는 —로 표시한다',
    row: audit,
    header: resetHeader,
    users: people,
    actor: '—',
    subject: subjectEmail,
    subjectIsId: false,
    badge: null,
  },
  {
    title: '프로젝트 대상은 사건 당시 프로젝트 이름을 쓴다',
    row: projectAudit,
    header: /^프로젝트 변경\s*웹 관리$/,
    users: people,
    actor: currentEmail,
    subject: 'QA@서울',
    subjectIsId: false,
    badge: '관리자',
  },
  {
    title: '작성 Agent 키 대상은 종류 이름을 쓴다',
    row: keyAudit,
    header: /^작성 키 폐기\s*웹$/,
    users: people,
    actor: currentEmail,
    subject: '작성 Agent 키',
    subjectIsId: false,
    badge: '사용자',
  },
]

test.each(displayCases)('감사 표시: $title', async (display) => {
  server.use(
    http.get(endpoint('/users'), (): HttpResponse<User[] | ContractError> =>
      display.users === 'failed' ? contractError('UNAVAILABLE', 503) : HttpResponse.json<User[]>(display.users),
    ),
    http.get(endpoint('/projects'), () => HttpResponse.json<ProjectView[]>([project])),
    http.get(endpoint('/audit-events'), () => HttpResponse.json<AuditPage>({ items: [display.row], nextCursor: null })),
  )
  showRoute()
  const table = await screen.findByRole('table', { name: '감사 기록' })
  const row = auditRow(table, display.header)
  const cells = within(row).getAllByRole('cell')
  const actor = cells[1]!
  const subject = cells[2]!

  if (display.actor === '—') expect(actor.textContent).toBe('—')
  else {
    expect(actor).toHaveTextContent(display.actor)
    if (display.actor === short(requestId)) expect(actor).not.toHaveTextContent(currentEmail)
  }
  if (display.badge) expect(within(actor).getByText(display.badge)).toBeVisible()
  else {
    expect(within(actor).queryByText('관리자')).not.toBeInTheDocument()
    expect(within(actor).queryByText('사용자')).not.toBeInTheDocument()
  }

  if (display.subjectIsId) expect(subject.textContent).toBe(display.subject)
  else expect(subject).toHaveTextContent(display.subject)
  if (display.row.subjectType === 'project') expect(subject).not.toHaveTextContent(project.name)
  if (display.row.subjectId) expect(subject).toHaveTextContent(short(display.row.subjectId))
})

test('기본 기간과 다음 페이지를 유지하고 요청 ID를 복사한다', async () => {
  const queries: URLSearchParams[] = []
  server.use(
    http.get(endpoint('/audit-events'), ({ request }): HttpResponse<AuditPage | ContractError> => {
      const query = new URL(request.url).searchParams
      queries.push(query)
      if (query.get('cursor')) {
        return HttpResponse.json<AuditPage>({
          items: [{ ...audit, id: 'b4aa07f7-3a62-40ee-99aa-5066043b4914', event: 'login' }],
          nextCursor: null,
        })
      }
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: 'next_page' })
    }),
  )
  const { input } = showRoute()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건 이상')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '더 보기' }))
  expect(await screen.findByText('최근 30일 · 감사 기록 2건')).toBeVisible()
  const [first, second] = queries
  expect(first).toBeDefined()
  expect(second).toBeDefined()
  expect(Date.parse(first!.get('to') ?? '') - Date.parse(first!.get('from') ?? '')).toBe(30 * 24 * 60 * 60 * 1000)
  expect(second!.get('from')).toBe(first!.get('from'))
  expect(second!.get('to')).toBe(first!.get('to'))
  expect(second!.get('cursor')).toBe('next_page')

  const table = screen.getByRole('table', { name: '감사 기록' })
  const originalRow = auditRow(table, resetHeader)
  const copyButton = within(originalRow).getByRole('button', { name: `요청 ID 복사 ${requestId}` })
  expect(copyButton.parentElement).toHaveTextContent(/^22222222…/)
  await input.click(copyButton)
  expect(await screen.findByText('ID를 복사했습니다.')).toBeVisible()
  expect(await navigator.clipboard.readText()).toBe(requestId)
  const firstNotice = screen.getByText('ID를 복사했습니다.')
  await input.click(copyButton)
  await waitFor(() => expect(screen.getByText('ID를 복사했습니다.')).not.toBe(firstNotice))

  const earlier = holdResponse()
  const later = holdResponse()
  let call = 0
  vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(() => {
    call += 1
    return call === 1
      ? earlier.pending.then(() => undefined)
      : later.pending.then(() => {
          throw new Error('clipboard failed')
        })
  })
  await input.click(copyButton)
  await input.click(copyButton)
  await act(async () => {
    later.release()
    await Promise.resolve()
  })
  expect(await screen.findByText('ID를 복사하지 못했습니다.')).toBeVisible()
  expect(screen.queryByText('ID를 복사했습니다.')).not.toBeInTheDocument()
  await act(async () => {
    earlier.release()
    await Promise.resolve()
  })
  await waitFor(() => expect(screen.getByText('ID를 복사하지 못했습니다.')).toBeVisible())
  expect(screen.queryByText('ID를 복사했습니다.')).not.toBeInTheDocument()
})

test('요청 ID만 조회할 때 기간을 빼고 전체 기간 요약으로 초점을 옮긴다', async () => {
  const queries: URLSearchParams[] = []
  server.use(
    http.get(endpoint('/audit-events'), ({ request }) => {
      queries.push(new URL(request.url).searchParams)
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: null })
    }),
  )
  const { input } = showRoute()
  await screen.findByText('최근 30일 · 감사 기록 1건')
  await input.type(screen.getByRole('textbox', { name: '요청 ID' }), requestId)
  await input.click(screen.getByRole('button', { name: '기간 지우기' }))
  const summary = await screen.findByText('전체 기간 · 감사 기록 1건')
  await waitFor(() => expect(summary).toHaveFocus())
  expect([...queries.at(-1)!.entries()]).toEqual([['requestId', requestId]])
})

test('날짜 칸의 접근성 이름에는 라벨만 들어가고 달력 버튼은 따로 있다', async () => {
  const { input } = showAuditPage()
  await screen.findByText('최근 30일 · 감사 기록 1건')
  const from = screen.getByLabelText('시작 날짜·시각')
  const to = screen.getByLabelText('종료 날짜·시각 (제외)')
  expect(from).toHaveAccessibleName('시작 날짜·시각')
  expect(to).toHaveAccessibleName('종료 날짜·시각 (제외)')
  for (const [name, field] of [
    ['시작 날짜·시각', from],
    ['종료 날짜·시각 (제외)', to],
  ] as const) {
    const label = screen.getByText(name, { exact: true, selector: 'label' })
    expect(within(label).queryByRole('button')).not.toBeInTheDocument()
    expect(field.closest('label')).toBeNull()
  }
  expect(screen.getByRole('button', { name: '시작 날짜·시각 달력 열기' })).toBeVisible()
  expect(screen.getByRole('button', { name: '종료 날짜·시각 달력 열기' })).toBeVisible()
  await input.click(screen.getByText('시작 날짜·시각', { exact: true, selector: 'label' }))
  expect(from).toHaveFocus()
})

test('조회하는 동안 다른 칸으로 옮긴 초점은 결과가 와도 유지한다', async () => {
  const held = holdResponse()
  let calls = 0
  server.use(
    http.get(endpoint('/audit-events'), async ({ request }) => {
      calls += 1
      if (new URL(request.url).searchParams.has('requestId')) {
        await held.pending
      }
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: null })
    }),
  )
  const { input } = showRoute()
  await screen.findByText('최근 30일 · 감사 기록 1건')
  const requestField = screen.getByRole('textbox', { name: '요청 ID' })
  await input.type(requestField, requestId)
  await input.click(screen.getByRole('button', { name: '조회' }))
  await waitFor(() => expect(calls).toBe(2))
  await input.click(requestField)
  expect(requestField).toHaveFocus()
  await act(async () => {
    held.release()
    await Promise.resolve()
  })
  const summary = await screen.findByText('전체 기간 · 감사 기록 1건')
  expect(requestField).toHaveFocus()
  expect(summary).not.toHaveFocus()
})

test('해가 다른 시각은 날짜와 시각을 두 줄로 표시한다', async () => {
  const lastYear = { ...audit, at: new Date(2025, 11, 28, 23, 58).toISOString() }
  showAuditPage(lastYear)
  const table = await screen.findByRole('table', { name: '감사 기록' })
  const row = auditRow(table, resetHeader)
  const time = row.querySelector('time')!
  expect(time).toHaveTextContent('2025-12-28 23:58')
  expect([...time.querySelectorAll('span')].map((span) => span.textContent)).toEqual(['2025-12-28', '23:58'])
})

test('사용자와 프로젝트를 골라 조회하면 ID를 보내고 같은 이름 프로젝트는 키로 구분한다', async () => {
  const queries: URLSearchParams[] = []
  const projects: ProjectView[] = [
    { id: projectId, key: 'QA', name: '같은 이름', tcCount: 1 },
    { id: secondProjectId, key: 'QB', name: '같은 이름', tcCount: 1 },
    { id: '55555555-5555-4555-8555-555555555556', key: 'QC', name: '단독', tcCount: 1 },
  ]
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json<ProjectView[]>(projects)),
    http.get(endpoint('/audit-events'), ({ request }) => {
      queries.push(new URL(request.url).searchParams)
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: null })
    }),
  )
  const { input } = showRoute()
  await screen.findByText('최근 30일 · 감사 기록 1건')

  await input.click(screen.getByRole('combobox', { name: '사용자' }))
  const usersList = await screen.findByRole('listbox', { name: '사용자' })
  await input.click(within(usersList).getByRole('option', { name: subjectEmail }))

  await input.click(screen.getByRole('combobox', { name: '프로젝트' }))
  const projectsList = await screen.findByRole('listbox', { name: '프로젝트' })
  expect(within(projectsList).getByRole('option', { name: '같은 이름 (QA)' })).toBeVisible()
  await input.click(within(projectsList).getByRole('option', { name: '같은 이름 (QB)' }))

  await input.click(screen.getByRole('button', { name: '조회' }))
  await waitFor(() => expect(queries.length).toBe(2))
  expect(queries[1]!.get('userId')).toBe(userId)
  expect(queries[1]!.get('projectId')).toBe(secondProjectId)
  expect(queries[1]!.get('from')).toBeTruthy()
  expect(queries[1]!.get('to')).toBeTruthy()
})

test('사용자와 프로젝트 목록이 503이어도 감사 결과를 보이고 두 선택 상자는 전체만 비활성으로 둔다', async () => {
  server.use(
    http.get(endpoint('/users'), () => contractError('UNAVAILABLE', 503)),
    http.get(endpoint('/projects'), () => contractError('UNAVAILABLE', 503)),
    http.get(endpoint('/audit-events'), () => HttpResponse.json<AuditPage>({ items: [audit], nextCursor: null })),
  )
  showRoute()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건')).toBeVisible()
  const table = await screen.findByRole('table', { name: '감사 기록' })
  expect(auditRow(table, resetHeader)).toBeVisible()
  const usersSelect = screen.getByRole('combobox', { name: '사용자' })
  const projectsSelect = screen.getByRole('combobox', { name: '프로젝트' })
  for (const select of [usersSelect, projectsSelect]) {
    expect(select).toBeDisabled()
    expect(select).toHaveTextContent('전체')
  }
})

const invalidPeriods = [
  { title: '시작만 입력', from: '2026-12-01T00:00', to: '', message: '시작과 종료를 함께 입력하세요' },
  { title: '종료만 입력', from: '', to: '2026-12-02T00:00', message: '시작과 종료를 함께 입력하세요' },
  {
    title: '종료가 시작과 같음',
    from: '2026-12-02T00:00',
    to: '2026-12-02T00:00',
    message: '종료는 시작보다 늦어야 합니다',
  },
  {
    title: '종료가 시작보다 빠름',
    from: '2026-12-02T00:00',
    to: '2026-12-01T00:00',
    message: '종료는 시작보다 늦어야 합니다',
  },
  {
    title: '90일 초과',
    from: '2026-09-01T00:00',
    to: '2026-12-02T00:00',
    message: '기간은 90일까지 조회할 수 있습니다',
  },
] as const

test.each(invalidPeriods)('기간 오류($title)에서는 조회하지 않고 날짜 칸에 오류를 묶는다', async (period) => {
  let requests = 0
  server.use(
    http.get(endpoint('/audit-events'), () => {
      requests += 1
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: null })
    }),
  )
  const { input } = showRoute()
  await screen.findByText('최근 30일 · 감사 기록 1건')
  const from = screen.getByLabelText('시작 날짜·시각')
  const to = screen.getByLabelText('종료 날짜·시각 (제외)')
  if (period.from) fireEvent.change(from, { target: { value: period.from } })
  if (period.to) fireEvent.change(to, { target: { value: period.to } })
  await input.click(screen.getByRole('button', { name: '조회' }))
  const message = await screen.findByText(period.message)
  expect(message).toHaveAttribute('role', 'alert')
  expect(requests).toBe(1)
  for (const field of [from, to]) {
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(field).toHaveAttribute('aria-describedby', message.id)
  }
  expect(from).toHaveFocus()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건')).toBeVisible()
})

test('더 보기 실패 뒤 행을 유지하고 다시 시도하면 다음 페이지를 이어서 읽는다', async () => {
  let page = 0
  const held = holdResponse()
  const queries: URLSearchParams[] = []
  server.use(
    http.get(endpoint('/audit-events'), async ({ request }): Promise<HttpResponse<AuditPage | ContractError>> => {
      const query = new URL(request.url).searchParams
      queries.push(query)
      page += 1
      if (page === 1) return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: 'next_page' })
      if (page === 2) return contractError('UNAVAILABLE', 503)
      await held.pending
      return HttpResponse.json<AuditPage>({
        items: [{ ...audit, id: 'b4aa07f7-3a62-40ee-99aa-5066043b4914', event: 'login' }],
        nextCursor: null,
      })
    }),
  )
  const { input } = showRoute()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건 이상')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '더 보기' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('불러오지 못했습니다.')
  const table = screen.getByRole('table', { name: '감사 기록' })
  expect(auditRow(table, resetHeader)).toBeVisible()
  expect(within(table).queryByText('로그인')).not.toBeInTheDocument()
  const retry = screen.getByRole('button', { name: '다시 시도' })
  retry.focus()
  await input.keyboard('{Enter}')
  await waitFor(() => expect(page).toBe(3))
  expect(retry).toHaveAttribute('aria-disabled', 'true')
  expect(retry).toHaveFocus()
  await input.keyboard('{Enter}')
  expect(page).toBe(3)
  await act(async () => {
    held.release()
    await Promise.resolve()
  })
  const summary = await screen.findByText('최근 30일 · 감사 기록 2건')
  expect(summary).toBeVisible()
  await waitFor(() => expect(summary).toHaveFocus())
  expect(auditRow(table, loginHeader)).toBeVisible()
  expect(auditRow(table, resetHeader)).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(queries.at(-1)!.get('cursor')).toBe('next_page')
})

test('다시 시도 중에는 버튼에 초점을 두고 중복 요청을 막으며 끝나면 요약으로 옮긴다', async () => {
  const held = holdResponse()
  let calls = 0
  server.use(
    http.get(endpoint('/audit-events'), async (): Promise<HttpResponse<AuditPage | ContractError>> => {
      calls += 1
      if (calls === 1) return contractError('UNAVAILABLE', 503)
      await held.pending
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: 'next_page' })
    }),
  )
  const { input } = showRoute()
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  retry.focus()
  await input.keyboard('{Enter}')
  await waitFor(() => expect(calls).toBe(2))
  expect(retry).toHaveAttribute('aria-disabled', 'true')
  expect(retry).toHaveFocus()
  await input.keyboard('{Enter}')
  expect(calls).toBe(2)
  await act(async () => {
    held.release()
    await Promise.resolve()
  })
  const summary = await screen.findByText('최근 30일 · 감사 기록 1건 이상')
  expect(summary).toBeVisible()
  await waitFor(() => expect(summary).toHaveFocus())
  expect(screen.getByRole('button', { name: '더 보기' })).not.toHaveFocus()
})

test('더 보기 중에는 버튼에 초점을 두고 중복 요청을 막으며 마지막 쪽이면 요약으로 옮긴다', async () => {
  const held = holdResponse()
  let cursorCalls = 0
  server.use(
    http.get(endpoint('/audit-events'), async ({ request }) => {
      if (new URL(request.url).searchParams.has('cursor')) {
        cursorCalls += 1
        await held.pending
        return HttpResponse.json<AuditPage>({
          items: [{ ...audit, id: 'b4aa07f7-3a62-40ee-99aa-5066043b4914', event: 'login' }],
          nextCursor: null,
        })
      }
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: 'next_page' })
    }),
  )
  const { input } = showRoute()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건 이상')).toBeVisible()
  const more = screen.getByRole('button', { name: '더 보기' })
  more.focus()
  await input.keyboard('{Enter}')
  await waitFor(() => expect(cursorCalls).toBe(1))
  expect(more).toHaveAttribute('aria-disabled', 'true')
  expect(more).toHaveFocus()
  await input.keyboard('{Enter}')
  expect(cursorCalls).toBe(1)
  await act(async () => {
    held.release()
    await Promise.resolve()
  })
  const summary = await screen.findByText('최근 30일 · 감사 기록 2건')
  expect(summary).toBeVisible()
  await waitFor(() => expect(summary).toHaveFocus())
})

test('더 보기 다시 시도 뒤 다음 쪽이 남아 있으면 더 보기 버튼에 초점을 둔다', async () => {
  let page = 0
  server.use(
    http.get(endpoint('/audit-events'), (): HttpResponse<AuditPage | ContractError> => {
      page += 1
      if (page === 1) return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: 'second' })
      if (page === 2) return contractError('UNAVAILABLE', 503)
      return HttpResponse.json<AuditPage>({
        items: [{ ...audit, id: 'b4aa07f7-3a62-40ee-99aa-5066043b4914', event: 'login' }],
        nextCursor: 'third',
      })
    }),
  )
  const { input } = showRoute()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건 이상')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '더 보기' }))
  await screen.findByRole('alert')
  const retry = screen.getByRole('button', { name: '다시 시도' })
  retry.focus()
  await input.keyboard('{Enter}')
  expect(await screen.findByText('최근 30일 · 감사 기록 2건 이상')).toBeVisible()
  const more = screen.getByRole('button', { name: '더 보기' })
  await waitFor(() => expect(more).toHaveFocus())
})

test('더 보기 뒤 다음 쪽이 남아 있으면 더 보기 버튼에 초점을 둔다', async () => {
  let page = 0
  server.use(
    http.get(endpoint('/audit-events'), (): HttpResponse<AuditPage> => {
      page += 1
      if (page === 1) return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: 'second' })
      return HttpResponse.json<AuditPage>({
        items: [{ ...audit, id: 'b4aa07f7-3a62-40ee-99aa-5066043b4914', event: 'login' }],
        nextCursor: 'third',
      })
    }),
  )
  const { input } = showRoute()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건 이상')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '더 보기' }))
  expect(await screen.findByText('최근 30일 · 감사 기록 2건 이상')).toBeVisible()
  await waitFor(() => expect(screen.getByRole('button', { name: '더 보기' })).toHaveFocus())
})

test.each([
  { code: 'SESSION_EXPIRED', status: 401, heading: '로그인' },
  { code: 'PASSWORD_CHANGE_REQUIRED', status: 403, heading: '암호 바꾸기' },
] as const)(
  '더 보기가 세션 만료나 암호 변경 요구면 읽은 기록을 내리고 세션 흐름을 따른다',
  async ({ code, status, heading }) => {
    let ended = false
    server.use(
      http.get(endpoint('/me'), () => (ended ? contractError(code, status) : HttpResponse.json(admin))),
      http.get(endpoint('/audit-events'), (): HttpResponse<AuditPage | ContractError> => {
        if (ended) return contractError(code, status)
        return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: 'next_page' })
      }),
    )
    const { input } = showRoute()
    expect(await screen.findByText('최근 30일 · 감사 기록 1건 이상')).toBeVisible()
    ended = true
    await input.click(screen.getByRole('button', { name: '더 보기' }))
    expect(await screen.findByRole('heading', { name: heading })).toBeVisible()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByText(/연결 상태를 확인한 뒤/)).not.toBeInTheDocument()
  },
)

test('더 보기가 403이면 읽은 기록을 내리고 접근 거절 안내를 보여 준다', async () => {
  let forbidden = false
  server.use(
    http.get(endpoint('/audit-events'), (): HttpResponse<AuditPage | ContractError> => {
      if (forbidden) return contractError('FORBIDDEN', 403)
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: 'next_page' })
    }),
  )
  const { input } = showRoute()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건 이상')).toBeVisible()
  forbidden = true
  await input.click(screen.getByRole('button', { name: '더 보기' }))
  const denied = await screen.findByRole('alert')
  expect(within(denied).getByText('접근 권한이 없습니다.')).toBeVisible()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})

test('더 보기가 422면 이전 행을 내리고 첫 조회 실패 안내를 보여 주며 다시 시도는 첫 쪽부터 조회한다', async () => {
  let page = 0
  const queries: URLSearchParams[] = []
  server.use(
    http.get(endpoint('/audit-events'), ({ request }): HttpResponse<AuditPage | ContractError> => {
      const query = new URL(request.url).searchParams
      queries.push(query)
      page += 1
      if (page === 1) return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: 'next_page' })
      if (page === 2) return contractError('INVALID_PAYLOAD', 422)
      return HttpResponse.json<AuditPage>({
        items: [{ ...audit, id: 'b4aa07f7-3a62-40ee-99aa-5066043b4914', event: 'login' }],
        nextCursor: null,
      })
    }),
  )
  const { input } = showRoute()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건 이상')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '더 보기' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('불러오지 못했습니다.')
  expect(alert).toHaveTextContent('필터 값과 기간을 확인하세요.')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(screen.getByRole('status')).toHaveTextContent('최근 30일')
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  const summary = await screen.findByText('최근 30일 · 감사 기록 1건')
  expect(summary).toBeVisible()
  await waitFor(() => expect(summary).toHaveFocus())
  expect(queries.at(-1)!.has('cursor')).toBe(false)
  const table = await screen.findByRole('table', { name: '감사 기록' })
  expect(auditRow(table, loginHeader)).toBeVisible()
  expect(within(table).queryByText('서버에서 암호 재설정')).not.toBeInTheDocument()
})

test('감사 조회가 계속 암호 변경을 요구하고 /me가 정상이면 세션 확인을 한 번만 하고 실패 안내를 보여 준다', async () => {
  let meCalls = 0
  let auditCalls = 0
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      return HttpResponse.json(admin)
    }),
    http.get(endpoint('/audit-events'), () => {
      auditCalls += 1
      return contractError('PASSWORD_CHANGE_REQUIRED', 403)
    }),
  )
  const { input } = showRoute()
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('불러오지 못했습니다.')
  expect(alert).toHaveTextContent('연결 상태를 확인한 뒤 목록을 다시 불러오세요.')
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  await waitFor(() => expect(meCalls).toBeGreaterThanOrEqual(2))
  await waitFor(() => expect(auditCalls).toBe(1))
  const checkedMe = meCalls
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 300))
  })
  expect(meCalls).toBe(checkedMe)
  expect(auditCalls).toBe(1)
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(auditCalls).toBe(2))
  await waitFor(() => expect(meCalls).toBe(checkedMe + 1))
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 300))
  })
  expect(meCalls).toBe(checkedMe + 1)
  expect(auditCalls).toBe(2)
})

test('감사 조회가 401이고 /me가 503이면 반복하지 않고 서버 상태 안내를 보여 준다', async () => {
  let meCalls = 0
  let auditCalls = 0
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      return meCalls === 1 ? HttpResponse.json(admin) : contractError('UNAVAILABLE', 503)
    }),
    http.get(endpoint('/audit-events'), () => {
      auditCalls += 1
      return contractError('SESSION_EXPIRED', 401)
    }),
  )
  showRoute()
  expect(await screen.findByRole('heading', { name: '서버 상태를 확인할 수 없습니다' })).toBeVisible()
  await waitFor(() => expect(meCalls).toBeGreaterThanOrEqual(2))
  const checkedMe = meCalls
  const checkedAudit = auditCalls
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 300))
  })
  expect(meCalls).toBe(checkedMe)
  expect(auditCalls).toBe(checkedAudit)
})

test('권한이 사라지면 이전 결과와 조회 조건을 함께 내리고 접근 거절 안내를 보여 준다', async () => {
  let forbidden = false
  server.use(
    http.get(endpoint('/audit-events'), (): HttpResponse<AuditPage | ContractError> =>
      forbidden ? contractError('FORBIDDEN', 403) : HttpResponse.json<AuditPage>({ items: [audit], nextCursor: null }),
    ),
  )
  const { input } = showRoute()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건')).toBeVisible()
  expect(auditRow(screen.getByRole('table', { name: '감사 기록' }), resetHeader)).toBeVisible()
  forbidden = true
  await input.click(screen.getByRole('button', { name: '조회' }))
  const denied = await screen.findByRole('alert')
  expect(within(denied).getByText('접근 권한이 없습니다.')).toBeVisible()
  expect(screen.getByRole('heading', { name: '감사 기록', level: 1 })).toBeVisible()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '조회' })).not.toBeInTheDocument()
  expect(screen.queryByText(/감사 기록 1건/)).not.toBeInTheDocument()
})

test('관리자가 아닌 사용자는 관리자 감사 화면에서 같은 접근 거절 안내를 본다', async () => {
  server.use(http.get(endpoint('/me'), () => HttpResponse.json(member)))
  showRoute('/admin/audit', member)
  const denied = await screen.findByRole('alert')
  expect(within(denied).getByText('접근 권한이 없습니다.')).toBeVisible()
  expect(screen.queryByRole('heading', { name: '감사 기록', level: 1 })).not.toBeInTheDocument()
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
})

test('조회 오류와 재시도 후 빈 결과를 같은 영역에서 안내한다', async () => {
  let available = true
  server.use(
    http.get(endpoint('/audit-events'), ({ request }): HttpResponse<AuditPage | ContractError> => {
      if (!available) return contractError('UNAVAILABLE', 503)
      const query = new URL(request.url).searchParams
      return HttpResponse.json<AuditPage>({
        items: query.has('event') ? [] : [audit],
        nextCursor: null,
      })
    }),
  )
  const { input } = showRoute()
  const region = within(await screen.findByRole('region', { name: '감사 조회 결과' }))
  expect(await region.findByText('최근 30일 · 감사 기록 1건')).toBeVisible()
  available = false
  await chooseOption(input, '이벤트', '로그인')
  await input.click(screen.getByRole('button', { name: '조회' }))
  const alert = await region.findByRole('alert')
  expect(alert).toHaveTextContent('불러오지 못했습니다.')
  expect(alert).toHaveTextContent('연결 상태를 확인한 뒤 목록을 다시 불러오세요.')
  expect(region.queryByRole('table')).not.toBeInTheDocument()
  const summary = await region.findByText('최근 30일')
  await waitFor(() => expect(summary).toHaveFocus())

  available = true
  await input.click(region.getByRole('button', { name: '다시 시도' }))
  expect(await region.findByText('조건에 맞는 감사 기록이 없습니다.')).toBeVisible()
  expect(region.getByRole('status')).toHaveTextContent('최근 30일')
})

test('감사에서 이벤트를 골랐다가 전체로 되돌리면 요청에서 조건이 빠진다', async () => {
  const queries: URLSearchParams[] = []
  server.use(
    http.get(endpoint('/audit-events'), ({ request }) => {
      queries.push(new URL(request.url).searchParams)
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: null })
    }),
  )
  const { input } = showRoute()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건')).toBeVisible()
  await chooseOption(input, '이벤트', '로그인')
  await input.click(screen.getByRole('button', { name: '조회' }))
  await waitFor(() => expect(queries.at(-1)?.get('event')).toBe('login'))
  const countAfterEvent = queries.length
  await chooseOption(input, '이벤트', '전체')
  await input.click(screen.getByRole('button', { name: '조회' }))
  await waitFor(() => expect(queries.length).toBe(countAfterEvent + 1))
  expect(queries.at(-1)?.has('event')).toBe(false)
  expect(queries.at(-1)?.get('from')).toBeTruthy()
  expect(queries.at(-1)?.get('to')).toBeTruthy()
})

test('감사 필터 라벨을 누르면 목록을 열지 않고 선택 상자에 초점만 간다', async () => {
  const { input } = showAuditPage()
  expect(await screen.findByText('최근 30일 · 감사 기록 1건')).toBeVisible()
  const trigger = screen.getByRole('combobox', { name: '이벤트' })
  await input.click(screen.getByText('이벤트', { exact: true, selector: 'label' }))
  expect(trigger).toHaveFocus()
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
})
