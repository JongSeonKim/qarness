import '@testing-library/jest-dom/vitest'

import { act, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import type { ExecutionView, InboxItem, RoundView } from '@/api/schema.gen'
import { endpoint, project, setupCatalogServer, show } from '@/test/catalog-page'
import { refusal } from '@/test/contract-error'
import { connectedEnvironment } from '@/test/environment'
import { streamPosition } from '@/test/event-source'
import { holdResponse } from '@/test/hold-response'
import { emptyInbox } from '@/test/inbox'
import { runRound } from '@/test/runs'

const server = setupCatalogServer()

function round(roundNo: number, over: Partial<RoundView> = {}) {
  return runRound({ roundNo, roundId: `ffffffff-0000-4000-8000-0000000000${roundNo}`, ...over })
}

function item(kind: InboxItem['kind'], itemId: string): InboxItem {
  return {
    itemId,
    kind,
    tab: 'inbox',
    grade: 'action_required',
    target: {},
    updatedAt: '2026-12-25T00:00:00Z',
    unread: true,
  }
}

/** 네 줄을 모두 마친 계정이다. `home`은 홈의 읽기마다 부른다. */
function ready(home: () => Partial<ExecutionView> | Response, rounds: () => RoundView[] = () => [round(12)]) {
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([{ ...project, tcCount: 1 }])),
    http.get(endpoint('/me/daemon'), () =>
      HttpResponse.json({ ...connectedEnvironment, setupCompletedAt: '2026-12-24T04:00:00Z' }),
    ),
    http.get(endpoint(`/projects/${project.id}/execution-view`), ({ request }) => {
      const common = { ...streamPosition, canWriteRounds: true }
      if (new URL(request.url).searchParams.get('screen') === 'S4')
        return HttpResponse.json<ExecutionView>({ ...common, screen: 'S4', rounds: rounds() })
      const answer = home()
      if (answer instanceof Response) return answer
      return HttpResponse.json<ExecutionView>({
        ...common,
        screen: 'S3',
        asOf: '2026-12-25T00:00:00Z',
        inbox: emptyInbox.inbox,
        openRoundCount: 0,
        rounds: [],
        ...answer,
      })
    }),
  )
}

const cards = /내 처리할 일|회차/
const card = (name: string) => screen.findByRole('region', { name })

test('체크리스트를 보이는 동안 첫 회차가 생기면 다음에 홈을 열 때부터 홈을 보인다', async () => {
  let created: RoundView[] = []
  ready(
    () => ({}),
    () => created,
  )
  const { queryClient, input, router } = show('/')
  await screen.findByRole('heading', { name: '시작 체크리스트' })

  created = [round(12)]
  await queryClient.invalidateQueries({ queryKey: ['rounds'] })
  await waitFor(() => expect(screen.getAllByRole('img', { name: '완료' })).toHaveLength(4))
  expect(screen.queryByRole('region', { name: cards })).not.toBeInTheDocument()

  await router.navigate({ to: '/rounds' })
  await input.click(await screen.findByRole('link', { name: '홈' }))
  expect(await card('내 처리할 일 0건')).toBeVisible()
  expect(screen.queryByRole('heading', { name: '시작 체크리스트' })).not.toBeInTheDocument()
})

test('홈에 돌아와 다시 읽는 동안에는 읽어 둔 값으로 체크리스트를 보이지 않는다', async () => {
  const answer = holdResponse()
  let created: RoundView[] = []
  ready(
    () => ({}),
    () => created,
  )
  const { input, router } = show('/')
  await screen.findByRole('heading', { name: '시작 체크리스트' })
  // 회차 목록을 읽지 않는 화면이라, 돌아올 때까지 앞서 읽은 빈 목록이 남는다.
  await input.click(screen.getByRole('link', { name: 'Tool' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))

  created = [round(12)]
  server.use(
    http.get(endpoint(`/projects/${project.id}/execution-view`), async () => {
      await answer.pending
    }),
  )
  await input.click(screen.getByRole('link', { name: '홈' }))
  expect(await screen.findByText('시작 상태를 확인하는 중')).toBeVisible()
  expect(screen.queryByRole('heading', { name: '시작 체크리스트' })).not.toBeInTheDocument()

  answer.release()
  expect(await card('내 처리할 일 0건')).toBeVisible()
})

test.each([
  [0, [], null],
  [
    5,
    [item('execution_failed', 'a'), item('wait_stalled', 'b'), item('execution_failed', 'c')],
    '최근 3건 · 판정 없이 끝난 실행 2건 · PC 연결 대기 1건',
  ],
])('처리할 일이 %d건이면 종류별 줄을 건수에 맞춰 적는다', async (count, preview, line) => {
  ready(() => ({ inbox: { actionRequiredCount: count, snoozedCount: 0, preview } }))
  show('/')
  const action = await card(`내 처리할 일 ${count}건`)
  expect(action.querySelector('p')?.textContent ?? null).toBe(line)
  expect(within(action).getByRole('link', { name: '받은 일 열기' })).toHaveAttribute('href', '/inbox')
})

test.each([
  [0, []],
  [2, [round(14), round(13)]],
  [4, [round(14), round(13)]],
])('진행 중인 회차가 %d개면 번호가 큰 둘까지 보인다', async (total, open) => {
  const ended = round(12, { phase: 'awaiting_review' })
  ready(() => ({ rounds: [...open, ended], openRoundCount: total }))
  show('/')
  const running = await card('진행 중인 회차')
  expect(
    within(running)
      .queryAllByRole('progressbar')
      .map((bar) => bar.getAttribute('aria-label')),
  ).toEqual(open.map((row) => `${row.roundNo}회차 · 배포 끝난 TC`))
  expect(within(running).queryByText('진행 중인 회차가 없습니다.') !== null).toBe(total === 0)
  const more = within(running).queryByRole('link', { name: /목록 열기/ })
  if (total > 2) {
    expect(more).toHaveTextContent(`진행 중 ${total}개 · 목록 열기`)
    expect(more).toHaveAttribute('href', '/rounds?project=QA&filter=in_progress')
  } else expect(more).not.toBeInTheDocument()
  // 끝난 TC가 없는 회차는 판정 대신 문장을 둔다.
  expect(within(await card('최근 3회차')).getAllByText('아직 판정이 없습니다.')).toHaveLength(open.length ? 3 : 1)
})

test('상세에서 뒤로 가면 같은 회차를 열었던 카드 링크에 초점이 돌아온다', async () => {
  const selected = round(12)
  ready(() => ({ rounds: [selected], openRoundCount: 1 }))
  const { input, router } = show('/')
  const recent = await card('최근 3회차')
  const link = () =>
    within(screen.getByRole('region', { name: '최근 3회차' })).getByRole('link', { name: '12회차 · 배포' })
  await input.click(within(recent).getByRole('link', { name: '12회차 · 배포' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/rounds/12'))
  act(() => router.history.back())
  await waitFor(() => expect(link()).toHaveFocus())
})

test('홈을 읽지 못하면 카드를 두지 않고, 다시 시도해 읽는다', async () => {
  let fail = true
  ready(() => (fail ? HttpResponse.json({ code: 'INTERNAL', reason: 'Failed', retryable: true }, { status: 500 }) : {}))
  const { input } = show('/')
  expect(await screen.findByRole('alert')).toHaveTextContent('불러오지 못했습니다.')
  expect(screen.queryByRole('region', { name: cards })).not.toBeInTheDocument()

  fail = false
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await card('내 처리할 일 0건')).toBeVisible()
  expect(screen.getByRole('heading', { level: 1, name: '홈' })).toHaveFocus()
})

test.each([403, 503])('홈은 다시 시도에 %i 뒤 버튼이 사라지면 화면으로 초점을 옮긴다', async (status) => {
  let failure = 0
  ready(() => (failure ? refusal(failure === 403 ? 'FORBIDDEN' : 'UNAVAILABLE', failure) : {}))
  const { input, queryClient } = show('/')
  await card('내 처리할 일 0건')

  failure = 503
  const reread = () => act(() => queryClient.invalidateQueries({ queryKey: ['rounds'] }))
  await reread()
  const button = await screen.findByRole('button', { name: '다시 시도' })
  button.focus()

  failure = status
  await input.keyboard('{Enter}')
  if (status === 403) {
    const notice = await screen.findByRole('alert')
    expect(notice).toHaveTextContent('접근 권한이 없습니다.')
    expect(notice).toHaveFocus()
  } else {
    await waitFor(() => expect(queryClient.isFetching()).toBe(0))
    expect(button).toHaveFocus()
    failure = 0
    await reread()
    await waitFor(() => expect(button).not.toBeInTheDocument())
    expect(screen.getByRole('heading', { name: '홈', level: 1 })).toHaveFocus()
  }
})

test('홈 조회는 회차 목록을 기다리지 않고 함께 나가며, 홈을 보일 때 다시 읽지 않는다', async () => {
  const lists = holdResponse()
  let reads = 0
  ready(() => {
    reads += 1
    return {}
  })
  server.use(
    http.get(endpoint(`/projects/${project.id}/execution-view`), async ({ request }) => {
      if (new URL(request.url).searchParams.get('screen') !== 'S4') return
      await lists.pending
    }),
  )
  show('/')

  await waitFor(() => expect(reads).toBe(1))
  expect(screen.getByText('시작 상태를 확인하는 중')).toBeVisible()

  lists.release()
  expect(await card('내 처리할 일 0건')).toBeVisible()
  expect(reads).toBe(1)
})

test('체크리스트를 보인 뒤 다시 연 홈의 읽기가 실패하면 미리 읽은 빈 홈을 보이지 않는다', async () => {
  let created: RoundView[] = []
  ready(
    () => (created.length ? refusal('UNAVAILABLE', 503) : {}),
    () => created,
  )
  const { queryClient, input, router } = show('/')
  await screen.findByRole('heading', { name: '시작 체크리스트' })
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))

  await router.navigate({ to: '/rounds' })
  created = [round(12)]
  await input.click(await screen.findByRole('link', { name: '홈' }))

  expect(await screen.findByRole('alert')).toBeVisible()
  expect(screen.queryByText('아직 회차가 없습니다.')).not.toBeInTheDocument()
})
