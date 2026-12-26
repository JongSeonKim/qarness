import '@testing-library/jest-dom/vitest'

import { QueryClient } from '@tanstack/react-query'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { toast } from 'sonner'
import { beforeEach, expect, onTestFinished, test, vi } from 'vitest'

import type { ContractError, ExecutionView, RoundCreated, RoundOptions, RoundView } from '@/api/schema.gen'
import { endpoint, item, project, projectB, setupCatalogServer, show, user } from '@/test/catalog-page'
import { clickTwiceBeforeRender } from '@/test/click-twice-before-render'
import { refusal } from '@/test/contract-error'
import { returnToTab, roundChanged, streamPosition, streams } from '@/test/event-source'
import { forbidWrite, sessions, sessionsWithExpiry } from '@/test/forbidden-write'
import { holdRequest } from '@/test/hold-response'
import { chooseTableView, runRound, runTc } from '@/test/runs'

const server = setupCatalogServer()
beforeEach(chooseTableView)
beforeEach(() => {
  toast.dismiss()
})
const path = endpoint('/projects/' + project.id)
const team = [{ userId: user.id, email: user.email }]
const tc = runTc
const detailCase = { ...tc, attempts: [] }
const login = { id: '5d0b7f3e-2a4c-4f7e-9b1d-0c6a8e2f4b17', name: '로그인' }
const data: RoundOptions = {
  categories: [login],
  canWriteRounds: true,
  accountTargets: [],
  assigneeCandidates: team,
  cases: [
    { ...tc, categoryIds: [login.id] },
    { tcId: projectB.id, tcKey: 'QA-002', name: '로그아웃', categoryIds: [] },
  ],
  defaultsRevision: 1,
  sutUrls: { web: 'https://example.org' },
}
const created: RoundCreated = {
  roundNo: 12,
  roundId: project.id,
  assignees: team,
  assigneeVersion: 1,
  myProfiles: { tc: null, review: null },
}
const row: RoundView = runRound()
function views() {
  return http.get(path + '/execution-view', ({ request }) => {
    const params = new URL(request.url).searchParams
    if (params.get('screen') === 'S6')
      return HttpResponse.json<ExecutionView>({
        ...streamPosition,
        canWriteRounds: true,
        screen: 'S6',
        rounds: [{ ...row, cases: [detailCase] }],
      })
    return HttpResponse.json<ExecutionView>({
      ...streamPosition,
      canWriteRounds: true,
      screen: 'S4',
      rounds: params.get('search') === 'missing' ? [] : [row],
    })
  })
}
const submit = () => screen.getByRole('button', { name: '회차 만들기' })

test('검색 결과에서 연 회차로 돌아오면 검색과 링크 초점을 복원한다', async () => {
  server.use(views())
  const { input, router } = show('/rounds?q=missing')
  await input.click(await screen.findByRole('button', { name: '검색어 지우기' }))
  await input.type(screen.getByRole('searchbox'), '12')
  await input.click(await screen.findByRole('link', { name: '12회차 · 배포' }))
  expect(await screen.findByText(tc.name)).toBeVisible()
  act(() => router.history.back())
  await waitFor(() => expect(screen.getByRole('link', { name: '12회차 · 배포' })).toHaveFocus())
  expect(screen.getByRole('searchbox')).toHaveValue('12')
})

test('분류와 검색으로 가린 선택을 유지하고 바뀐 기본 SUT를 확인한 뒤 제출한다', async () => {
  const bodies: unknown[] = []
  let revision = 1
  server.use(
    views(),
    http.get(path + '/round-options', () =>
      HttpResponse.json<RoundOptions>({
        ...data,
        defaultsRevision: revision,
        sutUrls: { web: 'https://example.org/' + revision },
      }),
    ),
    http.post(path + '/rounds', async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      bodies.push(await request.json())
      if (revision === 1) {
        revision++
        return HttpResponse.json<ContractError>(
          { code: 'DEFAULTS_CHANGED', reason: 'changed', retryable: false },
          { status: 409 },
        )
      }
      return HttpResponse.json(created, { status: 201 })
    }),
  )
  const { input } = show('/rounds/new')
  const version = await screen.findByLabelText('SUT 버전')
  await input.type(version, 'v1')
  await input.type(screen.getByLabelText('회차 이름 (선택)'), '배포')
  await input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
  await input.click(screen.getByRole('button', { name: '분류 · 모든 분류' }))
  await input.click(await screen.findByRole('checkbox', { name: '분류 없음' }))
  await input.keyboard('{Escape}')
  expect(screen.queryByText(tc.name)).toBeNull()
  await input.type(screen.getByRole('searchbox'), 'zzz')
  expect(screen.getByText('TC 1개 선택')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '모든 조건 해제' }))
  expect(screen.getByRole('searchbox')).toHaveFocus()
  await input.type(screen.getByRole('searchbox'), 'zzz')
  fireEvent.compositionStart(version)
  fireEvent.submit(version.closest('form')!)
  fireEvent.compositionEnd(version)
  await input.click(submit())
  expect(await screen.findByText(/example.org\/2/)).toBeVisible()
  expect(bodies).toHaveLength(1)
  await input.click(submit())
  await waitFor(() => expect(screen.getByRole('heading', { name: '배포' })).toHaveFocus())
  expect(bodies).toEqual(
    [1, 2].map((defaultsRevision) => ({
      name: '배포',
      sutVersion: 'v1',
      assigneeIds: [user.id],
      tcIds: [tc.tcId],
      defaultsRevision,
    })),
  )
})

test('회차를 만들 때 첫 오류 칸으로 초점을 옮긴다', async () => {
  server.use(http.get(path + '/round-options', () => HttpResponse.json({ ...data, sutUrls: null })))
  const { input } = show('/rounds/new')
  const version = await screen.findByLabelText('SUT 버전')
  submit().focus()
  await input.keyboard('{Enter}')
  expect(version).toHaveFocus()
  expect(version).toHaveAccessibleDescription('버전을 입력하세요.')

  await input.type(version, 'v1')
  await input.click(submit())
  expect(screen.getByRole('textbox', { name: 'SUT 이름' })).toHaveFocus()
})

test('회차 만들기의 TC 고르기 행은 TC 키와 이름을 한 줄에 둔다', async () => {
  server.use(
    views(),
    http.get(path + '/round-options', () => HttpResponse.json(data)),
  )
  const { input } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
  const row = (await screen.findByRole('checkbox', { name: 'QA-001 로그인 검사' })).closest('tr')!
  const key = within(row).getByText('QA-001')
  const name = within(row).getByText('로그인 검사')
  expect(key.parentElement).toBe(name.parentElement)
  expect(row).not.toHaveTextContent('추가됨')
  await input.click(within(row).getByRole('checkbox'))
  expect(row).toHaveAttribute('data-state', 'selected')
})

test('TC 추가 창의 추가됨 행은 TC 키와 이름 다음 줄에 추가됨을 둔다', async () => {
  server.use(
    views(),
    http.get(path + '/round-options', () => HttpResponse.json(data)),
  )
  const { input } = show('/rounds/12')
  await input.click(await screen.findByRole('button', { name: 'TC 추가' }))
  const dialog = within(await screen.findByRole('dialog'))
  const box = await dialog.findByRole('checkbox', { name: 'QA-001 로그인 검사' })
  expect(box).toBeDisabled()
  expect(box).toBeChecked()
  const row = box.closest('tr')!
  const key = within(row).getByText('QA-001')
  const name = within(row).getByText('로그인 검사')
  const added = within(row).getByText('추가됨')
  expect(key.parentElement).toBe(name.parentElement)
  expect(added.parentElement).toBe(key.parentElement?.parentElement)
  expect(added).not.toBe(key.parentElement)
})

test('응답을 잃으면 같은 키로 다시 보내고 입력을 바꾸면 새 키로 보낸다', async () => {
  const keys: (string | null)[] = []
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(data)),
    http.post(path + '/rounds', ({ request }) => {
      keys.push(request.headers.get('Idempotency-Key'))
      return HttpResponse.error()
    }),
  )
  const { input } = show('/rounds/new')
  const version = await screen.findByLabelText('SUT 버전')
  await input.type(version, 'v1')
  for (let i = 0; i < 3; i++) {
    if (i === 2) await input.type(version, '2')
    await input.click(submit())
    await screen.findByRole('alert')
  }
  expect(keys[0]).toBeTruthy()
  expect(keys[1]).toBe(keys[0])
  expect(keys[2]).not.toBe(keys[0])
  const cancel = screen.getByRole('link', { name: '취소' })
  await input.click(cancel)
  await input.click(await screen.findByRole('button', { name: '머무르기' }))
  await waitFor(() => expect(cancel).toHaveFocus())
  expect(version).toHaveValue('v12')
})

test('다른 프로젝트로 떠나면 늦은 생성 결과가 새 목록을 바꾸지 않는다', async () => {
  const hold = holdRequest()
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])),
    http.get(path + '/round-options', () => HttpResponse.json(data)),
    http.post(path + '/rounds', async () => {
      await hold.waitForRelease()
      return HttpResponse.json(created, { status: 201 })
    }),
    http.get(endpoint('/projects/' + projectB.id + '/execution-view'), () =>
      HttpResponse.json<ExecutionView>({
        ...streamPosition,
        canWriteRounds: true,
        screen: 'S4',
        rounds: [],
      }),
    ),
  )
  const { input, router } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
  await input.click(submit())
  await hold.started
  await input.click(screen.getByRole('button', { name: '프로젝트 · 프로젝트 선택' }))
  await input.click(within(await screen.findByRole('menu')).getByRole('menuitemradio', { name: projectB.name }))
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  expect(await screen.findByText('회차가 없습니다.')).toBeVisible()
  await act(async () => {
    hold.release()
    await new Promise((resolve) => setTimeout(resolve, 20))
  })
  expect(router.state.location.pathname).toBe('/rounds')
})

test('주소로 열 때 번호가 정확히 맞는 회차에서 TC가 없는 상태와 현재 이메일을 표시한다', async () => {
  const calls: string[] = []
  server.use(
    http.get(path + '/execution-view', ({ request }) => {
      const query = new URL(request.url).searchParams
      if (query.get('screen') === 'S4') {
        calls.push(query.get('search') ?? '')
        return HttpResponse.json<ExecutionView>({
          ...streamPosition,
          canWriteRounds: true,
          screen: 'S4',
          rounds: [{ ...row, roundNo: 112, roundId: item.id }, row],
        })
      }
      calls.push(query.get('roundId') ?? '')
      return HttpResponse.json<ExecutionView>({
        ...streamPosition,
        canWriteRounds: true,
        screen: 'S6',
        rounds: [{ ...row, createdByEmail: 'owner@example.org', cases: [], tcCount: 0 }],
      })
    }),
  )
  const { input } = show('/rounds/12')
  expect(await screen.findByText('회차에 추가된 TC가 없습니다.')).toBeVisible()
  expect(calls.slice(-2)).toEqual(['12', row.roundId])
  await input.click(screen.getByText('회차 정보 · SUT 주소'))
  expect(screen.getByText('owner@example.org')).toBeVisible()
  const assignees = screen.getByText('담당자').closest('p')
  expect(assignees).toBeVisible()
  expect(assignees).toHaveTextContent(`담당자 ${user.email}`)
})

test('조회에 실패한 뒤 재시도하면 읽기 전용 목록과 생성 제한 사유가 표시된다', async () => {
  let available = false
  server.use(
    http.get(path + '/execution-view', (): Response =>
      available
        ? HttpResponse.json<ExecutionView>({
            ...streamPosition,
            canWriteRounds: false,
            screen: 'S4',
            rounds: [],
          })
        : HttpResponse.json<ContractError>(
            { code: 'UNAVAILABLE', reason: 'unavailable', retryable: true },
            { status: 503 },
          ),
    ),
  )
  const { input } = show('/rounds')
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  expect(screen.queryByText('회차가 없습니다.')).toBeNull()
  available = true
  await input.click(retry)
  expect(await screen.findByText('회차가 없습니다.')).toBeVisible()
  const create = screen.getByRole('button', { name: '새 회차' })
  expect(create).toBeDisabled()
  expect(create).toHaveAccessibleDescription('회차를 만들 권한이 없습니다.')
})

/** 상단 경로의 「회차」에서 회차 목록으로 돌아간다. */
async function backToList(input: ReturnType<typeof show>['input']) {
  await input.click(await screen.findByRole('button', { name: '현재 위치 회차 · 화면 전환' }))
  await input.click(await screen.findByRole('menuitem', { name: '회차' }))
}

test('숫자 검색 주소로 들어가 상단 경로의 「회차」로 돌아와도 검색과 행 초점이 남는다', async () => {
  server.use(views())
  const { input } = show('/rounds?q=12')
  const link = await screen.findByRole('link', { name: '12회차 · 배포' })
  expect(screen.getByRole('searchbox')).toHaveValue('12')
  await input.click(link)
  await screen.findByText(tc.name)
  await backToList(input)
  await waitFor(() => expect(screen.getByRole('link', { name: '12회차 · 배포' })).toHaveFocus())
  expect(screen.getByRole('searchbox')).toHaveValue('12')
})

test('TC 검색 Enter는 제출하지 않고 만들기를 연달아 눌러도 한 번만 보낸다', async () => {
  const hold = holdRequest()
  let writes = 0
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(data)),
    http.post(path + '/rounds', async () => {
      writes++
      await hold.waitForRelease()
      return refusal('UNAVAILABLE', 503)
    }),
  )
  const { input } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
  await input.type(screen.getByRole('searchbox'), '로그인{Enter}')
  try {
    expect(writes).toBe(0)
    clickTwiceBeforeRender(submit())
    await hold.started
    expect(screen.getByRole('button', { name: '만드는 중' })).toHaveAttribute('aria-disabled', 'true')
  } finally {
    hold.release()
  }
  await screen.findByRole('button', { name: '다시 시도' })
  expect(writes).toBe(1)
})

test('프로젝트 재조회가 실패해도 입력과 응답을 잃은 요청 키를 유지한다', async () => {
  const keys: string[] = []
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(data)),
    http.post(path + '/rounds', ({ request }) => {
      keys.push(request.headers.get('Idempotency-Key') ?? '')
      return HttpResponse.error()
    }),
  )
  const { input, queryClient } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1{Enter}')
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  server.use(http.get(endpoint('/projects'), () => refusal('UNAVAILABLE', 503)))
  await act(() => queryClient.invalidateQueries({ queryKey: ['projects'] }))
  await screen.findByText('프로젝트 목록을 불러오지 못했습니다.')
  expect(screen.getByLabelText('SUT 버전')).toHaveValue('v1')
  await input.click(retry)
  await waitFor(() => expect(keys).toHaveLength(2))
  expect(keys[0]).toBeTruthy()
  expect(keys[1]).toBe(keys[0])
})

test('담당자와 TC가 사라지면 다시 조회해 빠진 항목을 알리고 새 선택만 제출한다', async () => {
  const bodies: unknown[] = []
  server.use(
    http.get(path + '/round-options', () =>
      HttpResponse.json<RoundOptions>(
        bodies.length ? { ...data, cases: [] } : { ...data, assigneeCandidates: [...team, colleague] },
      ),
    ),
    http.post(path + '/rounds', async ({ request }) => {
      bodies.push(await request.json())
      return refusal('NOT_FOUND', 404)
    }),
  )
  const { input } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
  await input.click(screen.getByRole('checkbox', { name: colleague.email }))
  await input.click(screen.getByRole('checkbox', { name: user.email + ' (나)' }))
  await input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
  await input.click(submit())
  const removed = await screen.findByText(/더 이상 선택할 수 없어/)
  expect(removed).toHaveTextContent(colleague.email)
  expect(removed).toHaveTextContent(tc.tcKey)
  expect(screen.getByText('회차 담당자를 한 명 이상 선택하세요.')).toBeVisible()
  await input.click(submit())
  expect(bodies).toHaveLength(1)
  await input.click(screen.getByRole('checkbox', { name: user.email + ' (나)' }))
  await input.click(submit())
  await waitFor(() => expect(bodies[1]).toMatchObject({ assigneeIds: [user.id], tcIds: [] }))
})

test('옵션 일시 오류에는 초안을 유지하고 쓰기 거절과 읽기 거절을 구분한다', async () => {
  let access = 'write'
  server.use(
    http.get(path + '/round-options', (): Response =>
      access === 'unavailable'
        ? refusal('UNAVAILABLE', 503)
        : access === 'denied'
          ? refusal('FORBIDDEN', 403)
          : HttpResponse.json<RoundOptions>({ ...data, canWriteRounds: access === 'write' }),
    ),
  )
  const { input, queryClient } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
  access = 'unavailable'
  await act(() => queryClient.invalidateQueries({ queryKey: ['round-options'] }))
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  expect(screen.getByLabelText('SUT 버전')).toHaveValue('v1')
  access = 'read'
  await input.click(retry)
  expect(screen.getByRole('heading', { name: '회차 만들기' })).toHaveFocus()
  await waitFor(() => expect(submit()).toHaveAccessibleDescription('회차를 만들 권한이 없습니다.'))
  expect(submit()).toHaveAttribute('aria-disabled', 'true')
  expect(screen.getByText(user.email + ' (나)')).toBeVisible()
  access = 'denied'
  await act(() => queryClient.invalidateQueries({ queryKey: ['round-options'] }))
  await screen.findByText('접근 권한이 없습니다.')
  expect(screen.queryByLabelText('SUT 버전')).toBeNull()
  expect(screen.queryByText(user.email + ' (나)')).toBeNull()
})

test.each(['/rounds', '/rounds/12'])('%s 재조회가 실패하면 기존 결과를 유지하고 접근을 잃으면 숨긴다', async (url) => {
  server.use(views())
  const { queryClient } = show(url)
  const content = url === '/rounds' ? row.name! : tc.name
  await screen.findByText(content)
  server.use(http.get(path + '/execution-view', () => refusal('UNAVAILABLE', 503)))
  await act(() => queryClient.invalidateQueries({ queryKey: ['rounds'] }))
  await screen.findByText(url === '/rounds' ? '목록을 불러오지 못했습니다.' : '회차 상세를 불러오지 못했습니다.')
  expect(screen.getByText(content)).toBeVisible()
  server.use(http.get(path + '/execution-view', () => refusal('NOT_FOUND', 404)))
  await act(() => queryClient.invalidateQueries({ queryKey: ['rounds'] }))
  await screen.findByText('프로젝트 또는 회차를 찾을 수 없습니다.')
  expect(screen.queryByText(content)).toBeNull()
  expect(screen.queryByRole('button', { name: '다시 시도' })).toBeNull()

  server.use(http.get(path + '/execution-view', () => refusal('UNAVAILABLE', 503)))
  await act(() => queryClient.invalidateQueries({ queryKey: ['rounds'] }))
  expect(screen.getByText('프로젝트 또는 회차를 찾을 수 없습니다.')).toBeVisible()
  expect(screen.queryByText(content)).toBeNull()
})

test.each([
  { url: '/rounds', view: 'S4', status: 403 },
  { url: '/rounds', view: 'S4', status: 503 },
  { url: '/rounds/12', view: 'S6', status: 503 },
])('$url 다시 시도에 $status 뒤 버튼이 사라지면 화면으로 초점을 옮긴다', async ({ url, view, status }) => {
  let failure = 0
  const retry = holdRequest()
  let holding = false
  server.use(
    http.get(path + '/execution-view', async ({ request }) => {
      if (!failure || new URL(request.url).searchParams.get('screen') !== view) return
      if (holding) await retry.waitForRelease()
      return refusal(failure === 403 ? 'FORBIDDEN' : 'UNAVAILABLE', failure)
    }),
    views(),
  )
  const { input, queryClient } = show(url)
  const content = view === 'S4' ? row.name! : tc.name
  await screen.findByText(content)
  const screenRegion = screen.getByText(content).closest('[data-round-screen]')!

  failure = 503
  await act(() => queryClient.invalidateQueries({ queryKey: ['rounds'] }))
  const button = await screen.findByRole('button', { name: '다시 시도' })
  button.focus()

  failure = status
  holding = true
  await input.keyboard('{Enter}')
  await retry.started
  expect(button).toHaveFocus()
  retry.release()

  if (status === 403) {
    const notice = await screen.findByText('접근 권한이 없습니다.')
    expect(notice.closest('[role="alert"]')).toHaveFocus()
  } else {
    await waitFor(() => expect(button).toHaveAttribute('aria-disabled', 'false'))
    expect(button).toHaveFocus()
    failure = 0
    await act(() => queryClient.invalidateQueries({ queryKey: ['rounds'] }))
    await waitFor(() => expect(button).not.toBeInTheDocument())
    const target = view === 'S4' ? screenRegion : screen.getByRole('heading', { name: row.name! })
    expect(target).toHaveFocus()
  }
})

test.each([
  ['접근이 거절되면', 403, 'FORBIDDEN', '접근 권한이 없습니다.', false],
  ['찾을 수 없으면', 404, 'NOT_FOUND', '프로젝트 또는 회차를 찾을 수 없습니다.', false],
  ['일시 오류면', 503, 'UNAVAILABLE', '회차 상세를 불러오지 못했습니다.', true],
] as const)('변경 신호로 다시 읽은 회차 상세는 %s %s', async (_, status, code, message, continues) => {
  let reads = 0
  let failing: { status: number; code: string } | null = null
  server.use(
    http.get(path + '/execution-view', ({ request }): Response => {
      const screen = new URL(request.url).searchParams.get('screen') === 'S6' ? 'S6' : 'S4'
      if (screen === 'S6') {
        reads += 1
        if (failing) return refusal(failing.code, failing.status)
      }
      return HttpResponse.json<ExecutionView>({
        ...streamPosition,
        canWriteRounds: true,
        screen,
        rounds: [{ ...row, cases: [detailCase] }],
      })
    }),
  )
  show('/rounds/12')
  expect(await screen.findByText(tc.name)).toBeVisible()
  failing = { status, code }
  roundChanged(project.id, row.roundId)
  expect(await screen.findByText(message)).toBeVisible()
  // 거절되면 그 프로젝트의 신호를 더 받지 않는다. 다시 읽지 못한 것뿐이면 계속 받는다.
  await waitFor(() => expect(streams.current()?.url.searchParams.get('projectId')).toBe(continues ? project.id : null))
  // 구독을 바꿔 다시 연 연결의 읽기가 끝난 뒤부터 탭 복귀의 읽기를 센다.
  await act(() => new Promise((resolve) => setTimeout(resolve, 50)))
  failing = null
  const before = reads
  returnToTab()
  await waitFor(() => expect(reads).toBeGreaterThan(before))
  await waitFor(() => expect(screen.getByText(tc.name)).toBeVisible())
  expect(screen.queryByText(message)).not.toBeInTheDocument()
})

test.each([
  ['권한이 회수되면', 403, 'FORBIDDEN', '접근 권한이 없습니다.'],
  ['할당이 빠지면', 404, 'NOT_FOUND', '프로젝트 또는 회차를 찾을 수 없습니다.'],
] as const)('연결이 끊긴 사이 %s 읽어 둔 회차 목록을 다시 보이지 않는다', async (_, status, code, message) => {
  let denied = false
  let held: ReturnType<typeof holdRequest> | null = null
  server.use(
    http.get(path + '/execution-view', async ({ request }): Promise<Response> => {
      const screen = new URL(request.url).searchParams.get('screen') === 'S6' ? 'S6' : 'S4'
      await held?.waitForRelease()
      if (denied) return refusal(code, status)
      return HttpResponse.json<ExecutionView>({
        ...streamPosition,
        canWriteRounds: true,
        screen,
        rounds: [{ ...row, cases: [detailCase] }],
      })
    }),
  )
  const { input, router } = show('/rounds')
  await input.click(await screen.findByRole('link', { name: '12회차 · 배포' }))
  expect(await screen.findByText(tc.name)).toBeVisible()
  denied = true
  returnToTab()
  expect(await screen.findByText(message)).toBeVisible()

  // 목록의 답이 오기 전에도 읽어 둔 행을 보이지 않는다.
  held = holdRequest()
  act(() => router.history.back())
  await held.started
  expect(screen.queryByRole('link', { name: '12회차 · 배포' })).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByText(message)).toBeVisible()
})

test('없는 회차 번호를 열어도 읽어 둔 회차 목록은 남는다', async () => {
  server.use(views())
  const { queryClient, router } = show('/rounds')
  await screen.findByRole('link', { name: '12회차 · 배포' })
  act(() => router.history.push('/rounds/99?project=QA'))
  expect(await screen.findByText('프로젝트 또는 회차를 찾을 수 없습니다.')).toBeVisible()
  expect(queryClient.getQueryData(['rounds', user.id, project.id, 'list', ''])).toBeDefined()
})

const colleague = { userId: projectB.id, email: 'other@example.org' }
const changedDefaults = { ...data, defaultsRevision: 2, sutUrls: { web: 'https://changed.example.org' } }
const retryButton = () => screen.findByRole('button', { name: '다시 시도' })

test.each([
  ['담당자 제외', { ...data, assigneeCandidates: [colleague] }],
  ['TC 제외', { ...data, cases: [] }],
  ['기본 SUT 변경', changedDefaults],
] satisfies [string, RoundOptions][])(
  '응답 유실 후 %s 자동 반영과 무관하게 원래 본문과 키를 재전송한다',
  async (change, next) => {
    let options: RoundOptions = data
    const sent: { key: string | null; body: unknown }[] = []
    server.use(
      http.get(path + '/round-options', () => HttpResponse.json(options)),
      http.post(path + '/rounds', async ({ request }) => {
        sent.push({ key: request.headers.get('Idempotency-Key'), body: await request.json() })
        return sent.length === 1 ? HttpResponse.error() : refusal('UNAVAILABLE', 503)
      }),
    )
    const { input, queryClient } = show('/rounds/new')
    await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
    await input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
    await input.click(submit())
    await retryButton()
    options = next
    await act(() => queryClient.invalidateQueries({ queryKey: ['round-options'] }))
    await screen.findByText(change === '기본 SUT 변경' ? /기본 SUT가 변경/ : /더 이상 선택할 수 없어/)
    await input.click(await retryButton())
    await retryButton()
    expect(screen.getByRole('heading', { name: '회차 만들기' })).toHaveFocus()
    await input.click(submit())
    await retryButton()
    expect(sent[0]!.key).toBeTruthy()
    expect(sent[0]!.body).toMatchObject({ assigneeIds: [user.id], tcIds: [tc.tcId], defaultsRevision: 1 })
    expect(sent).toEqual([sent[0], sent[0], sent[0]])
  },
)

test('재전송이 거절되면 자동으로 정리한 선택과 새 키를 쓴다', async () => {
  const sent: { key: string | null; body: unknown }[] = []
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(sent.length ? { ...data, cases: [] } : data)),
    http.post(path + '/rounds', async ({ request }) => {
      sent.push({ key: request.headers.get('Idempotency-Key'), body: await request.json() })
      return sent.length === 1 ? HttpResponse.error() : refusal('NOT_FOUND', 404)
    }),
  )
  const { input } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
  await input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
  await input.click(submit())
  await input.click(await retryButton())
  await screen.findByText(/더 이상 선택할 수 없어/)
  await input.click(submit())
  await waitFor(() => expect(sent).toHaveLength(3))
  expect(sent[1]).toEqual(sent[0])
  expect(sent[2]!.key).toBeTruthy()
  expect(sent[2]!.key).not.toBe(sent[1]!.key)
  expect(sent[2]!.body).toMatchObject({ tcIds: [] })
})

function scrollPastCreateNotice(main: HTMLElement, notice: string) {
  const bounds = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    if (this === main) return new DOMRect(0, 0, 640, 450)
    return new DOMRect(0, this.textContent?.includes(notice) ? -100 : 120, 640, 40)
  })
  onTestFinished(() => bounds.mockRestore())
  main.scrollTop = 300
}

test('회차 만들기 응답을 기다리는 중에 옵션이 바뀌어도 현재 실패 안내를 보인다', async () => {
  const request = holdRequest()
  let canWriteRounds = true
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json({ ...data, canWriteRounds })),
    http.post(path + '/rounds', async () => {
      await request.waitForRelease()
      return refusal('INVALID_PAYLOAD', 422)
    }),
  )
  const { input, queryClient } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
  await input.click(submit())
  await request.started
  const main = screen.getByRole('main')
  scrollPastCreateNotice(main, '회차를 만들 권한이 없습니다.')
  canWriteRounds = false
  await act(() => queryClient.refetchQueries({ queryKey: ['round-options', user.id, project.id] }))
  expect(await screen.findByRole('alert')).toBeVisible()
  expect(main.scrollTop).toBe(300)
  request.release()
  await waitFor(() => expect(main.scrollTop).toBeLessThan(300))
})

test('처음부터 회차를 만들 권한이 없으면 안내를 보이되 본문을 스크롤하지 않는다', async () => {
  const hold = holdRequest()
  server.use(
    http.get(path + '/round-options', async () => {
      await hold.waitForRelease()
      return HttpResponse.json({ ...data, canWriteRounds: false })
    }),
  )
  show('/rounds/new')
  const main = await screen.findByRole('main')
  scrollPastCreateNotice(main, '회차를 만들 권한이 없습니다.')
  hold.release()

  expect(await screen.findByText('회차를 만들 권한이 없습니다.')).toBeVisible()
  expect(main.scrollTop).toBe(300)
})

test.each(['허용', '거절', '조회 실패'] as const)('쓰기 거절 후 옵션 재조회(%s)를 반영한다', async (result) => {
  const keys: (string | null)[] = []
  server.use(
    http.get(path + '/round-options', () => {
      if (!keys.length) return HttpResponse.json(data)
      return result === '조회 실패'
        ? refusal('UNAVAILABLE', 503)
        : HttpResponse.json({ ...data, canWriteRounds: result === '허용' })
    }),
    http.post(path + '/rounds', ({ request }) => {
      keys.push(request.headers.get('Idempotency-Key'))
      screen.getByRole('main').scrollTop = 300
      return refusal('FORBIDDEN', 403)
    }),
  )
  const { input } = show('/rounds/new')
  const version = await screen.findByLabelText('SUT 버전')
  const main = screen.getByRole('main')
  const notice = {
    허용: '회차 만들기 요청이 거절되었습니다. 다시 시도하세요.',
    거절: '회차를 만들 권한이 없습니다.',
    '조회 실패': '회차 정보를 불러오지 못했습니다.',
  }[result]
  scrollPastCreateNotice(main, notice)
  await input.type(version, 'v1')
  await input.click(submit())
  await waitFor(() => expect(keys).toHaveLength(1))
  if (result === '조회 실패') await retryButton()
  if (result === '거절') {
    await screen.findByText('회차를 만들 권한이 없습니다.')
    expect(screen.queryByText(/회차 만들기 요청이 거절/)).toBeNull()
  }
  if (result === '허용') await screen.findByText('회차 만들기 요청이 거절되었습니다. 다시 시도하세요.')
  await waitFor(() => expect(submit()).toHaveAttribute('aria-disabled', String(result !== '허용')))
  await waitFor(() => expect(main.scrollTop).toBe(200))
  expect(version).toHaveValue('v1')
  if (result === '거절') fireEvent.submit(version.closest('form')!)
  else {
    version.focus()
    await input.keyboard('{Enter}')
  }
  if (result === '허용') {
    await waitFor(() => expect(keys).toHaveLength(2))
    expect(keys[1]).not.toBe(keys[0])
  } else {
    await input.click(submit())
    expect(keys).toHaveLength(1)
  }
})

test('직접 입력은 최신 기본 주소로 시작하고 수정한 주소는 기본값이 없어져도 보존한다', async () => {
  let options: RoundOptions = data
  server.use(http.get(path + '/round-options', () => HttpResponse.json(options)))
  const { input, queryClient } = show('/rounds/new')
  const select = await screen.findByRole('combobox', { name: 'SUT 주소' })
  const refresh = () => act(() => queryClient.invalidateQueries({ queryKey: ['round-options'] }))
  const address = () => screen.getByRole('textbox', { name: 'SUT 주소' })
  options = changedDefaults
  await refresh()
  await screen.findByText(changedDefaults.sutUrls.web)
  await input.click(select)
  await input.click(await screen.findByRole('option', { name: '직접 입력' }))
  expect(address()).toHaveValue(changedDefaults.sutUrls.web)
  options = { ...data, cases: [{ ...data.cases[0]!, name: '갱신된 후보' }] }
  await refresh()
  await screen.findByText('갱신된 후보')
  expect(address()).toHaveValue(changedDefaults.sutUrls.web)
  await input.click(select)
  await input.click(await screen.findByRole('option', { name: '프로젝트 기본값' }))
  options = { ...data, defaultsRevision: 3, sutUrls: { web: 'https://new.example.org' } }
  await refresh()
  await screen.findByText('https://new.example.org')
  await input.click(select)
  await input.click(await screen.findByRole('option', { name: '직접 입력' }))
  expect(address()).toHaveValue('https://new.example.org')
  await input.type(address(), '/custom')
  await input.click(select)
  await input.click(await screen.findByRole('option', { name: '프로젝트 기본값' }))
  options = { ...data, defaultsRevision: 4, sutUrls: null }
  await refresh()
  await waitFor(() => expect(select).toHaveTextContent('직접 입력'))
  expect(address()).toHaveValue('https://new.example.org/custom')
  await input.click(screen.getByRole('button', { name: 'SUT 추가' }))
  await input.click(screen.getByRole('button', { name: 'SUT 1 삭제' }))
  expect(screen.getByLabelText('SUT 이름')).toHaveFocus()
  await input.click(screen.getByRole('button', { name: 'SUT 1 삭제' }))
  expect(screen.getByRole('button', { name: 'SUT 추가' })).toHaveFocus()
})

test('담당자와 TC가 차례로 제외되면 직접 편집할 때까지 두 안내를 유지한다', async () => {
  let options: RoundOptions = { ...data, assigneeCandidates: [...team, colleague] }
  server.use(http.get(path + '/round-options', () => HttpResponse.json(options)))
  const { input, queryClient } = show('/rounds/new')
  await input.click(await screen.findByRole('checkbox', { name: colleague.email }))
  await input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
  for (const next of [data, { ...data, cases: [] }]) {
    options = next
    await act(() => queryClient.invalidateQueries({ queryKey: ['round-options'] }))
    await screen.findByText(/더 이상 선택할 수 없어/)
  }
  await screen.findByText('TC가 없습니다.')
  const notice = screen.getByText(/더 이상 선택할 수 없어/)
  expect(notice).toHaveTextContent(colleague.email)
  expect(notice).toHaveTextContent(tc.tcKey)
  await input.type(screen.getByLabelText('SUT 버전'), 'v')
  expect(notice).not.toBeInTheDocument()
})

test('버전 Enter 제출 실패 시 원래 칸으로 초점을 돌리되 이동한 초점은 유지한다', async () => {
  const held = [holdRequest(), holdRequest()]
  let count = 0
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(data)),
    http.post(path + '/rounds', async () => {
      await held[count++]!.waitForRelease()
      return refusal('UNAVAILABLE', 503)
    }),
  )
  const { input } = show('/rounds/new')
  const version = await screen.findByLabelText('SUT 버전')
  await input.type(version, 'v1')
  const cancel = screen.getByRole('link', { name: '취소' })
  for (const [index, hold] of held.entries()) {
    await input.keyboard('{Enter}')
    await hold.started
    // 브라우저에서 fieldset을 비활성화하면 입력 칸이 초점을 잃는다.
    version.blur()
    if (index) cancel.focus()
    hold.release()
    await retryButton()
    expect(index ? cancel : version).toHaveFocus()
  }
})

test('본인이 후보에 없으면 직접 지정해야 하고 생성 후 기존 목록을 갱신하며 재진입 시 이전 후보를 숨긴다', async () => {
  const hold = holdRequest()
  let saved = false
  server.use(
    http.get(path + '/round-options', async () => {
      if (saved) await hold.waitForRelease()
      return HttpResponse.json({ ...data, assigneeCandidates: saved ? team : [colleague] })
    }),
    http.get(path + '/execution-view', ({ request }) => {
      const detail = new URL(request.url).searchParams.get('screen') === 'S6'
      return HttpResponse.json<ExecutionView>({
        ...streamPosition,
        canWriteRounds: true,
        screen: detail ? 'S6' : 'S4',
        rounds: detail ? [{ ...row, cases: [detailCase] }] : saved ? [row] : [],
      })
    }),
    http.post(path + '/rounds', () => {
      saved = true
      return HttpResponse.json(created, { status: 201 })
    }),
  )
  const client = new QueryClient()
  client.setQueryDefaults(['rounds'], { staleTime: Infinity })
  const { input } = show('/rounds', client)
  await screen.findByText('회차가 없습니다.')
  await input.click(screen.getByRole('link', { name: '새 회차' }))
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
  const other = screen.getByRole('checkbox', { name: colleague.email })
  expect(other).not.toBeChecked()
  await input.click(submit())
  expect(screen.getByText('회차 담당자를 한 명 이상 선택하세요.')).toBeVisible()
  expect(saved).toBe(false)
  await input.click(other)
  await input.click(submit())
  await backToList(input)
  await screen.findByRole('link', { name: '12회차 · 배포' })
  await input.click(screen.getByRole('link', { name: '새 회차' }))
  try {
    await hold.started
    await screen.findByText('불러오는 중')
    expect(screen.queryByText(colleague.email)).toBeNull()
  } finally {
    hold.release()
  }
  await screen.findByText(user.email + ' (나)')
})

test('전체 선택은 보이는 TC만 고르고 풀며 숨은 선택을 두고 추가됨 TC는 세지 않는다', async () => {
  const added = data.cases[0]!
  const cases = [
    added,
    { ...added, tcId: 'cccccccc-0000-4000-8000-000000000008', tcKey: 'QA-008', name: '결제' },
    { ...added, tcId: 'cccccccc-0000-4000-8000-000000000009', tcKey: 'QA-009', name: '검색' },
  ]
  server.use(
    views(),
    http.get(path + '/round-options', () => HttpResponse.json<RoundOptions>({ ...data, cases })),
  )
  const { input } = show('/rounds/12')
  await input.click(await screen.findByRole('button', { name: 'TC 추가' }))
  const dialog = within(await screen.findByRole('dialog'))
  const search = await dialog.findByRole('searchbox')
  const all = () => dialog.getByRole('checkbox', { name: '보이는 TC 모두 선택' })
  const box = (name: string) => dialog.getByRole('checkbox', { name })

  await input.click(box('QA-008 결제'))
  expect(all()).toBePartiallyChecked()
  await input.type(search, 'QA-009')
  expect(all()).not.toBeChecked()
  await input.click(all())
  expect(all()).toBeChecked()
  expect(dialog.getByText('TC 2개 선택')).toBeVisible()
  await input.click(all())
  expect(dialog.getByText('TC 1개 선택')).toBeVisible()
  await input.clear(search)
  expect(box('QA-008 결제')).toBeChecked()

  // 일부만 골랐을 때 누르면 보이는 TC를 모두 고른다.
  await input.click(all())
  expect(box('QA-009 검색')).toBeChecked()
  expect(dialog.getByText('TC 2개 선택')).toBeVisible()
  await input.type(search, added.tcKey)
  expect(all()).toBeDisabled()
  expect(all()).not.toBeChecked()
})

test('TC 목록의 범위 선택은 가려진 TC와 추가됨 TC를 두고, 검색을 바꾸면 기준을 지운다', async () => {
  const added = data.cases[0]!
  const more = (digit: number, name: string) => ({
    ...added,
    tcId: `cccccccc-0000-4000-8000-00000000000${digit}`,
    tcKey: `QA-00${digit}`,
    name,
  })
  const cases = [added, more(7, '결제 승인'), more(8, '검색'), more(9, '결제 취소')]
  server.use(
    views(),
    http.get(path + '/round-options', () => HttpResponse.json<RoundOptions>({ ...data, cases })),
  )
  const { input } = show('/rounds/12')
  await input.click(await screen.findByRole('button', { name: 'TC 추가' }))
  const dialog = within(await screen.findByRole('dialog'))
  const search = await dialog.findByRole('searchbox')
  const box = (name: string) => dialog.getByRole('checkbox', { name })
  const shiftClick = async (name: string) => {
    await input.keyboard('{Shift>}')
    await input.click(box(name))
    await input.keyboard('{/Shift}')
  }

  await input.type(search, '결제')
  await input.click(box('QA-007 결제 승인'))
  await shiftClick('QA-009 결제 취소')
  expect(dialog.getByText('TC 2개 선택')).toBeVisible()
  await input.clear(search)
  expect(box('QA-008 검색')).not.toBeChecked()

  // 검색이 바뀌어 기준이 없으므로 누른 것만 푼다.
  await shiftClick('QA-007 결제 승인')
  expect(box('QA-009 결제 취소')).toBeChecked()
  expect(dialog.getByText('TC 1개 선택')).toBeVisible()
  await shiftClick('QA-009 결제 취소')
  expect(dialog.getByText('TC 0개 선택')).toBeInTheDocument()
})

test.each([401, 403, 429])(
  'TC 추가는 검색 변경과 재시도 거절(%i) 뒤에도 같은 선택과 키로 재시도한다',
  async (status) => {
    const requests: unknown[] = []
    let saved = false
    server.use(
      http.get(path + '/round-options', () => HttpResponse.json(data)),
      http.get(path + '/execution-view', ({ request }) =>
        HttpResponse.json<ExecutionView>({
          ...streamPosition,
          screen: new URL(request.url).searchParams.get('screen') === 'S6' ? 'S6' : 'S4',
          canWriteRounds: true,
          rounds: [
            {
              ...row,
              tcCount: saved ? 2 : 1,
              cases: saved ? [detailCase, { ...data.cases[1]!, attempts: [] }] : [detailCase],
            },
          ],
        }),
      ),
      http.post(endpoint('/rounds/' + row.roundId + '/cases'), async ({ request }) => {
        expect(request.headers.get('X-QA-User')).toBe(user.id)
        const body = await request.json()
        expect(body).toEqual({ tcIds: [projectB.id] })
        requests.push([request.headers.get('Idempotency-Key'), body])
        if (requests.length === 1) return HttpResponse.error()
        if (requests.length === 2)
          return refusal(status === 403 ? 'FORBIDDEN' : status === 401 ? 'UNAUTHORIZED' : 'RATE_LIMITED', status)
        saved = true
        return HttpResponse.json({ added: [], existing: [projectB.id] })
      }),
    )
    const { input } = show('/rounds/12')
    const trigger = await screen.findByRole('button', { name: 'TC 추가' })
    await input.click(trigger)
    const dialog = within(await screen.findByRole('dialog'))
    const search = await dialog.findByRole('searchbox')
    expect(search).toHaveFocus()
    const boxes = dialog.getAllByRole('checkbox', { name: /^QA-/ })
    expect(boxes[1]).toBeDisabled()
    expect(boxes[1]).toBeChecked()
    expect(dialog.getByText('TC 0개 선택')).toBeVisible()
    expect(dialog.getByRole('button', { name: 'TC 추가' })).toHaveAttribute('aria-disabled', 'true')
    await input.type(search, tc.tcKey)
    expect(dialog.queryByText('추가할 TC를 선택하세요.')).toBeNull()
    await input.clear(search)
    await input.click(dialog.getAllByRole('checkbox', { name: /^QA-/ })[0]!)
    await input.type(search, tc.tcKey + '{Enter}')
    expect(requests).toHaveLength(0)
    await input.clear(search)
    expect(dialog.getAllByRole('checkbox', { name: /^QA-/ })[0]).toBeChecked()
    await input.click(dialog.getByRole('button', { name: 'TC 추가' }))
    await input.click(await dialog.findByRole('button', { name: '다시 시도' }))
    await dialog.findByRole('button', { name: '다시 시도' })
    expect(dialog.getByText('저장 결과를 확인하지 못했습니다. 다시 시도하세요.')).toBeVisible()
    await input.click(dialog.getByRole('button', { name: '다시 시도' }))
    expect(await screen.findByText('고른 TC는 이미 모두 추가돼 있습니다.')).toBeVisible()
    expect(await screen.findByText('로그아웃')).toBeVisible()
    expect(requests).toEqual(Array(3).fill(requests[0]))
    await waitFor(() => expect(trigger).toHaveFocus())
  },
)

test('TC 추가 결과는 추가한 수와 있던 수를 알리고 다른 회차로 가면 닫힌다', async () => {
  const next = runRound({ roundId: projectB.id, roundNo: 13, name: '다음 배포', cases: [detailCase] })
  server.use(
    http.get(path + '/execution-view', ({ request }) => {
      const params = new URL(request.url).searchParams
      const selected = params.get('roundId') === next.roundId || params.get('search') === '13' ? next : row
      return HttpResponse.json<ExecutionView>({
        ...streamPosition,
        canWriteRounds: true,
        screen: params.get('screen') === 'S6' ? 'S6' : 'S4',
        rounds: [{ ...selected, cases: [detailCase] }],
      })
    }),
    http.get(path + '/round-options', () => HttpResponse.json(data)),
    http.post(endpoint('/rounds/' + row.roundId + '/cases'), () =>
      HttpResponse.json({ added: [projectB.id], existing: [tc.tcId] }),
    ),
  )
  const { input, router } = show('/rounds/12')
  await input.click(await screen.findByRole('button', { name: 'TC 추가' }))
  const dialog = within(await screen.findByRole('dialog'))
  await input.click(await dialog.findByRole('checkbox', { name: /QA-002/ }))
  await input.click(dialog.getByRole('button', { name: 'TC 추가' }))
  const result = await screen.findByText('TC 1개를 추가했습니다. 1개는 이미 있습니다.')
  expect(result).toBeVisible()
  act(() => void toast('별도 알림'))
  await act(() => router.navigate({ to: '/rounds/$no', params: { no: '13' }, search: { project: 'QA' } }))
  expect(await screen.findByRole('heading', { name: '다음 배포' })).toBeVisible()
  await waitFor(() => expect(result).not.toBeInTheDocument())
  expect(screen.getByText('별도 알림')).toBeVisible()
})

test('명단 충돌은 최신 담당자를 보여 주고 다시 저장해야 반영한다', async () => {
  const next = { userId: projectB.id, email: 'next@example.org' }
  const bodies: unknown[] = []
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json({ ...data, assigneeCandidates: [...team, next] })),
    http.get(path + '/execution-view', ({ request }) =>
      HttpResponse.json<ExecutionView>({
        ...streamPosition,
        screen: new URL(request.url).searchParams.get('screen') === 'S6' ? 'S6' : 'S4',
        canWriteRounds: true,
        rounds: [
          { ...row, cases: [], assignees: bodies.length ? [next] : team, assigneeVersion: bodies.length ? 2 : 1 },
        ],
      }),
    ),
    http.put(endpoint('/rounds/' + row.roundId + '/assignees'), async ({ request }) => {
      bodies.push(await request.json())
      if (bodies.length === 1) return refusal('ASSIGNEES_CHANGED', 409)
      return HttpResponse.json({ roundId: row.roundId, assignees: [next, ...team], assigneeVersion: 3, version: 3 })
    }),
  )
  const { input, router } = show('/rounds/12')
  await input.click(await screen.findByRole('button', { name: '담당자 변경' }))
  const dialog = within(await screen.findByRole('dialog'))
  const me = user.email + ' (나)'
  expect(await dialog.findByRole('checkbox', { name: me })).toBeDisabled()
  expect(dialog.getByRole('button', { name: '저장' })).toHaveAttribute('aria-disabled', 'true')
  await input.click(await dialog.findByRole('checkbox', { name: next.email }))
  await input.click(dialog.getByRole('button', { name: '저장' }))
  await dialog.findByText(/최신 명단을 다시 확인/)
  expect(bodies).toHaveLength(1)
  expect(dialog.getByRole('checkbox', { name: me })).not.toBeChecked()
  expect(dialog.getByRole('checkbox', { name: next.email })).toBeChecked()
  expect(dialog.getByRole('button', { name: '저장' })).toHaveAttribute('aria-disabled', 'true')
  await input.click(dialog.getByRole('checkbox', { name: me }))
  await input.click(dialog.getByRole('button', { name: '저장' }))
  const result = await screen.findByText('회차 담당자를 변경했습니다.')
  expect(bodies[1]).toEqual({ expectedAssigneeVersion: 2, assigneeIds: [next.userId, user.id] })
  await act(() => router.navigate({ to: '/rounds', search: { project: 'QA' } }))
  expect(await screen.findByRole('link', { name: '12회차 · 배포' })).toBeVisible()
  await waitFor(() => expect(result).not.toBeInTheDocument())
})

test('확정된 회차는 쓰기 권한보다 확정 사유를 먼저 설명한다', async () => {
  server.use(
    http.get(path + '/execution-view', () =>
      HttpResponse.json<ExecutionView>({
        ...streamPosition,
        screen: 'S6',
        canWriteRounds: false,
        rounds: [
          { ...row, phase: 'finalized', cases: [], assigneeReplacement: 'account_disabled', assigneeVersion: 2 },
        ],
      }),
    ),
  )
  show('/rounds/12')
  await screen.findByText(/비활성화되어/)
  for (const name of ['TC 추가', '담당자 변경']) {
    const button = screen.getByRole('button', { name })
    if (name === '담당자 변경') expect(button).toHaveAttribute('aria-disabled', 'true')
    else expect(button).toBeDisabled()
    expect(button).toHaveAccessibleDescription(/확정/)
  }
})

test.each([401, 403, 429])('생성 결과가 불확실하면 재시도 거절(%i) 뒤에도 최초 요청을 유지한다', async (status) => {
  const sent: unknown[] = []
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(sent.length ? changedDefaults : data)),
    http.post(path + '/rounds', async ({ request }) => {
      sent.push([request.headers.get('Idempotency-Key'), await request.json()])
      return sent.length === 2
        ? refusal(status === 403 ? 'FORBIDDEN' : status === 401 ? 'UNAUTHORIZED' : 'RATE_LIMITED', status)
        : HttpResponse.error()
    }),
  )
  const { input } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1{Enter}')
  await input.click(await retryButton())
  await input.click(await retryButton())
  await waitFor(() => expect(sent).toHaveLength(3))
  expect(sent[2]).toEqual(sent[0])
})

test('저장 중에는 닫히지 않고 확정 거절 뒤에는 두 버튼에 확정 사유가 연결된다', async () => {
  const hold = holdRequest()
  server.use(
    views(),
    http.get(path + '/round-options', () => HttpResponse.json(data)),
    http.post(endpoint('/rounds/' + row.roundId + '/cases'), async () => {
      await hold.waitForRelease()
      return refusal('ROUND_FROZEN', 409)
    }),
  )
  const { input } = show('/rounds/12')
  await input.click(await screen.findByRole('button', { name: 'TC 추가' }))
  const dialog = within(await screen.findByRole('dialog'))
  await input.click(await dialog.findByRole('checkbox', { name: /QA-002/ }))
  await input.click(dialog.getByRole('button', { name: 'TC 추가' }))
  try {
    await hold.started
    await input.keyboard('{Escape}')
    expect(dialog.getByRole('button', { name: '취소' })).toBeDisabled()
    expect(screen.getByRole('dialog')).toBeVisible()
  } finally {
    hold.release()
  }
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  for (const name of ['TC 추가', '담당자 변경']) {
    const button = screen.getByRole('button', { name })
    if (name === '담당자 변경') expect(button).toHaveAttribute('aria-disabled', 'true')
    else expect(button).toBeDisabled()
    expect(button).toHaveAccessibleDescription(/확정/)
  }
  await waitFor(() => expect(screen.getByRole('heading', { name: 'TC 목록' })).toHaveFocus())
})

test('사라진 TC는 선택에서 빼고 결과를 모르는 요청을 닫을 때 상세를 갱신한다', async () => {
  const requests: unknown[] = []
  let latest = data
  const reads: string[] = []
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(latest)),
    http.get(path + '/execution-view', ({ request }) => {
      const screen = new URL(request.url).searchParams.get('screen') === 'S6' ? 'S6' : 'S4'
      reads.push(screen)
      return HttpResponse.json<ExecutionView>({
        ...streamPosition,
        screen,
        canWriteRounds: true,
        rounds: [{ ...row, cases: [detailCase] }],
      })
    }),
    http.post(endpoint('/rounds/' + row.roundId + '/cases'), async ({ request }) => {
      requests.push([request.headers.get('Idempotency-Key'), await request.json()])
      return HttpResponse.error()
    }),
  )
  const { input, queryClient } = show('/rounds')
  await input.click(await screen.findByRole('link', { name: '12회차 · 배포' }))
  await input.click(await screen.findByRole('button', { name: 'TC 추가' }))
  const dialog = within(await screen.findByRole('dialog'))
  await input.click(await dialog.findByRole('checkbox', { name: /QA-002/ }))
  await input.click(dialog.getByRole('button', { name: 'TC 추가' }))
  await retryButton()
  latest = { ...data, cases: [data.cases[0]!] }
  await act(() => queryClient.invalidateQueries({ queryKey: ['round-options'] }))
  await dialog.findByText(/제외했습니다.*QA-002/)
  expect(dialog.getByText('TC 0개 선택')).toBeVisible()
  expect(dialog.queryByText('추가할 TC를 선택하세요.')).toBeNull()
  await input.click(await retryButton())
  await retryButton()
  expect(requests).toEqual([requests[0], requests[0]])
  reads.length = 0
  await input.keyboard('{Escape}')
  await waitFor(() => expect(reads).toContain('S6'))
})

test('후보 접근이 회수되면 창 제목으로 초점을 옮긴다', async () => {
  server.use(
    views(),
    http.get(path + '/round-options', () => HttpResponse.json(data)),
  )
  const { input, queryClient } = show('/rounds/12')
  await input.click(await screen.findByRole('button', { name: 'TC 추가' }))
  await screen.findByRole('searchbox')
  server.use(http.get(path + '/round-options', () => refusal('FORBIDDEN', 403)))
  await act(() => queryClient.invalidateQueries({ queryKey: ['round-options'] }))
  await waitFor(() => expect(screen.getByRole('heading', { name: '회차에 TC 추가' })).toHaveFocus())
})

test('결과를 모르는 요청 후 선택을 바꾸고 닫아도 상세와 돌아간 목록의 TC 수를 갱신한다', async () => {
  let saved = false
  let listReads = 0
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(data)),
    http.get(path + '/execution-view', ({ request }) => {
      const screen = new URL(request.url).searchParams.get('screen') === 'S6' ? 'S6' : 'S4'
      if (screen === 'S4') listReads++
      const cases = saved ? data.cases.map((entry) => ({ ...entry, attempts: [] })) : [detailCase]
      return HttpResponse.json<ExecutionView>({
        ...streamPosition,
        screen,
        canWriteRounds: true,
        rounds: [{ ...row, cases, tcCount: cases.length }],
      })
    }),
    http.post(endpoint('/rounds/' + row.roundId + '/cases'), () => {
      saved = true
      return HttpResponse.error()
    }),
  )
  const { input } = show('/rounds')
  await input.click(await screen.findByRole('link', { name: '12회차 · 배포' }))
  await input.click(await screen.findByRole('button', { name: 'TC 추가' }))
  const dialog = within(await screen.findByRole('dialog'))
  const box = await dialog.findByRole('checkbox', { name: /QA-002/ })
  await input.click(box)
  await input.click(dialog.getByRole('button', { name: 'TC 추가' }))
  await retryButton()
  await input.click(box)
  const before = listReads
  await input.click(dialog.getByRole('button', { name: '취소' }))
  await screen.findByText('로그아웃')
  expect(listReads).toBe(before)
  await backToList(input)
  expect(await screen.findByRole('cell', { name: '2' })).toBeVisible()
})

test('상세 접근을 잃어 TC 추가 창이 닫히면 접근 안내로 초점을 옮긴다', async () => {
  server.use(
    views(),
    http.get(path + '/round-options', () => HttpResponse.json(data)),
  )
  const { input, queryClient } = show('/rounds/12')
  await input.click(await screen.findByRole('button', { name: 'TC 추가' }))
  await screen.findByRole('searchbox')
  server.use(http.get(path + '/execution-view', () => refusal('FORBIDDEN', 403)))
  await act(() => queryClient.invalidateQueries({ queryKey: ['rounds'] }))
  const notice = await screen.findByText('접근 권한이 없습니다.')
  await waitFor(() => expect(document.activeElement).not.toBe(document.body))
  expect(document.activeElement).toContainElement(notice)
})

test('첫 TC를 선택하면 안내 자리를 유지하고 버튼 설명을 해제한다', async () => {
  server.use(
    views(),
    http.get(path + '/round-options', () => HttpResponse.json(data)),
  )
  const { input } = show('/rounds/12')
  await input.click(await screen.findByRole('button', { name: 'TC 추가' }))
  const dialog = within(await screen.findByRole('dialog'))
  const hint = await dialog.findByText('추가할 TC를 선택하세요.')
  const button = dialog.getByRole('button', { name: 'TC 추가' })
  expect(button).toHaveAccessibleDescription(hint.textContent)
  await input.click(dialog.getByRole('checkbox', { name: /QA-002/ }))
  expect(hint).toBeInTheDocument()
  expect(hint).toBeEmptyDOMElement()
  expect(button).not.toHaveAccessibleDescription()
})

test.each(sessions)('회차 만들기가 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, user, session)
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(data)),
    http.post(path + '/rounds', deny),
  )
  const { input } = show('/rounds/new')
  await input.type(await screen.findByLabelText('SUT 버전'), 'v1')
  await input.click(submit())
  await check('회차 만들기 요청이 거절되었습니다. 다시 시도하세요.')
  if (session === '서버 오류' || session === '조회 실패') {
    expect(screen.getByLabelText('SUT 버전')).toHaveValue('v1')
    expect(submit()).toBeEnabled()
  }
})

test.each(sessionsWithExpiry.flatMap((session) => ['TC 추가', '담당자 변경'].map((action) => ({ action, session }))))(
  '$action 요청이 거절되면 세션을 확인한다 · $session',
  async ({ session, action }) => {
    const { deny, check } = forbidWrite(server, user, session)
    const adding = action === 'TC 추가'
    const next = { userId: projectB.id, email: 'second@example.org' }
    server.use(
      views(),
      http.get(path + '/round-options', () =>
        HttpResponse.json<RoundOptions>({ ...data, assigneeCandidates: [...team, next] }),
      ),
      adding
        ? http.post(endpoint('/rounds/' + row.roundId + '/cases'), deny)
        : http.put(endpoint('/rounds/' + row.roundId + '/assignees'), deny),
    )
    const { input } = show('/rounds/12')
    await input.click(await screen.findByRole('button', { name: action }))
    const dialog = within(await screen.findByRole('dialog'))
    await input.click(await dialog.findByRole('checkbox', { name: adding ? /QA-002/ : next.email }))
    await input.click(dialog.getByRole('button', { name: adding ? action : '저장' }))
    await check('저장 요청이 거절되었습니다. 다시 시도하세요.')
  },
)
