import '@testing-library/jest-dom/vitest'

import { act, cleanup, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { toast } from 'sonner'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import {
  consoleRequest,
  currentCover,
  liftCover,
  login,
  logout,
  me,
  protectInput,
  resetTabUserPage,
  settleHold,
  tabUser,
} from '@/api/accounts'
import type { CategoryItem, CurrentUser, LoginResult, ProjectDetail, RoundOptions, TargetList } from '@/api/schema.gen'
import { signedInElsewhere } from '@/test/account'
import {
  caseDetailResponse,
  caseEditor,
  caseListResponse,
  caseOutput,
  endpoint,
  item,
  openEditor,
  project,
  setupCatalogServer,
  show,
  toolDetailOutput,
  toolDetailResponse,
  toolEditor,
  user,
  visibilityRefetch,
} from '@/test/catalog-page'
import { refusal } from '@/test/contract-error'
import contract from '@/test/contracts/tab-unsaved-input.json'
import { returnToTab, streams } from '@/test/event-source'
import { holdRequest } from '@/test/hold-response'
import { renderRoute } from '@/test/render-route'

const server = setupCatalogServer()
const other: CurrentUser = { ...user, id: '8cb48973-03fd-46ba-a072-37c76f67d5cb', email: 'member@example.org' }
const typed = '저장하지 않은 이름'
const saveFailed = '저장하지 못했습니다. 다시 시도하세요.'
const createFailed = '만들지 못했습니다. 다시 시도하세요.'
const noProjects = '참여한 프로젝트가 없습니다. 관리자에게 프로젝트 접근 권한을 요청하세요.'

beforeEach(() => {
  resetTabUserPage()
  toast.dismiss()
})

afterEach(() => {
  vi.useRealTimers()
})

/** 쿠키의 세션을 시험이 바꿀 수 있는 서버다. */
function useSession() {
  const cookie = {
    session: 'own' as 'own' | 'other' | 'restricted' | null,
    projects: [project],
    /** 401로 거절한 조회의 수다. */
    refused: 0,
    projectReads: 0,
    sessionReads: 0,
  }
  server.use(
    http.get(endpoint('/me'), () => {
      cookie.sessionReads += 1
      if (cookie.session === 'restricted') return refusal('PASSWORD_CHANGE_REQUIRED', 403)
      if (!cookie.session) return refusal('SESSION_EXPIRED', 401)
      return HttpResponse.json(cookie.session === 'own' ? user : other)
    }),
    http.get(endpoint('/projects'), ({ request }) => {
      cookie.projectReads += 1
      const expected = cookie.session === 'other' ? other.id : user.id
      if (cookie.session && request.headers.get('X-QA-User') === expected) return HttpResponse.json(cookie.projects)
      cookie.refused += 1
      return refusal('SESSION_EXPIRED', 401)
    }),
    http.post(endpoint('/login'), async ({ request }): Promise<Response> => {
      const { email, password } = (await request.json()) as { email: string; password: string }
      if (password !== 'right-password') return refusal('INVALID_CREDENTIALS', 401)
      cookie.session = email === user.email ? 'own' : 'other'
      const userId = cookie.session === 'own' ? user.id : other.id
      return HttpResponse.json<LoginResult>({ userId, mustChangePassword: false })
    }),
  )
  return cookie
}

type Page = ReturnType<typeof show>

const cover = () => screen.findByRole('dialog', { name: '로그인 세션이 만료되었습니다' })
const queryCover = () => screen.queryByRole('dialog', { name: '로그인 세션이 만료되었습니다' })

async function signInAgain(input: Page['input'], password = 'right-password') {
  const dialog = within(await cover())
  // user-event는 폼이 초기화된 것을 모르고 앞서 친 값에 이어 친다.
  await input.clear(dialog.getByLabelText('암호'))
  await input.type(dialog.getByLabelText('암호'), password)
  await input.click(dialog.getByRole('button', { name: '로그인' }))
}

/** 화면의 조회를 다시 보낸다. 만료되면 다시 로그인할 때까지 끝나지 않으므로 기다리지 않는다. */
function readProjects(client: Page['queryClient']) {
  act(() => void client.refetchQueries({ queryKey: ['projects'] }))
}

/** TC 이름을 고치고, 화면의 조회가 만료를 알게 한다. */
async function expireWhileTyping(cookie: ReturnType<typeof useSession>, path = `/tcs/new?project=${project.key}`) {
  const page = show(path)
  const name = await screen.findByLabelText('이름')
  await page.input.clear(name)
  await page.input.type(name, typed)
  await waitFor(() => expect(page.queryClient.isFetching()).toBe(0))
  cookie.session = null
  readProjects(page.queryClient)
  await cover()
  return { ...page, name }
}

const expectInputGone = () => {
  expect(screen.queryByDisplayValue(typed)).not.toBeInTheDocument()
  expect(document.body).not.toHaveTextContent(typed)
}

test.each([
  { code: 'INTERNAL', status: 500 },
  { code: 'UNAVAILABLE', status: 503 },
] as const)(
  '편집 중 세션 조회가 실패해도 입력을 지키고 복구 후 저장하면 TC 목록을 보인다 ($status)',
  async ({ code, status }) => {
    useSession()
    server.use(caseDetailResponse())
    const { input, queryClient } = await openEditor(caseEditor)
    const name = screen.getByLabelText('이름')
    await input.clear(name)
    await input.type(name, typed)
    server.use(http.get(endpoint('/me'), () => refusal(code, status)))
    visibilityRefetch()
    await waitFor(() => expect(queryClient.getQueryState(['console-session'])?.status).toBe('error'))
    expect(name).toBeVisible()
    expect(name).toHaveValue(typed)
    expect(queryCover()).not.toBeInTheDocument()

    // 저장 후 목록에서 상세를 열 때까지 다음 세션 응답은 오지 않는다.
    const recovery = holdRequest()
    server.use(
      http.get(endpoint('/me'), async () => {
        await recovery.waitForRelease()
        return HttpResponse.json(user)
      }),
      http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
        expect(await request.json()).toMatchObject({ name: typed })
        server.use(
          caseListResponse([{ ...item, name: typed, revision: 2 }]),
          caseDetailResponse({ ...caseOutput, name: typed, revision: 2 }),
        )
        return HttpResponse.json({ ...caseOutput, name: typed, revision: 2 })
      }),
    )
    await input.click(screen.getByRole('button', { name: '저장' }))
    await recovery.started
    const saved = await screen.findByRole('link', { name: typed })
    expect(saved).toBeVisible()
    await input.click(saved)
    const detail = await screen.findByRole('heading', { name: typed })
    expect(detail).toBeVisible()
    recovery.release()
    await waitFor(() => expect(queryClient.getQueryState(['console-session'])?.status).toBe('success'))
    expect(detail).toBeVisible()
  },
)

test('신호가 돌아와도 편집 중 세션을 읽지 못하면 쓰기를 계속 막는다', async () => {
  useSession()
  server.use(caseDetailResponse())
  const { input, queryClient } = await openEditor(caseEditor)
  const name = screen.getByLabelText('이름')
  await input.type(name, typed)
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  const unavailable = () => refusal('UNAVAILABLE', 503)
  const failures = [unavailable, unavailable, () => HttpResponse.error(), unavailable]
  server.use(http.get(endpoint('/me'), () => failures.shift()?.()))
  act(() => streams.current()?.fail())
  await input.click(await screen.findByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(queryClient.getQueryState(['console-session'])?.status).toBe('error'))
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(screen.getByText(/^서버 연결 끊김/)).toBeVisible())
  expect(save).toHaveAttribute('aria-disabled', 'true')
  await input.click(save)
  expect(screen.getByText(/^서버 연결 끊김/)).toHaveFocus()

  await input.clear(name)
  await input.type(name, caseOutput.name)
  for (const count of [2, 3, 4]) {
    await input.click(screen.getByRole('button', { name: '다시 시도' }))
    await waitFor(() => expect(queryClient.getQueryState(['console-session'])?.errorUpdateCount).toBe(count))
    expect(name).toBeVisible()
    expect(save).toHaveAttribute('aria-disabled', 'true')
  }
  await input.type(name, typed)
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled', 'true'))
  expect(name).toHaveValue(caseOutput.name + typed)
})

test('덮은 동안 이동을 시도해도 로그인할 수 있고 돌아온 뒤에야 떠날지 묻는다', async () => {
  const cookie = useSession()
  const { input, router, name } = await expireWhileTyping(cookie)
  const leave = () =>
    act(async () => {
      void router.navigate({ to: '/account' })
      // 이동 자체는 확인을 기다리므로 차단 판단까지만 기다린다.
      await Promise.resolve()
    })
  await leave()
  expect(screen.getByRole('button', { name: '로그인' })).toBeVisible()
  await signInAgain(input)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(name).toHaveValue(typed)
  await leave()
  await input.click(await screen.findByRole('button', { name: '머무르기' }))
  expect(name).toHaveValue(typed)
  expect(name).toBeVisible()
})

test('떠나기를 묻던 중 만료되면 이동을 취소하고 다시 로그인한 뒤 새로 이동할 수 있다', async () => {
  const cookie = useSession()
  const { input, router, queryClient } = show(`/tcs/new?project=${project.key}`)
  const name = await screen.findByLabelText('이름')
  await input.type(name, typed)
  const leave = () => act(() => void router.navigate({ to: '/tcs', search: { project: project.key } }))
  leave()
  await screen.findByRole('button', { name: '떠나기' })
  cookie.session = null
  readProjects(queryClient)
  const dialog = await cover()
  leave()
  await signInAgain(input)
  await waitFor(() => expect(dialog).not.toBeInTheDocument())
  expect(screen.queryByRole('button', { name: '떠나기' })).not.toBeInTheDocument()
  expect(name).toHaveValue(typed)
  leave()
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('입력이 있으면 만료돼도 화면을 두고 덮으며, 같은 계정으로 로그인하면 이어 쓴다', async () => {
  const cookie = useSession()
  const { input, name, router } = await expireWhileTyping(cookie)
  const dialog = within(await cover())
  expect(dialog.getByLabelText('이메일')).toHaveValue(user.email)
  expect(dialog.getByLabelText('이메일')).toHaveAttribute('readonly')
  expect(dialog.getByLabelText('암호')).toHaveFocus()
  expect(name).toHaveValue(typed)

  await input.keyboard('{Escape}')
  expect(queryCover()).toBeVisible()
  await signInAgain(input, 'wrong-password')
  expect(await dialog.findByText('이메일 또는 암호가 올바르지 않습니다.')).toBeVisible()

  await signInAgain(input)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(name).toHaveValue(typed)
  await waitFor(() => expect(name).toHaveFocus())
  expect(router.state.location.pathname).toBe('/tcs/new')
})

test('덮은 동안 조회와 실시간 연결을 보내지 않고, 다시 로그인하면 잇는다', async () => {
  const cookie = useSession()
  const { input, queryClient } = await expireWhileTyping(cookie)
  await waitFor(() => expect(streams.current()).toBeUndefined())
  const reads = cookie.projectReads
  const opened = streams.all.length
  expect(cookie.refused).toBe(1)

  readProjects(queryClient)
  await signInAgain(input, 'wrong-password')
  await within(await cover()).findByText('이메일 또는 암호가 올바르지 않습니다.')
  expect(cookie.projectReads).toBe(reads)
  expect(streams.all).toHaveLength(opened)

  await signInAgain(input)
  await waitFor(() => expect(cookie.projectReads).toBeGreaterThan(reads))
  await waitFor(() => expect(streams.current()?.opened).toBe(true))
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  expect(cookie.refused).toBe(1)
})

test.each([
  {
    label: 'TC 만들기',
    open: () => show(`/tcs/new?project=${project.key}`),
    field: '이름',
    button: '만들기',
    method: 'post',
    path: caseEditor.listPath,
    notice: createFailed,
  },
  {
    label: 'TC 편집',
    open: () => openEditor(caseEditor),
    field: '이름',
    button: '저장',
    method: 'put',
    path: caseEditor.detailPath,
    notice: saveFailed,
  },
  {
    label: 'Tool 편집',
    open: () => openEditor(toolEditor),
    field: '이름',
    button: '저장',
    method: 'put',
    path: toolEditor.detailPath,
    notice: saveFailed,
  },
] as const)('$label · 저장하다 만료를 알면 로그인한 뒤 알리고 다시 보내지 않는다', async (form) => {
  const cookie = useSession()
  const keys: (string | null)[] = []
  server.use(
    toolDetailResponse(),
    caseDetailResponse(),
    http[form.method](endpoint(form.path), ({ request }) => {
      keys.push(request.headers.get('Idempotency-Key'))
      if (!cookie.session) return refusal('SESSION_EXPIRED', 401)
      return form.label === 'Tool 편집' ? HttpResponse.json(toolDetailOutput) : HttpResponse.json(caseOutput)
    }),
  )
  const { input, router } = await form.open()
  await input.type(await screen.findByLabelText(form.field), typed)
  if (form.label === 'TC 만들기') {
    await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
    await input.type(screen.getByLabelText('제목'), '첫 단계')
  }
  cookie.session = null
  await waitFor(() => expect(screen.getByRole('button', { name: form.button })).not.toHaveAttribute('aria-disabled'))
  await input.click(screen.getByRole('button', { name: form.button }))

  await signInAgain(input)
  expect(await screen.findByText(form.notice)).toBeVisible()
  expect(screen.queryByText('로그인 세션이 만료되었습니다.')).not.toBeInTheDocument()
  expect(keys).toHaveLength(1)

  await waitFor(() => expect(screen.getByRole('button', { name: form.button })).not.toHaveAttribute('aria-disabled'))
  await input.click(screen.getByRole('button', { name: form.button }))
  await waitFor(() => expect(router.state.location.pathname).not.toMatch(/new|edit/))
  await waitFor(() => expect(screen.queryByText(form.notice)).not.toBeInTheDocument())
  expect(keys).toHaveLength(2)
  expect(keys[1]).toBe(keys[0])
  if (form.label === 'TC 만들기') expect(keys[0]).not.toBeNull()
})

test('결과를 모르는 회차 만들기를 다시 보내다 만료되면 로그인한 뒤에도 같은 요청 키로 다시 보낸다', async () => {
  const cookie = useSession()
  const keys: (string | null)[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/round-options`), () =>
      HttpResponse.json<RoundOptions>({
        categories: [],
        canWriteRounds: true,
        accountTargets: [],
        assigneeCandidates: [{ userId: user.id, email: user.email }],
        cases: [],
        defaultsRevision: 1,
        sutUrls: { web: 'https://example.org' },
      }),
    ),
    http.post(endpoint(`/projects/${project.id}/rounds`), ({ request }) => {
      keys.push(request.headers.get('Idempotency-Key'))
      return cookie.session ? HttpResponse.error() : refusal('SESSION_EXPIRED', 401)
    }),
  )
  const { input } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
  await input.click(screen.getByRole('button', { name: '회차 만들기' }))
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  cookie.session = null
  await input.click(retry)

  await signInAgain(input)
  await waitFor(() => expect(streams.current()?.opened).toBe(true))
  await input.click(await screen.findByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(keys).toHaveLength(3))
  expect(new Set(keys).size).toBe(1)
})

test('다른 계정으로 로그인을 누르면 입력과 읽어 둔 값을 버리고 로그인 화면을 연다', async () => {
  const cookie = useSession()
  const { input, queryClient, router } = await expireWhileTyping(cookie)
  await input.click(screen.getByRole('button', { name: '다른 계정으로 로그인' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(queryCover()).not.toBeInTheDocument()
  expectInputGone()
  expect(document.body).not.toHaveTextContent(user.email)
  expect(queryClient.getQueryCache().findAll({ predicate: ({ queryKey }) => queryKey.includes(user.id) })).toEqual([])
  expect(router.state.location.pathname).toBe('/tcs/new')

  await input.type(screen.getByLabelText('이메일'), other.email)
  await input.type(screen.getByLabelText('암호'), 'right-password')
  await input.click(screen.getByRole('button', { name: '로그인' }))
  expect(await screen.findByLabelText('이름')).toHaveValue('')
  expect(tabUser()).toBe(other.id)
})

test('편집 중 다른 탭에서 같은 계정이 로그인하면 세션만 한 번 다시 읽고 입력을 유지한다', async () => {
  const cookie = useSession()
  const { input, queryClient } = show(`/tcs/new?project=${project.key}`)
  const name = await screen.findByLabelText('이름')
  await input.type(name, typed)
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  const before = { ...cookie }
  signedInElsewhere(user.id)
  await waitFor(() => expect(cookie.sessionReads).toBe(before.sessionReads + 1))
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  expect(cookie.projectReads).toBe(before.projectReads)
  expect(name).toHaveFocus()
  expect(name).toHaveValue(typed)
})

test('다른 계정의 로그인 알림을 받으면 세션 응답 전에 입력을 지우고 조회가 실패해도 되살리지 않는다', async () => {
  useSession()
  const { input, queryClient } = show(`/tcs/new?project=${project.key}`)
  await input.type(await screen.findByLabelText('이름'), typed)
  const response = holdRequest()
  server.use(
    http.get(endpoint('/me'), async () => {
      await response.waitForRelease()
      return refusal('UNAVAILABLE', 503)
    }),
  )
  signedInElsewhere(other.id)
  await screen.findByRole('heading', { name: '로그인' })
  expectInputGone()
  await response.started
  response.release()
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  expect(screen.getByRole('heading', { name: '로그인' })).toBeVisible()
  expectInputGone()
  expect(tabUser()).toBe(user.id)
})

test('다른 탭에서 같은 계정이 로그인하면 덮은 화면을 걷는다', async () => {
  const cookie = useSession()
  const { name } = await expireWhileTyping(cookie)
  cookie.session = 'own'
  signedInElsewhere(user.id)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(name).toBeInTheDocument()
  expect(name).toHaveValue(typed)
  expect(tabUser()).toBe(user.id)
})

test.each([
  { when: '덮은 뒤', before: false },
  { when: '만료를 알기 전에', before: true },
])('$when 다른 탭에서 다른 계정이 로그인하면 입력을 버리고 로그인 화면만 보인다', async ({ before }) => {
  const cookie = useSession()
  server.use(caseDetailResponse())
  let page: Page
  if (before) {
    const editor = await openEditor(caseEditor)
    page = editor
    expect(document.title).toBe(`${caseEditor.heading} | qarness`)
    const name = screen.getByLabelText('이름')
    await page.input.clear(name)
    await page.input.type(name, typed)
    cookie.session = 'other'
    readProjects(page.queryClient)
  } else {
    page = await expireWhileTyping(cookie, caseEditor.path)
    expect(document.title).toBe('로그인 세션이 만료되었습니다 | qarness')
    cookie.session = 'other'
    signedInElsewhere(other.id)
  }
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(document.title).toBe('로그인 | qarness')
  expect(queryCover()).not.toBeInTheDocument()
  expectInputGone()
  expect(document.body).not.toHaveTextContent(user.email)
  expect(document.body).not.toHaveTextContent(other.email)
  await waitFor(() =>
    expect(
      page.queryClient.getQueryCache().findAll({ predicate: ({ queryKey }) => queryKey.includes(user.id) }),
    ).toEqual([]),
  )
  expect(tabUser()).toBeNull()
})

test.each([
  { account: '다른 계정', id: other.id, heading: '로그인' },
  { account: '같은 계정', id: user.id, heading: '암호 변경' },
])('다른 탭에서 $account 임시 암호로 로그인하면 입력을 버리고 $heading 화면을 유지한다', async ({ id, heading }) => {
  const cookie = useSession()
  const { input, queryClient } = show(`/tcs/new?project=${project.key}`)
  await input.type(await screen.findByLabelText('이름'), typed)
  const before = cookie.sessionReads
  cookie.session = 'restricted'
  signedInElsewhere(id)
  await waitFor(() => expect(cookie.sessionReads).toBeGreaterThan(before))
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  expect(await screen.findByRole('heading', { name: heading })).toBeVisible()
  expectInputGone()
  await act(() => queryClient.refetchQueries({ queryKey: ['console-session'] }))
  expect(screen.getByRole('heading', { name: heading })).toBeVisible()
  expect(tabUser()).toBe(user.id)
})

test('다시 로그인한 세션이 암호를 바꿔야 하면 입력을 버리고 암호 변경 화면을 보인다', async () => {
  const cookie = useSession()
  const { input } = await expireWhileTyping(cookie)
  server.use(
    http.post(endpoint('/login'), () => {
      cookie.session = 'restricted'
      return HttpResponse.json<LoginResult>({ userId: user.id, mustChangePassword: true })
    }),
  )
  await signInAgain(input)
  expect(await screen.findByLabelText('새 암호')).toBeVisible()
  expect(queryCover()).not.toBeInTheDocument()
  expectInputGone()
})

test('다시 로그인한 계정이 프로젝트에 접근할 수 없으면 입력을 버리고 거절을 보인다', async () => {
  const cookie = useSession()
  server.use(
    http.get(endpoint(caseEditor.detailPath), () => (cookie.projects.length ? undefined : refusal('NOT_FOUND', 404))),
    caseDetailResponse(),
  )
  const { input, queryClient } = await openEditor(caseEditor)
  const name = await screen.findByLabelText('이름')
  await input.clear(name)
  await input.type(name, typed)
  cookie.session = null
  cookie.projects = []
  readProjects(queryClient)
  await signInAgain(input)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  await waitFor(expectInputGone)
  expect(document.body).not.toHaveTextContent(item.name)
  expect(await within(screen.getByRole('main')).findByText(noProjects)).toBeVisible()
})

test('로그인 한도를 넘으면 덮은 화면에서 남은 초를 보인다', async () => {
  const cookie = useSession()
  const { input, name } = await expireWhileTyping(cookie)
  server.use(http.post(endpoint('/login'), () => refusal('RATE_LIMITED', 429, { 'Retry-After': '30' })))
  await signInAgain(input)
  const dialog = within(await cover())
  expect(await dialog.findByText('로그인 시도가 너무 많습니다.')).toBeVisible()
  expect(dialog.getByText('30초 뒤에 다시 로그인하세요.')).toBeVisible()
  expect(dialog.getByRole('button', { name: '다시 로그인' })).toBeDisabled()
  expect(name).toHaveValue(typed)
})

test('입력이 없으면 만료된 뒤 바로 로그인 화면으로 간다', async () => {
  const cookie = useSession()
  const { queryClient } = show(`/tcs/new?project=${project.key}`)
  await screen.findByLabelText('이름')
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  cookie.session = null
  readProjects(queryClient)
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(queryCover()).not.toBeInTheDocument()
})

const signInHeading = () => screen.findByRole('heading', { name: '로그인' })
/** 화면을 덮었으면 다른 계정으로 바꾼 뒤, 로그인 화면에서 다른 계정으로 로그인한다. */
async function signInAsOther(input: Page['input']) {
  await signInHeading()
  await input.type(screen.getByLabelText('이메일'), other.email)
  await input.type(screen.getByLabelText('암호'), 'right-password')
  await input.click(screen.getByRole('button', { name: '로그인' }))
}

/** 답을 붙잡은 로그인이다. 놓으면 쿠키는 처음 계정의 세션이 된다. */
function holdOwnLogin(cookie: ReturnType<typeof useSession>) {
  const held = holdRequest()
  server.use(
    http.post(
      endpoint('/login'),
      async () => {
        await held.waitForRelease()
        cookie.session = 'own'
        return HttpResponse.json<LoginResult>({ userId: user.id, mustChangePassword: false })
      },
      { once: true },
    ),
  )
  return held
}

test('재로그인의 답을 기다리는 동안 다른 계정으로 바꾸지 못하고, 답이 오면 이어 쓴다', async () => {
  const cookie = useSession()
  const { input, name } = await expireWhileTyping(cookie)
  const late = holdOwnLogin(cookie)
  await signInAgain(input)
  await late.started
  const change = screen.getByRole('button', { name: '다른 계정으로 로그인' })
  expect(change).toBeDisabled()
  await input.click(change)
  expect(queryCover()).toBeVisible()

  late.release()
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(name).toHaveValue(typed)
  expect(tabUser()).toBe(user.id)
})

test('늦게 온 재로그인 응답을 버린 탭도 세션을 다시 읽고 계정이 달라졌으면 화면을 닫는다', async ({
  onTestFinished,
}) => {
  const cookie = useSession()
  const { input } = await expireWhileTyping(cookie)
  const late = holdOwnLogin(cookie)
  await signInAgain(input)
  await late.started
  cookie.session = 'other'
  signedInElsewhere(other.id)
  await signInAsOther(input)
  const name = await screen.findByLabelText('이름')
  await input.type(name, '다른 계정의 도구')

  const notice = vi.spyOn(BroadcastChannel.prototype, 'postMessage')
  onTestFinished(() => notice.mockRestore())
  const reads = cookie.sessionReads
  late.release()
  await signInHeading()
  await waitFor(() => expect(cookie.sessionReads).toBe(reads + 1))
  expect(tabUser()).toBe(other.id)
  expect(notice).toHaveBeenCalledWith(user.id)
  expect(name).not.toBeInTheDocument()
  expect(document.body).not.toHaveTextContent(user.email)
})

function useProjectEditor() {
  const cookie = useSession()
  const target = { name: 'web', url: 'https://example.org', kind: 'none', testAccountRef: null } as const
  const targets: TargetList = { version: 1, targets: [target] }
  server.use(
    http.get(endpoint('/me'), (): Response =>
      cookie.session
        ? HttpResponse.json<CurrentUser>({
            ...(cookie.session === 'own' ? user : other),
            role: 'admin',
            isAdmin: true,
            allProjectsAccess: true,
            adminCounts: { activeAdminCount: 2 },
          })
        : refusal('SESSION_EXPIRED', 401),
    ),
    http.get(endpoint('/permissions'), () => HttpResponse.json([])),
    http.get(endpoint('/users'), () => HttpResponse.json([])),
    http.get(endpoint(`/projects/${project.id}`), () =>
      HttpResponse.json<ProjectDetail>({
        ...project,
        accounts: [],
        defaultSutUrls: { web: target.url },
        sutTargets: targets,
      }),
    ),
  )
  return { cookie, targets, ...show(`/admin/projects/${project.id}`) }
}

test('다시 로그인해 프로젝트를 읽고 카드만 실패하면 덮개를 걷고 카드마다 알린다', async () => {
  const { cookie, input, queryClient } = useProjectEditor()
  const name = await screen.findByLabelText('프로젝트 이름')
  await input.type(name, typed)
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  cookie.session = null
  readProjects(queryClient)
  const dialog = await cover()
  server.use(
    http.get(endpoint('/permissions'), () => refusal('UNAVAILABLE', 503)),
    http.get(endpoint(`/projects/${project.id}/tc-categories`), () => refusal('UNAVAILABLE', 503)),
  )
  await signInAgain(input)
  await waitFor(() => expect(dialog).not.toBeInTheDocument())
  expect(name).toHaveValue(project.name + typed)
  expect(await screen.findByText('접근 가능한 사용자를 불러오지 못했습니다.')).toBeVisible()
  expect(await screen.findByText('분류를 불러오지 못했습니다.')).toBeVisible()

  await waitFor(() => expect(streams.current()?.opened).toBe(true))
  server.use(http.get(endpoint(`/projects/${project.id}/tc-categories`), () => HttpResponse.error()))
  const opened = streams.all.length
  returnToTab()
  await waitFor(() => expect(streams.all[opened]?.closed).toBe(true))
  expect(await screen.findByText(/^서버 연결 끊김/)).toBeVisible()
  expect(screen.queryByText('접근 가능한 사용자를 불러오지 못했습니다.')).not.toBeInTheDocument()
  expect(screen.queryByText('분류를 불러오지 못했습니다.')).not.toBeInTheDocument()
  expect(screen.getByText('아직 분류가 없습니다.')).toBeVisible()
})

test('두 저장이 함께 만료되면 다시 저장한 폼의 실패 안내만 닫는다', async () => {
  const { cookie, targets, input, queryClient } = useProjectEditor()
  const path = `/projects/${project.id}`
  const held = holdRequest()
  server.use(
    http.post(endpoint(path), async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      await held.waitForRelease()
      return refusal('SESSION_EXPIRED', 401)
    }),
    http.post(endpoint(path + '/sut-targets'), ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      if (!cookie.session) return refusal('SESSION_EXPIRED', 401)
      targets.version += 1
      targets.targets[0]!.name = 'web2'
      return HttpResponse.json(targets)
    }),
  )
  await input.type(await screen.findByLabelText('프로젝트 이름'), typed)
  await input.type(screen.getByLabelText('대상 이름'), '2')
  await input.click(screen.getByRole('button', { name: '프로젝트 이름 저장' }))
  await held.started
  cookie.session = null
  await input.click(screen.getByRole('button', { name: '목록 저장' }))
  await cover()
  held.release()
  await waitFor(() => expect(queryClient.isMutating()).toBe(0))
  await signInAgain(input)
  await waitFor(() => expect(screen.getAllByText(saveFailed)).toHaveLength(2))
  await input.click(screen.getByRole('button', { name: '목록 저장' }))
  expect(await screen.findByText('테스트 대상 목록을 저장했습니다.')).toBeVisible()
  await waitFor(() => expect(screen.getAllByText(saveFailed)).toHaveLength(1))
})

test.each([
  { button: '프로젝트 이름 저장', path: '' },
  { button: '목록 저장', path: '/sut-targets' },
])('입력을 바꾸지 않고 $button 중 만료되면 바로 로그인 화면을 연다', async ({ button, path }) => {
  const { cookie, input } = useProjectEditor()
  server.use(
    http.post(endpoint(`/projects/${project.id}${path}`), ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      cookie.session = null
      return refusal('SESSION_EXPIRED', 401)
    }),
  )
  await input.click(await screen.findByRole('button', { name: button }))
  expect(await signInHeading()).toBeVisible()
})

test('다시 로그인하고 분류를 추가하면 저장 실패 안내를 닫고 추가 안내를 남긴다', async () => {
  const { cookie, input } = useProjectEditor()
  const added: CategoryItem = { id: item.id, name: '배송', tcCount: 0 }
  server.use(
    http.post(endpoint(`/projects/${project.id}/tc-categories`), ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      if (!cookie.session) return refusal('SESSION_EXPIRED', 401)
      server.use(http.get(endpoint(`/projects/${project.id}/tc-categories`), () => HttpResponse.json([added])))
      return HttpResponse.json(added, { status: 201 })
    }),
  )
  await input.click(await screen.findByRole('button', { name: '분류 추가' }))
  await input.type(screen.getByLabelText('새 분류 이름'), added.name)
  cookie.session = null
  await input.click(screen.getByRole('button', { name: '저장' }))
  await signInAgain(input)
  expect(await screen.findByText(saveFailed)).toBeVisible()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(screen.queryByText(saveFailed)).not.toBeInTheDocument())
  expect(screen.getByText('‘배송’을 추가했습니다.')).toBeVisible()
})

test.each(['같은 계정', '다른 계정'])(
  '덮은 동안 테스트 대상 목록이 저장되면 같은 계정에만 성공을 알린다 · %s',
  async (account) => {
    const { cookie, targets, input, queryClient } = useProjectEditor()
    const saving = holdRequest()
    const message = '테스트 대상 목록을 저장했습니다.'
    server.use(
      http.post(endpoint(`/projects/${project.id}/sut-targets`), async ({ request }) => {
        expect(request.headers.get('X-QA-User')).toBe(user.id)
        await saving.waitForRelease()
        targets.version += 1
        targets.targets[0]!.name = 'web2'
        return HttpResponse.json(targets)
      }),
    )
    await input.type(await screen.findByLabelText('대상 이름'), '2')
    await input.click(screen.getByRole('button', { name: '목록 저장' }))
    await saving.started
    cookie.session = null
    readProjects(queryClient)
    await cover()
    saving.release()
    await waitFor(() => expect(queryClient.isMutating()).toBe(0))
    expect(screen.queryByText(message)).not.toBeInTheDocument()
    if (account === '다른 계정') {
      await input.click(screen.getByRole('button', { name: '다른 계정으로 로그인' }))
      await signInAsOther(input)
      await screen.findByLabelText('대상 이름')
      expect(screen.queryByText(message)).not.toBeInTheDocument()
      return
    }
    await signInAgain(input)
    await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
    expect(await screen.findByText(message)).toBeVisible()
  },
)

/** 관리자가 테스트 대상까지 넣어 프로젝트를 만들고, 답을 받기 전에 만료된다. */
async function expireWhileCreatingProject(
  cookie: ReturnType<typeof useSession>,
  answer: () => Response = () => HttpResponse.json(project, { status: 201 }),
) {
  const created = holdRequest()
  const writes: string[] = []
  const admin = { role: 'admin', isAdmin: true, allProjectsAccess: true, adminCounts: { activeAdminCount: 2 } } as const
  const writer = (request: Request) => (request.headers.get('X-QA-User') === user.id ? '처음 계정' : '다른 계정')
  server.use(
    http.get(endpoint('/me'), (): Response =>
      cookie.session
        ? HttpResponse.json<CurrentUser>({ ...(cookie.session === 'own' ? user : other), ...admin })
        : refusal('SESSION_EXPIRED', 401),
    ),
    http.get(endpoint('/admin/projects'), () => HttpResponse.json([])),
    http.post(endpoint('/projects'), async ({ request }) => {
      writes.push(`만들기 ${writer(request)}`)
      await created.waitForRelease()
      return answer()
    }),
    http.post(endpoint(`/projects/${project.id}/sut-targets`), ({ request }) => {
      writes.push(`대상 ${writer(request)}`)
      return HttpResponse.json({ version: 1, targets: [] })
    }),
  )
  const page = show('/admin/projects/new')
  await page.input.type(await screen.findByLabelText('이름'), typed)
  await page.input.type(screen.getByLabelText('TC 번호 앞글자'), 'QA')
  await page.input.type(screen.getByLabelText('SUT 주소'), 'https://example.org')
  await page.input.click(screen.getByRole('button', { name: '만들기' }))
  await created.started
  cookie.session = null
  readProjects(page.queryClient)
  return {
    ...page,
    writes,
    finish: () =>
      act(async () => {
        created.release()
        await new Promise((resolve) => setTimeout(resolve, 50))
      }),
  }
}

test('프로젝트를 만드는 중 계정이 바뀌면 테스트 대상을 이어 저장하거나 화면을 옮기지 않는다', async () => {
  const cookie = useSession()
  const { input, router, writes, finish } = await expireWhileCreatingProject(cookie)
  await waitFor(() => expect(tabUser()).toBeNull())
  const change = screen.queryByRole('button', { name: '다른 계정으로 로그인' })
  if (change) await input.click(change)
  await signInAsOther(input)
  await screen.findByLabelText('SUT 주소')

  await finish()
  expect(writes).toEqual(['만들기 처음 계정'])
  expect(router.state.location.pathname).toBe('/admin/projects/new')
})

test('이전 계정의 늦은 만들기 응답은 다른 계정이 보내지 못한 쓰기의 알림을 바꾸지 않는다', async () => {
  const cookie = useSession()
  const { input, writes, finish } = await expireWhileCreatingProject(cookie)
  await cover()
  await input.click(screen.getByRole('button', { name: '다른 계정으로 로그인' }))
  await signInAsOther(input)
  server.use(
    http.post(endpoint('/projects'), () => {
      writes.push('만들기 거절')
      return refusal('SESSION_EXPIRED', 401)
    }),
  )
  await input.type(await screen.findByLabelText('이름'), typed)
  await input.type(screen.getByLabelText('TC 번호 앞글자'), 'QB')
  cookie.session = null
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await cover()
  await finish()
  expect(writes).toEqual(['만들기 처음 계정', '만들기 거절'])

  await signInAgain(input)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(await screen.findByText(createFailed)).toBeVisible()
  expect(screen.queryByText(saveFailed)).not.toBeInTheDocument()
  expect(tabUser()).toBe(other.id)
})

test('덮은 뒤 만들기 요청이 거절되면 같은 계정으로 다시 로그인할 때 입력과 실패 안내를 보인다', async () => {
  const cookie = useSession()
  const { input, writes, finish } = await expireWhileCreatingProject(cookie, () => refusal('FORBIDDEN', 403))
  await cover()
  await finish()
  await signInAgain(input)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(await screen.findByText(createFailed)).toBeVisible()
  expect(screen.queryByText('이 화면에 접근할 권한이 없습니다.')).not.toBeInTheDocument()
  expect(screen.getByLabelText('이름')).toHaveValue(typed)
  expect(writes).toEqual(['만들기 처음 계정'])
})

test('다시 로그인한 뒤 프로젝트가 만들어지면 테스트 대상 저장이 실패해도 생성 실패 안내를 닫는다', async () => {
  const cookie = useSession()
  const { input, finish } = await expireWhileCreatingProject(cookie, () => refusal('SESSION_EXPIRED', 401))
  await cover()
  await finish()
  await signInAgain(input)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(await screen.findByText(createFailed)).toBeVisible()

  server.use(
    http.post(endpoint('/projects'), () => HttpResponse.json(project, { status: 201 })),
    http.post(endpoint(`/projects/${project.id}/sut-targets`), () => refusal('UNAVAILABLE', 503)),
  )
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByRole('button', { name: '테스트 대상 저장' })).toBeEnabled()
  await waitFor(() => expect(screen.queryByText(createFailed)).not.toBeInTheDocument())
})

test('이전 계정의 쓰기가 늦게 거절돼도 다른 계정의 세션을 다시 읽지 않는다', async () => {
  const cookie = useSession()
  const { input, queryClient, finish } = await expireWhileCreatingProject(cookie, () => refusal('FORBIDDEN', 403))
  await cover()
  await input.click(screen.getByRole('button', { name: '다른 계정으로 로그인' }))
  await signInAsOther(input)
  await input.type(await screen.findByLabelText('이름'), typed)
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  server.use(http.get(endpoint('/me'), () => refusal('UNAVAILABLE', 503)))
  await finish()
  expect(screen.getByLabelText('이름')).toHaveValue(typed)
})

test('덮은 동안 프로젝트가 만들어지면 다시 로그인한 뒤 테스트 대상만 저장하게 한다', async () => {
  const cookie = useSession()
  const { input, router, writes, finish } = await expireWhileCreatingProject(cookie)
  await cover()
  await finish()
  expect(writes).toEqual(['만들기 처음 계정'])

  await signInAgain(input)
  expect(await screen.findByText(saveFailed)).toBeVisible()
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(screen.getByLabelText('SUT 주소')).toHaveValue('https://example.org')
  await input.click(screen.getByRole('button', { name: '테스트 대상 저장' }))
  await waitFor(() => expect(router.state.location.pathname).toBe(`/admin/projects/${project.id}`))
  expect(writes).toEqual(['만들기 처음 계정', '대상 처음 계정'])
})

test.each([
  { when: '세션을 읽는', path: '/me' },
  { when: '권한을 확인하는', path: '/admin/projects' },
])('다시 로그인해 $when 동안 프로젝트가 만들어져도 덮개를 걷은 뒤 테스트 대상만 저장하게 한다', async ({ path }) => {
  const cookie = useSession()
  const { input, router, writes, finish } = await expireWhileCreatingProject(cookie)
  await cover()
  const reading = holdRequest()
  server.use(
    http.get(endpoint(path), async () => {
      await reading.waitForRelease()
      return undefined
    }),
  )
  await signInAgain(input)
  await reading.started
  await finish()
  expect(queryCover()).toBeVisible()
  expect(writes).toEqual(['만들기 처음 계정'])

  reading.release()
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(await screen.findByText(saveFailed)).toBeVisible()
  expect(screen.getByText(/프로젝트를 만들었습니다. 테스트 대상만 다시 저장할 수 있습니다./)).toBeVisible()
  expect(writes).toEqual(['만들기 처음 계정'])
  expect(screen.getByLabelText('SUT 주소')).toHaveValue('https://example.org')
  await input.click(screen.getByRole('button', { name: '테스트 대상 저장' }))
  await waitFor(() => expect(router.state.location.pathname).toBe(`/admin/projects/${project.id}`))
  expect(writes).toEqual(['만들기 처음 계정', '대상 처음 계정'])
})

test('로그아웃하는 사이 조회가 먼저 만료로 거절돼도 입력을 버린다', async () => {
  const cookie = useSession()
  const loggedOut = holdRequest()
  server.use(
    http.delete(endpoint('/session'), async () => {
      cookie.session = null
      await loggedOut.waitForRelease()
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input, queryClient } = show(`/tcs/new?project=${project.key}`)
  await input.type(await screen.findByLabelText('이름'), typed)
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  await input.click(screen.getByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '로그아웃' }))
  await loggedOut.started
  readProjects(queryClient)
  await waitFor(() => expect(cookie.refused).toBe(1))
  expect(queryCover()).not.toBeInTheDocument()
  loggedOut.release()

  await signInHeading()
  expect(queryCover()).not.toBeInTheDocument()
  expectInputGone()
  cookie.session = 'own'
  const reads = cookie.sessionReads
  signedInElsewhere(user.id)
  await waitFor(() => expect(cookie.sessionReads).toBeGreaterThan(reads))
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  expectInputGone()
  expect(tabUser()).toBeNull()
})

test('로그아웃하는 사이 만료됐는데 로그아웃이 실패하면 입력을 지키고 화면을 덮는다', async () => {
  const cookie = useSession()
  const loggedOut = holdRequest()
  server.use(
    http.delete(endpoint('/session'), async () => {
      await loggedOut.waitForRelease()
      return refusal('UNAVAILABLE', 503)
    }),
  )
  const { input, queryClient } = show(`/tcs/new?project=${project.key}`)
  const name = await screen.findByLabelText('이름')
  await input.type(name, typed)
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  await input.click(screen.getByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '로그아웃' }))
  await loggedOut.started
  cookie.session = null
  readProjects(queryClient)
  await waitFor(() => expect(cookie.refused).toBe(1))
  loggedOut.release()
  await cover()
  expect(name).toHaveValue(typed)
})

test('다시 로그인하면 지금 권한을 확인할 때까지 화면을 덮어 둔다', async () => {
  const cookie = useSession()
  const { input } = await expireWhileTyping(cookie)
  const access = holdRequest()
  server.use(
    http.get(endpoint('/projects'), async () => {
      await access.waitForRelease()
      return HttpResponse.json([])
    }),
  )
  await signInAgain(input)
  await access.started
  await act(() => new Promise((resolve) => setTimeout(resolve, 50)))
  expect(queryCover()).toBeVisible()

  access.release()
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expectInputGone()
  expect(within(screen.getByRole('main')).getByText(noProjects)).toBeVisible()
})

test('덮기 전에 보낸 조회가 로그인한 뒤에 성공해도 지금 권한을 확인한 것으로 보지 않는다', async () => {
  const cookie = useSession()
  const { input, queryClient } = show(`/tcs/new?project=${project.key}`)
  await input.type(await screen.findByLabelText('이름'), typed)
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  const before = holdRequest()
  const after = holdRequest()
  let reads = 0
  server.use(
    http.get(endpoint('/projects'), async () => {
      reads += 1
      const first = reads === 1
      await (first ? before : after).waitForRelease()
      return HttpResponse.json(first ? [project] : [])
    }),
    http.get(endpoint('/projects/:projectId/tc-categories'), () =>
      cookie.session ? undefined : refusal('SESSION_EXPIRED', 401),
    ),
  )
  readProjects(queryClient)
  await before.started
  cookie.session = null
  act(() => void queryClient.refetchQueries({ queryKey: ['tc-categories'] }))
  await signInAgain(input)
  // 로그인한 계정의 세션을 읽어 권한 확인을 시작한 뒤에 답한다.
  await waitFor(() => expect(screen.getByRole('button', { name: '로그인' })).toHaveAttribute('aria-disabled', 'true'))
  await waitFor(() => expect(queryClient.isFetching({ queryKey: ['console-session'] })).toBe(0))
  await act(async () => {
    before.release()
    await new Promise((resolve) => setTimeout(resolve, 100))
  })
  expect(queryCover()).toBeVisible()

  after.release()
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expectInputGone()
  expect(reads).toBe(2)
})

test.each([
  { read: '세션', path: '/me' },
  { read: '권한', path: '/projects' },
])('다시 로그인한 뒤 $read 조회가 실패하면 덮은 채로 다시 시도하고 입력을 지킨다', async ({ path }) => {
  const cookie = useSession()
  const { input, name } = await expireWhileTyping(cookie)
  let failing = true
  server.use(http.get(endpoint(path), () => (failing ? refusal('UNAVAILABLE', 503) : undefined)))
  await signInAgain(input)
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  const dialog = screen.getByRole('dialog', { name: '서버 상태를 확인할 수 없습니다' })
  expect(dialog).toContainElement(retry)
  expect(retry).toHaveFocus()
  expect(name).toBeInTheDocument()

  failing = false
  await input.click(retry)
  await waitFor(() => expect(dialog).not.toBeInTheDocument())
  expect(name).toBeInTheDocument()
  expect(name).toHaveValue(typed)
})

test('다시 로그인한 뒤 권한 조회가 15초 동안 답하지 않으면 덮은 채로 다시 시도하고, 늦은 답으로 걷지 않는다', async () => {
  const cookie = useSession()
  const { input, name } = await expireWhileTyping(cookie)
  const access = holdAccess()
  vi.useFakeTimers({ shouldAdvanceTime: true })
  await signInAgain(input)
  await access.started
  await act(() => vi.advanceTimersByTimeAsync(14_000))
  expect(queryCover()).toBeVisible()
  await act(() => vi.advanceTimersByTimeAsync(1_000))
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  const dialog = screen.getByRole('dialog', { name: '서버 상태를 확인할 수 없습니다' })

  await act(async () => {
    access.release()
    await vi.advanceTimersByTimeAsync(100)
  })
  expect(dialog).toBeVisible()

  await input.click(retry)
  await waitFor(() => expect(dialog).not.toBeInTheDocument())
  expect(name).toHaveValue(typed)
})

test('세션은 읽히는데 조회가 계속 만료로 거절되면 다시 로그인할 때까지 한 번만 다시 보낸다', async () => {
  const cookie = useSession()
  let sent = 0
  let refusing = true
  const page = show(`/tcs/new?project=${project.key}`)
  const name = await screen.findByLabelText('이름')
  await page.input.type(name, typed)
  await waitFor(() => expect(page.queryClient.isFetching()).toBe(0))
  server.use(
    http.get(endpoint('/projects'), () => {
      if (!refusing) return undefined
      sent += 1
      return refusal('SESSION_EXPIRED', 401)
    }),
  )
  const settled = () => act(() => new Promise((resolve) => setTimeout(resolve, 300)))
  const before = cookie.sessionReads
  readProjects(page.queryClient)
  await cover()
  await settled()
  expect(sent).toBe(2)
  expect(cookie.sessionReads).toBe(before + 1)

  await signInAgain(page.input)
  await settled()
  expect(sent).toBe(3)
  expect(cookie.sessionReads).toBe(before + 2)

  refusing = false
  await signInAgain(page.input)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(name).toHaveValue(typed)
})

test('덮은 동안 탭으로 돌아오면 세션만 한 번 읽는다', async () => {
  const cookie = useSession()
  await expireWhileTyping(cookie)
  await act(() => new Promise((resolve) => setTimeout(resolve, 30)))
  const before = { ...cookie }
  visibilityRefetch()
  await waitFor(() => expect(cookie.sessionReads).toBe(before.sessionReads + 1))
  await act(() => new Promise((resolve) => setTimeout(resolve, 50)))
  expect(cookie.sessionReads).toBe(before.sessionReads + 1)
  expect(cookie.projectReads).toBe(before.projectReads)
})

test.each([
  { answer: '503', respond: () => refusal('UNAVAILABLE', 503) },
  { answer: '500', respond: () => refusal('INTERNAL', 500) },
  { answer: '응답 없음', respond: () => HttpResponse.error() },
])('덮은 동안 세션 조회가 실패하면($answer) 덮은 채 로그인을 기다린다', async ({ respond }) => {
  const cookie = useSession()
  const { input, name, queryClient } = await expireWhileTyping(cookie)
  server.use(http.get(endpoint('/me'), respond))
  signedInElsewhere(user.id)
  await waitFor(() => expect(queryClient.getQueryState(['console-session'])?.status).toBe('error'))
  expect(queryCover()).toBeVisible()
  expect(name).toBeInTheDocument()

  server.use(http.get(endpoint('/me'), () => HttpResponse.json(user)))
  await signInAgain(input)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(name).toHaveValue(typed)
})

test('덮기 전에 보낸 조회가 늦게 거절돼도 그사이 로그인한 다른 계정으로 다시 보내지 않는다', async () => {
  const cookie = useSession()
  const late = holdRequest()
  const senders: (string | null)[] = []
  server.use(
    http.get(endpoint('/me/requests/late'), async ({ request }) => {
      senders.push(request.headers.get('X-QA-User'))
      await late.waitForRelease()
      return refusal('SESSION_EXPIRED', 401)
    }),
    http.delete(endpoint('/session'), () => new HttpResponse(null, { status: 204 })),
  )
  const account = (email: string) => ({ email, password: 'right-password' })
  await login(account(user.email))
  const release = protectInput()
  const read = consoleRequest('/me/requests/late', 'GET').catch((error: Error) => error.message)
  await late.started
  cookie.session = null
  const waiting = consoleRequest('/projects', 'GET')
  await waitFor(() => expect(tabUser()).toBeNull())
  await login(account(user.email))
  settleHold((await me(new AbortController().signal)).id)
  await waiting
  expect(liftCover(currentCover())).toBe(true)
  release()
  await logout()
  await login(account(other.email))
  late.release()
  expect(await read).toBe('SESSION_EXPIRED')
  expect(new Set(senders)).toEqual(new Set([user.id]))
  expect(tabUser()).toBe(other.id)
})

test('덮은 동안 TC 만들기의 답을 잃으면 로그인한 뒤 알리고, 고쳐 다시 만들면 앞서 만든 TC로 잇는다', async () => {
  const cookie = useSession()
  const lost = holdRequest()
  const requests: { key: string | null; name: string }[] = []
  server.use(
    http.post(endpoint(caseEditor.listPath), async ({ request }): Promise<Response> => {
      const { name } = (await request.json()) as { name: string }
      requests.push({ key: request.headers.get('Idempotency-Key'), name })
      if (requests.length === 1) {
        await lost.waitForRelease()
        return HttpResponse.error()
      }
      return name === typed ? HttpResponse.json(caseOutput, { status: 201 }) : refusal('REQUEST_CHANGED', 409)
    }),
  )
  const { input, queryClient } = show(`/tcs/new?project=${project.key}`)
  const name = await screen.findByLabelText('이름')
  await input.type(name, typed)
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '첫 단계')
  await waitFor(() => expect(screen.getByRole('button', { name: '만들기' })).not.toHaveAttribute('aria-disabled'))
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await lost.started
  cookie.session = null
  readProjects(queryClient)
  await cover()
  lost.release()
  await signInAgain(input)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(await within(screen.getByRole('main')).findByRole('alert')).toBeVisible()

  await input.type(name, ' 고침')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByRole('button', { name: `${caseOutput.key} 편집에서 이어 쓰기` })).toBeVisible()
  expect(requests.map((request) => request.name)).toEqual([typed, `${typed} 고침`, typed])
  expect(new Set(requests.map((request) => request.key)).size).toBe(1)
})

/** 새 TC를 만들기 시작하고, 답을 받기 전에 만료된다. `answer`가 늦은 답이다. */
async function expireWhileCreatingCase(cookie: ReturnType<typeof useSession>, answer: () => Response) {
  const created = holdRequest()
  const keys: (string | null)[] = []
  server.use(
    http.post(endpoint(caseEditor.listPath), async ({ request }) => {
      keys.push(request.headers.get('Idempotency-Key'))
      if (keys.length > 1) return HttpResponse.json(caseOutput, { status: 201 })
      await created.waitForRelease()
      return answer()
    }),
  )
  const page = show(`/tcs/new?project=${project.key}`)
  await page.input.type(await screen.findByLabelText('이름'), typed)
  await page.input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await page.input.type(screen.getByLabelText('제목'), '첫 단계')
  await waitFor(() => expect(screen.getByRole('button', { name: '만들기' })).not.toHaveAttribute('aria-disabled'))
  await page.input.click(screen.getByRole('button', { name: '만들기' }))
  await created.started
  cookie.session = null
  readProjects(page.queryClient)
  await cover()
  return {
    ...page,
    keys,
    finish: () =>
      act(async () => {
        created.release()
        await new Promise((resolve) => setTimeout(resolve, 30))
      }),
  }
}

/** 다시 로그인한 뒤의 프로젝트 조회를 붙잡아 권한을 확인하는 중에 머물게 한다. */
function holdAccess() {
  const access = holdRequest()
  server.use(
    http.get(endpoint('/projects'), async () => {
      await access.waitForRelease()
      return undefined
    }),
  )
  return access
}

test('덮은 동안 거절된 TC 만들기의 입력과 알림은 다른 계정에 남기지 않는다', async () => {
  const cookie = useSession()
  const { input, finish } = await expireWhileCreatingCase(cookie, () => refusal('FORBIDDEN', 403))
  await finish()
  await input.click(screen.getByRole('button', { name: '다른 계정으로 로그인' }))
  await signInAsOther(input)
  expect(await screen.findByLabelText('이름')).toHaveValue('')
  expect(screen.queryByText(createFailed)).not.toBeInTheDocument()
  expect(tabUser()).toBe(other.id)
})

test.each(['덮은 동안', '권한을 확인하는 동안', '덮개를 걷은 뒤'])(
  '%s 앞서 보낸 만들기가 만료로 거절되면 덮개를 걷은 뒤 알린다',
  async (when) => {
    const cookie = useSession()
    const { input, keys, finish } = await expireWhileCreatingCase(cookie, () => refusal('SESSION_EXPIRED', 401))
    const access = holdAccess()
    if (when === '덮은 동안') await finish()
    await signInAgain(input)
    await access.started
    if (when === '권한을 확인하는 동안') await finish()
    expect(queryCover()).toBeVisible()
    access.release()
    await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
    if (when === '덮개를 걷은 뒤') await finish()

    expect(await screen.findByText(createFailed)).toBeVisible()
    expect(document.body).not.toHaveTextContent('세션이 만료')
    expect(screen.getByLabelText('이름')).toHaveValue(typed)
    expect(tabUser()).toBe(user.id)
    expect(keys).toHaveLength(1)
  },
)

test.each(['덮은 동안', '권한을 확인하는 동안'])(
  '%s 앞서 보낸 만들기가 성공하면 다시 보내지 않고 목록을 연다',
  async (when) => {
    const cookie = useSession()
    const { input, router, keys, finish } = await expireWhileCreatingCase(cookie, () =>
      HttpResponse.json(caseOutput, { status: 201 }),
    )
    const access = holdAccess()
    if (when === '덮은 동안') await finish()
    await signInAgain(input)
    await access.started
    if (when === '권한을 확인하는 동안') await finish()
    expect(queryCover()).toBeVisible()

    access.release()
    await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
    await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
    expect(keys).toHaveLength(1)
  },
)

test('덮은 동안 앞서 만든 TC와 내용이 다르다는 답을 받으면 확인 요청을 보내지 않고 로그인한 뒤 알린다', async () => {
  const cookie = useSession()
  const { input, keys, finish } = await expireWhileCreatingCase(cookie, () => refusal('REQUEST_CHANGED', 409))
  await finish()
  expect(keys).toHaveLength(1)
  await signInAgain(input)
  expect(await screen.findByText(createFailed)).toBeVisible()
  expect(keys).toHaveLength(1)
})

test('덮은 동안 저장 버전 충돌을 받으면 입력을 두고 로그인한 뒤 충돌을 보인다', async () => {
  const cookie = useSession()
  const saved = holdRequest()
  server.use(
    toolDetailResponse(),
    http.put(endpoint(toolEditor.detailPath), async () => {
      await saved.waitForRelease()
      return refusal('STALE_REVISION', 409)
    }),
  )
  const { input, queryClient } = await openEditor(toolEditor)
  await input.type(await screen.findByLabelText('이름'), typed)
  await input.click(screen.getByRole('button', { name: '저장' }))
  await saved.started
  cookie.session = null
  readProjects(queryClient)
  await cover()
  saved.release()
  await signInAgain(input)
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(await screen.findByText('편집하는 동안 이 Tool이 바뀌었습니다')).toBeVisible()
  expect(screen.getByDisplayValue(new RegExp(typed))).toBeVisible()
})

test('권한을 확인하는 동안 다시 만료되면 두 번째 로그인 뒤의 권한으로 덮개를 걷고 보내지 못한 쓰기를 알린다', async () => {
  const cookie = useSession()
  const { input, queryClient, finish } = await expireWhileCreatingCase(cookie, () => refusal('SESSION_EXPIRED', 401))
  await finish()
  const access = holdRequest()
  let refuseCategories = true
  server.use(
    http.get(endpoint('/projects/:projectId/tc-categories'), async () => {
      if (!refuseCategories) return undefined
      await access.waitForRelease()
      refuseCategories = false
      return refusal('SESSION_EXPIRED', 401)
    }),
  )
  await signInAgain(input)
  await access.started
  await waitFor(() => expect(queryClient.isFetching({ queryKey: ['projects'] })).toBe(0))
  cookie.session = null
  access.release()
  await waitFor(() => expect(tabUser()).toBeNull())
  await waitFor(() => expect(within(screen.getByRole('dialog')).getByRole('button', { name: '로그인' })).toBeEnabled())

  const second = holdAccess()
  await signInAgain(input)
  await second.started
  await act(() => new Promise((resolve) => setTimeout(resolve, 50)))
  expect(queryCover()).toBeVisible()
  second.release()
  await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
  expect(await screen.findByText(createFailed)).toBeVisible()
  expect(screen.getByLabelText('이름')).toHaveValue(typed)
})

test.each(['권한을 확인하는 동안', '덮개를 걷은 뒤'])(
  '다른 탭의 같은 계정으로 이어 쓸 때 %s 늦게 온 로그인 응답은 화면을 바꾸지 않는다',
  async (when) => {
    const cookie = useSession()
    const { input, name, queryClient } = await expireWhileTyping(cookie)
    const late = holdOwnLogin(cookie)
    await signInAgain(input)
    await late.started
    const access = holdAccess()
    cookie.session = 'own'
    signedInElsewhere(user.id)
    await access.started
    const answer = async () => {
      const reads = cookie.sessionReads
      late.release()
      await waitFor(() => expect(cookie.sessionReads).toBe(reads + 1))
      await waitFor(() => expect(queryClient.isFetching({ queryKey: ['console-session'] })).toBe(0))
    }
    if (when === '권한을 확인하는 동안') await answer()
    expect(queryCover()).toBeVisible()
    access.release()
    await waitFor(() => expect(queryCover()).not.toBeInTheDocument())
    // 덮개를 걷으면 실시간 연결을 다시 열며 화면을 한 번 읽는다.
    await waitFor(() => expect(streams.current()?.opened).toBe(true))
    await waitFor(() => expect(queryClient.isFetching()).toBe(0))
    if (when === '덮개를 걷은 뒤') await answer()
    expect(name).toBeInTheDocument()
    expect(name).toHaveValue(typed)
  },
)

const accounts = { A: 'own', B: 'other', none: null, restricted: 'restricted' } as const
const isAccount = (value: string): value is keyof typeof accounts => value in accounts

test.each(contract.tab_unsaved_input as [string[], string | null, string, boolean][])(
  '계약: %j → 저장 %s · 화면 %s · 입력 남음 %s',
  async (events, stored, expectedScreen, kept) => {
    const cookie = useSession()
    let answer = 'A'
    /** 화면이 스스로 읽는 세션도 표의 다음 결과와 같게 답한다. */
    const answerNext = (index: number) => {
      const next = events.slice(index).find((event) => event.startsWith('me:'))
      if (next) answer = next.slice('me:'.length)
      if (isAccount(answer)) cookie.session = accounts[answer]
    }
    server.use(
      http.get(endpoint('/me'), async () => {
        if (answer === 'failed') return refusal('UNAVAILABLE', 503)
        if (answer === 'pending') await new Promise(() => undefined)
        return undefined
      }),
      http.post(endpoint(caseEditor.listPath), () => refusal('SESSION_EXPIRED', 401)),
      http.post(endpoint('/login'), async ({ request }) => {
        const { email } = (await request.json()) as { email: string }
        return HttpResponse.json<LoginResult>({
          userId: email === user.email ? user.id : other.id,
          mustChangePassword: answer === 'restricted',
        })
      }),
      http.delete(endpoint('/session'), () => new HttpResponse(null, { status: 204 })),
    )
    const path = `/tcs/new?project=${project.key}`
    const page = show(path)
    let client = page.queryClient
    const { input } = page
    await input.type(await screen.findByLabelText('이름'), typed)
    await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
    await input.type(screen.getByLabelText('제목'), '첫 단계')
    await waitFor(() => expect(client.isFetching()).toBe(0))

    for (const [index, event] of events.entries()) {
      const [kind, who = ''] = event.split(':')
      if (kind === 'read' || kind === 'write') {
        answerNext(index + 1)
        // 다음 결과가 없으면 화면이 읽는 세션의 답도 아직 오지 않은 것이다.
        if (index === events.length - 1) answer = who === 'none' ? 'none' : 'pending'
        cookie.session = accounts[who as keyof typeof accounts]
        if (kind === 'read') readProjects(client)
        else await input.click(screen.getByRole('button', { name: '만들기' }))
        await waitFor(() => expect(tabUser()).toBeNull())
        answerNext(index + 1)
      } else if (kind === 'login') {
        answerNext(index)
        if (who === 'A') await signInAgain(input)
        else await signInAsOther(input)
        await waitFor(() => expect(tabUser()).toBe(who === 'A' ? user.id : other.id))
      } else if (kind === 'switch') {
        await input.click(await screen.findByRole('button', { name: '다른 계정으로 로그인' }))
      } else if (kind === 'logout') {
        answer = 'none'
        cookie.session = null
        await input.click(screen.getByRole('button', { name: '계정 메뉴' }))
        await input.click(await screen.findByRole('menuitem', { name: '로그아웃' }))
        await signInHeading()
      } else if (kind === 'page') {
        answerNext(index)
        cleanup()
        client = renderRoute(path).client
      } else {
        answerNext(index)
        await act(() => client.refetchQueries({ queryKey: ['console-session'] }))
      }
    }

    await waitFor(() => {
      const shown = screen.queryByRole('dialog')
        ? 'cover'
        : screen.queryByRole('heading', { name: '로그인' })
          ? 'login'
          : screen.queryByRole('heading', { name: /^암호/ })
            ? 'password_change'
            : screen.queryByLabelText('이름')
              ? 'app'
              : null
      expect(shown).toBe(expectedScreen)
    })
    expect(tabUser()).toBe(stored === 'A' ? user.id : stored === 'B' ? other.id : null)
    expect(screen.queryAllByDisplayValue(typed)).toHaveLength(kept ? 1 : 0)
  },
)
