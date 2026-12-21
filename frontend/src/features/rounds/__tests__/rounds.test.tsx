import '@testing-library/jest-dom/vitest'

import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import type { ContractError, ExecutionView, RoundCreated, RoundOptions, RoundView } from '@/api/schema.gen'
import { endpoint, item, project, projectB, setupCatalogServer, show, user } from '@/test/catalog-page'
import { clickTwiceBeforeRender } from '@/test/click-twice-before-render'
import { holdRequest } from '@/test/hold-response'

const server = setupCatalogServer()
const path = endpoint('/projects/' + project.id)
const team = [{ userId: user.id, email: user.email }]
const tc = { tcId: item.id, tcKey: item.key, name: item.name }
const data: RoundOptions = {
  canWriteRounds: true,
  assigneeCandidates: team,
  cases: [
    { ...tc, category: '로그인' },
    { tcId: projectB.id, tcKey: 'QA-002', name: '로그아웃', category: null },
  ],
  defaultsRevision: 1,
  sutUrls: { web: 'https://example.org' },
}
const created: RoundCreated = { roundNo: 12, roundId: project.id, assignees: team, assigneeVersion: 1 }
const row: RoundView = {
  ...created,
  createdByEmail: user.email,
  name: '배포',
  phase: 'in_progress',
  tcCount: 1,
  version: 1,
  sutUrls: { web: 'https://example.org' },
  sutVersion: 'v1',
  createdAt: item.updatedAt,
  lastActivityAt: item.updatedAt,
}
function views() {
  return http.get(path + '/execution-view', ({ request }) => {
    const params = new URL(request.url).searchParams
    if (params.get('screen') === 'S6')
      return HttpResponse.json<ExecutionView>({ canWriteRounds: true, screen: 'S6', rounds: [{ ...row, cases: [tc] }] })
    return HttpResponse.json<ExecutionView>({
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
  await input.click(screen.getByRole('combobox', { name: '분류' }))
  await input.click(await screen.findByRole('option', { name: '분류 없음' }))
  expect(screen.queryByText(tc.name)).toBeNull()
  await input.type(screen.getByRole('searchbox'), 'zzz')
  expect(screen.getByText('TC 1개 선택')).toBeVisible()
  fireEvent.compositionStart(version)
  fireEvent.submit(version.closest('form')!)
  fireEvent.compositionEnd(version)
  await input.click(submit())
  expect(await screen.findByText(/example.org\/2/)).toBeVisible()
  expect(bodies).toHaveLength(1)
  await input.click(submit())
  await waitFor(() => expect(screen.getByRole('heading', { name: '12회차 · 배포' })).toHaveFocus())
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
      HttpResponse.json<ExecutionView>({ canWriteRounds: true, screen: 'S4', rounds: [] }),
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
          canWriteRounds: true,
          screen: 'S4',
          rounds: [{ ...row, roundNo: 112, roundId: item.id }, row],
        })
      }
      calls.push(query.get('roundId') ?? '')
      return HttpResponse.json<ExecutionView>({
        canWriteRounds: true,
        screen: 'S6',
        rounds: [{ ...row, createdByEmail: 'owner@example.org', cases: [], tcCount: 0 }],
      })
    }),
  )
  show('/rounds/12')
  expect(await screen.findByText('회차에 추가된 TC가 없습니다.')).toBeVisible()
  expect(calls.slice(-2)).toEqual(['12', row.roundId])
  expect(screen.getByText('owner@example.org')).toBeVisible()
  expect(screen.getByText(user.email)).toBeVisible()
})

test('조회에 실패한 뒤 재시도하면 읽기 전용 목록과 생성 제한 사유가 표시된다', async () => {
  let available = false
  server.use(
    http.get(path + '/execution-view', (): Response =>
      available
        ? HttpResponse.json<ExecutionView>({ canWriteRounds: false, screen: 'S4', rounds: [] })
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

function failure(status: number, code: string) {
  return HttpResponse.json<ContractError>({ code, reason: code, retryable: status === 503 }, { status })
}

test('숫자 검색 주소로 들어가 상세의 회차 목록 링크로 돌아와도 검색과 행 초점이 남는다', async () => {
  server.use(views())
  const { input } = show('/rounds?q=12')
  const link = await screen.findByRole('link', { name: '12회차 · 배포' })
  expect(screen.getByRole('searchbox')).toHaveValue('12')
  await input.click(link)
  await screen.findByText(tc.name)
  await input.click(screen.getByRole('link', { name: '회차 목록' }))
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
      return failure(503, 'UNAVAILABLE')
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
  server.use(http.get(endpoint('/projects'), () => failure(503, 'UNAVAILABLE')))
  await act(() => queryClient.invalidateQueries({ queryKey: ['projects'] }))
  await screen.findByText('프로젝트 목록을 불러오지 못했습니다.')
  expect(screen.getByLabelText('SUT 버전')).toHaveValue('v1')
  await input.click(retry)
  await waitFor(() => expect(keys).toHaveLength(2))
  expect(keys[0]).toBeTruthy()
  expect(keys[1]).toBe(keys[0])
})

test('담당자와 TC가 사라지면 다시 조회해 빠진 항목을 알리고 새 선택만 제출한다', async () => {
  const colleague = { userId: projectB.id, email: 'colleague@example.org' }
  const bodies: unknown[] = []
  server.use(
    http.get(path + '/round-options', () =>
      HttpResponse.json<RoundOptions>(
        bodies.length ? { ...data, cases: [] } : { ...data, assigneeCandidates: [...team, colleague] },
      ),
    ),
    http.post(path + '/rounds', async ({ request }) => {
      bodies.push(await request.json())
      return failure(404, 'NOT_FOUND')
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
        ? failure(503, 'UNAVAILABLE')
        : access === 'denied'
          ? failure(403, 'SCOPE_DENIED')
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
  server.use(http.get(path + '/execution-view', () => failure(503, 'UNAVAILABLE')))
  await act(() => queryClient.invalidateQueries({ queryKey: ['rounds'] }))
  await screen.findByText(url === '/rounds' ? '목록을 불러오지 못했습니다.' : '회차 상세를 불러오지 못했습니다.')
  expect(screen.getByText(content)).toBeVisible()
  server.use(http.get(path + '/execution-view', () => failure(404, 'NOT_FOUND')))
  await act(() => queryClient.invalidateQueries({ queryKey: ['rounds'] }))
  await screen.findByText('프로젝트 또는 회차를 찾을 수 없습니다.')
  expect(screen.queryByText(content)).toBeNull()
  expect(screen.queryByRole('button', { name: '다시 시도' })).toBeNull()
})
