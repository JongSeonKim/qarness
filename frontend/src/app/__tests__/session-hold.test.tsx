import '@testing-library/jest-dom/vitest'

import { act, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { toast } from 'sonner'
import { beforeEach, expect, test } from 'vitest'

import { resetTabUserPage, tabUser } from '@/api/accounts'
import type { CurrentUser, LoginResult, RoundOptions } from '@/api/schema.gen'
import {
  caseDetailResponse,
  caseEditor,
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
} from '@/test/catalog-page'
import { refusal } from '@/test/contract-error'
import { streams } from '@/test/event-source'

const server = setupCatalogServer()
const other: CurrentUser = { ...user, id: '8cb48973-03fd-46ba-a072-37c76f67d5cb', email: 'member@example.org' }
const typed = '저장하지 않은 이름'
const saveFailed = '저장하지 못했습니다. 다시 시도하세요.'
const createFailed = '만들지 못했습니다. 다시 시도하세요.'

beforeEach(() => {
  resetTabUserPage()
  toast.dismiss()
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
  await input.type(dialog.getByLabelText('암호'), password)
  await input.click(dialog.getByRole('button', { name: '로그인' }))
}

/** 화면의 조회를 다시 보낸다. 만료되면 다시 로그인할 때까지 끝나지 않으므로 기다리지 않는다. */
function readProjects(client: Page['queryClient']) {
  act(() => void client.refetchQueries({ queryKey: ['projects'] }))
}

/** 새 TC에 이름을 적고, 화면의 조회가 만료를 알게 한다. */
async function expireWhileTyping(cookie: ReturnType<typeof useSession>) {
  const page = show(`/tcs/new?project=${project.key}`)
  const name = await screen.findByLabelText('이름')
  await page.input.type(name, typed)
  await waitFor(() => expect(page.queryClient.isFetching()).toBe(0))
  cookie.session = null
  readProjects(page.queryClient)
  await cover()
  return { ...page, name }
}

/** 다른 탭이 로그인해 일반 세션을 읽었다. */
function signedInElsewhere() {
  act(
    () =>
      void window.dispatchEvent(new StorageEvent('storage', { key: 'qarness-web:session-reviewed', newValue: 'true' })),
  )
}

const expectInputGone = () => {
  expect(screen.queryByDisplayValue(typed)).not.toBeInTheDocument()
  expect(document.body).not.toHaveTextContent(typed)
}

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
  let sent = 0
  server.use(
    toolDetailResponse(),
    http[form.method](endpoint(form.path), () => {
      sent += 1
      return cookie.session ? HttpResponse.json(toolDetailOutput) : refusal('SESSION_EXPIRED', 401)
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
  expect(sent).toBe(1)

  await waitFor(() => expect(screen.getByRole('button', { name: form.button })).not.toHaveAttribute('aria-disabled'))
  await input.click(screen.getByRole('button', { name: form.button }))
  await waitFor(() => expect(router.state.location.pathname).not.toMatch(/new|edit/))
  expect(sent).toBe(2)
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

test('다른 탭에서 같은 계정이 로그인하면 덮은 화면을 걷는다', async () => {
  const cookie = useSession()
  const { name } = await expireWhileTyping(cookie)
  cookie.session = 'own'
  signedInElsewhere()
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
  let page: Page
  if (before) {
    page = show(`/tcs/new?project=${project.key}`)
    await page.input.type(await screen.findByLabelText('이름'), typed)
    cookie.session = 'other'
    readProjects(page.queryClient)
  } else {
    page = await expireWhileTyping(cookie)
    cookie.session = 'other'
    signedInElsewhere()
  }
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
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
  expect(await screen.findByText(/프로젝트를 찾을 수 없/)).toBeVisible()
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
