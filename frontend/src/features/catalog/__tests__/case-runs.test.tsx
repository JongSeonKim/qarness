import '@testing-library/jest-dom/vitest'

import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, expect, test, vi } from 'vitest'

import type { CatalogItem, LatestRun, RunHistory } from '@/api/schema.gen'
import { caseRunsBody, caseRunsPath, runHistoryBody, runHistoryPath } from '@/test/case-runs'
import {
  caseDetailResponse,
  caseEditor,
  caseListResponse,
  endpoint,
  item,
  project,
  setupCatalogServer,
  show,
  user,
} from '@/test/catalog-page'
import { signal, streams } from '@/test/event-source'
import { holdResponse } from '@/test/hold-response'
import { runAttempt } from '@/test/runs'
import { afterOneSecond, wait } from '@/test/wait'
import { waitForProjects } from '@/test/wait-for-projects'
import { formatDate, formatShortDateTime } from '@/ui/date-time'

const server = setupCatalogServer()

afterEach(() => vi.useRealTimers())

const id = (number: number) => `dddddddd-0000-4000-8000-${String(number).padStart(12, '0')}`
const requestedAt = '2026-12-20T05:00:00Z'
const startedAt = '2026-12-21T06:00:00Z'
const denied = () => HttpResponse.json({ code: 'SCOPE_DENIED' }, { status: 403 })
const failed = () => HttpResponse.json({ code: 'RETRY_LATER' }, { status: 503 })

/** 놓아줄 때까지 답을 붙들어 둔다. */
function held(answer: () => Response) {
  const { pending, release } = holdResponse()
  return {
    release,
    answer: async () => {
      await pending
      return answer()
    },
  }
}

function latest(tc: CatalogItem, over: Partial<LatestRun> = {}): LatestRun {
  return {
    tcId: tc.id,
    runId: id(Number(tc.key.slice(3))),
    status: 'recorded',
    abortCause: null,
    requestedAt,
    startedAt,
    ...over,
  }
}

const cases = Array.from({ length: 11 }, (_, index) => ({
  ...item,
  id: id(100 + index),
  key: `QA-${String(index + 1).padStart(3, '0')}`,
  name: `검사 ${index + 1}`,
}))

const row = (name: string) => screen.getByRole('link', { name }).closest('tr')!
/** 「최근 실행」 칸이다. 마지막 열은 「수정」이다. */
const runCell = (name: string) => within(row(name)).getAllByRole('cell').at(-2)!

async function openList() {
  const page = show('/tcs')
  await waitForProjects(page.queryClient, user.id)
  return page
}

test('목록의 최근 실행은 날짜와 상태를 보이고, 중단 요청 뒤는 나누지 않는다', async () => {
  const states: [Partial<LatestRun>, string][] = [
    [{ status: 'waiting', startedAt: null }, '실행 대기'],
    [{ status: 'running', startedAt: null }, '시작하는 중'],
    [{ status: 'running' }, '실행 중'],
    [{ status: 'running', stopping: true }, '중단하는 중'],
    [{ status: 'running', stopping: true, exitUnconfirmed: true }, '조치 필요 · 중단하는 중 · PC 확인 필요'],
    [{ status: 'running', exitUnconfirmed: true }, '조치 필요 · PC 확인 필요'],
    [{ status: 'aborted', abortCause: 'waiting_cancelled', startedAt: null }, '취소'],
    [{ status: 'aborted', abortCause: 'spawn_failed', startedAt: null }, '시작 못 함'],
    [{ status: 'aborted', abortCause: 'timeout' }, '중단'],
    [{}, ''],
  ]
  server.use(
    caseListResponse(cases),
    http.get(caseRunsPath, () =>
      HttpResponse.json(caseRunsBody({ items: states.map(([over], index) => latest(cases[index]!, over)) })),
    ),
  )
  await openList()
  await screen.findByRole('link', { name: '검사 1' })

  await waitFor(() => expect(runCell('검사 1')).toHaveTextContent('실행 대기'))
  states.forEach(([over, label], index) => {
    const at = over.startedAt === null ? requestedAt : startedAt
    expect(runCell(`검사 ${index + 1}`).textContent).toBe(formatDate(at) + label)
  })
  // 실행한 적이 없는 TC다.
  expect(runCell('검사 11').textContent).toBe('—')
})

test('최근 실행을 읽는 동안과 실패는 목록을 막지 않고, 다시 읽으면 초점이 표로 간다', async () => {
  const first = held(failed)
  server.use(caseListResponse(cases.slice(0, 1)), http.get(caseRunsPath, first.answer))
  const { input } = await openList()
  await screen.findByRole('link', { name: '검사 1' })
  expect(runCell('검사 1')).toHaveTextContent('불러오는 중')

  first.release()
  expect(await screen.findByText('최근 실행을 불러오지 못했습니다.')).toBeInTheDocument()
  expect(runCell('검사 1')).toHaveTextContent('불러오지 못함')

  const second = held(() => HttpResponse.json(caseRunsBody({ items: [latest(cases[0]!)] })))
  server.use(http.get(caseRunsPath, second.answer))
  const retry = screen.getByRole('button', { name: '다시 시도' })
  await input.click(retry)
  await waitFor(() => expect(runCell('검사 1')).toHaveTextContent('불러오는 중'))
  expect(retry).toHaveFocus()

  second.release()
  await waitFor(() => expect(screen.getByRole('table', { name: 'TC 목록' })).toHaveFocus())
  expect(runCell('검사 1').textContent).toBe(formatDate(startedAt))
  expect(screen.queryByText('최근 실행을 불러오지 못했습니다.')).not.toBeInTheDocument()
})

test('접근을 잃으면 받은 최근 실행을 지운다', async () => {
  server.use(
    caseListResponse(cases.slice(0, 1)),
    http.get(caseRunsPath, () => HttpResponse.json(caseRunsBody({ items: [latest(cases[0]!)] }))),
  )
  await openList()
  await waitFor(() => expect(runCell('검사 1')).toHaveTextContent(formatDate(startedAt)))

  server.use(http.get(caseRunsPath, denied))
  streams.current()!.reset('scope_changed')

  await waitFor(() => expect(runCell('검사 1')).toHaveTextContent('불러오지 못함'))
})

type Item = RunHistory['items'][number]

/** 접수 번호가 클수록 새 실행이다. */
function entry(number: number, over: Partial<Item> = {}): Item {
  return {
    roundId: project.id,
    roundNo: number,
    roundName: null,
    tcRevision: 1,
    tools: [],
    requestedModel: 'model-asked',
    requestedAt,
    endedAt: startedAt,
    attempt: runAttempt({ runId: id(number), status: 'recorded', verdict: 'PASS', startedAt }),
    observations: [],
    ...over,
  }
}

const newest = (from: number, to: number) => Array.from({ length: from - to + 1 }, (_, index) => entry(from - index))

async function openHistory() {
  const page = show(`/tcs/${item.id}?project=${project.key}`)
  await waitForProjects(page.queryClient, user.id)
  return page
}

const table = () => screen.getByRole('table', { name: '실행 이력' })
const historyRows = () => within(table()).getAllByRole('row').slice(1)
const roundNames = () => historyRows().map((tableRow) => within(tableRow).getAllByRole('cell')[0]!.textContent)

test('실행 이력은 회차·저장 버전·Tool을 당시 값으로 연결하고 결과와 모델을 보인다', async () => {
  const running = { status: 'running' as const, verdict: null, startedAt }
  const items = [
    entry(5, {
      endedAt: null,
      attempt: runAttempt({ runId: id(5), status: 'waiting' }),
    }),
    entry(4, {
      endedAt: null,
      attempt: runAttempt({
        ...running,
        runId: id(4),
        stop: { runId: id(4), phase: 'delivery_pending', exitUnconfirmed: true, pendingEvidence: null },
        exitUnconfirmed: true,
      }),
    }),
    entry(3, { endedAt: null, attempt: runAttempt({ ...running, runId: id(3), exitUnconfirmed: true }) }),
    entry(2, {
      attempt: runAttempt({
        runId: id(2),
        attemptNo: 2,
        status: 'aborted',
        abortCause: 'spawn_failed',
      }),
    }),
    entry(1, {
      tcRevision: 7,
      tools: [{ toolId: id(900), name: '당시 이름', revision: 3 }],
      observations: [
        {
          launchId: id(901),
          provider: 'codex',
          cliVersion: null,
          appliedRevision: 1,
          observedModel: 'model-a',
          source: 'provider_event',
        },
      ],
    }),
    // 끝났지만 실제 모델을 확인하지 못한 실행이다.
    entry(0, {
      attempt: runAttempt({ runId: id(0), status: 'aborted', abortCause: 'timeout', startedAt }),
      observations: [
        {
          launchId: id(902),
          provider: 'codex',
          cliVersion: null,
          appliedRevision: null,
          observedModel: null,
          source: 'unknown',
        },
      ],
    }),
  ]
  server.use(
    caseDetailResponse(),
    http.get(runHistoryPath, () => HttpResponse.json(runHistoryBody({ items }))),
  )
  await openHistory()
  await screen.findByRole('table', { name: '실행 이력' })

  expect(screen.getByText('실행 당시 저장 버전 기준')).toBeInTheDocument()
  expect(
    within(table())
      .getAllByRole('columnheader')
      .map((head) => head.textContent),
  ).toEqual(['회차', '시도', '저장 버전', '실행 결과', '실행 일시 · 모델'])
  const results = historyRows().map((tableRow) => within(tableRow).getAllByRole('cell')[3]!.textContent)
  expect(results).toEqual([
    '실행 대기',
    '중단하는 중조치 필요 · PC 확인 필요',
    '조치 필요 · PC 확인 필요',
    '시작 못 함',
    'PASS',
    '중단',
  ])
  const [asked, started] = [formatShortDateTime(requestedAt), formatShortDateTime(startedAt)]
  // 시작하지 않은 시도는 요청한 날을 보인다. 모델은 끝난 실행에만 적는다.
  const times = historyRows().map((tableRow) => within(tableRow).getAllByRole('cell')[4]!.textContent)
  expect(times).toEqual([
    asked,
    started,
    started,
    asked,
    `${started}Codex CLI · model-a`,
    `${started}실제 모델 미확인 · 요청한 모델: model-asked`,
  ])
  const recorded = historyRows()[4]!
  const href = (name: string) => within(recorded).getByRole('link', { name }).getAttribute('href')
  expect(href('1회차')).toBe(`/rounds/1/runs/${item.key}/1?project=${project.key}`)
  expect(href('rev.7')).toBe(`/tcs/${item.id}?project=${project.key}&rev=7`)
  expect(href('당시 이름 rev.3')).toBe(`/tools/${id(900)}?project=${project.key}&rev=3`)
})

test('실행 이력을 읽지 못하면 다시 시도하고, 성공하면 첫 회차로 초점이 간다', async () => {
  const first = held(failed)
  server.use(caseDetailResponse(), http.get(runHistoryPath, first.answer))
  const { input } = await openHistory()
  const heading = await screen.findByRole('heading', { name: '실행 이력' })
  const card = heading.closest('section')!
  expect(within(card).getByRole('status')).toHaveTextContent('불러오는 중')

  first.release()
  expect(await screen.findByText('실행 이력을 불러오지 못했습니다.')).toBeInTheDocument()
  server.use(http.get(runHistoryPath, () => HttpResponse.json(runHistoryBody({ items: newest(2, 1) }))))
  await input.click(within(card).getByRole('button', { name: '다시 시도' }))

  await waitFor(() => expect(screen.getByRole('link', { name: '2회차' })).toHaveFocus())
})

test('실행한 적이 없으면 이력이 없다고 알린다', async () => {
  server.use(caseDetailResponse())
  await openHistory()

  expect(await screen.findByText('실행 이력이 없습니다.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '더 보기' })).not.toBeInTheDocument()
})

/** 서버처럼 접수 순서로 50건씩 답한다. 커서는 마지막으로 준 실행의 번호다. */
function historyServer() {
  const state = {
    last: 53,
    seq: 0,
    reads: [] as (string | null)[],
    failNext: false,
    /** 다음 쪽의 커서를 거절할 횟수다. */
    rejectKeys: 0,
    /** 다음 쪽을 접근 거절하고, 그 뒤로는 첫 쪽도 읽지 못한다. */
    deny: false,
    denied: false,
    /** 접근을 거둔 동안에는 모든 읽기를 거절한다. */
    revoked: false,
    running: new Set<number>(),
    /** 이 커서의 답은 읽을 때의 값을 담은 채 놓아줄 때까지 붙든다. */
    held: null as { after: string; pending: Promise<void> } | null,
  }
  const found = (number: number) =>
    state.running.has(number)
      ? entry(number, {
          endedAt: null,
          attempt: runAttempt({ runId: id(number), status: 'running', verdict: null, startedAt }),
        })
      : entry(number)
  server.use(
    caseDetailResponse(),
    http.get(runHistoryPath, async ({ request }) => {
      const after = new URL(request.url).searchParams.get('pageAfter')
      state.reads.push(after)
      if (state.revoked) return denied()
      if (state.denied) return failed()
      if (after && state.deny) {
        state.denied = true
        return denied()
      }
      if (after && state.failNext) return failed()
      if (after && state.rejectKeys > 0) {
        state.rejectKeys -= 1
        return HttpResponse.json({ code: 'INVALID_PAYLOAD' }, { status: 422 })
      }
      const top = after ? Number(after) - 1 : state.last
      const bottom = Math.max(1, top - 49)
      const body = runHistoryBody({
        projectSeq: state.seq,
        items: newest(top, bottom).map((item) => found(item.roundNo)),
        nextPage: bottom > 1 ? String(bottom) : null,
      })
      if (after && state.held?.after === after) await state.held.pending
      return HttpResponse.json(body)
    }),
  )
  return state
}

const range = (from: number, to: number) => newest(from, to).map((found) => `${found.roundNo}회차`)

function runChanged(seq: number) {
  signal({ type: 'run.changed', entityId: id(1), projectId: project.id }, seq)
}

test('더 보기는 다음 쪽을 잇고 새 첫 행에 초점을 두며, 실패하면 받은 행을 남긴다', async () => {
  const state = historyServer()
  state.failNext = true
  const { input } = await openHistory()
  await input.click(await screen.findByRole('button', { name: '더 보기' }))

  expect(await screen.findByText('이전 실행을 불러오지 못했습니다.')).toBeInTheDocument()
  expect(roundNames()).toEqual(range(53, 4))
  const retry = screen.getByRole('button', { name: '다시 시도' })
  await waitFor(() => expect(retry).toHaveFocus())

  state.failNext = false
  await input.click(retry)

  await waitFor(() => expect(screen.getByRole('link', { name: '3회차' })).toHaveFocus())
  expect(roundNames()).toEqual(range(53, 1))
  expect(screen.queryByRole('button', { name: '더 보기' })).not.toBeInTheDocument()
})

test('새 실행이 생겨 다시 읽어도 보던 행이 사라지거나 겹치지 않는다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const state = historyServer()
  const { input } = await openHistory()
  await screen.findByRole('button', { name: '더 보기' })

  // 보던 마지막 행이 다음 쪽으로 밀려도 남는다.
  state.last = 54
  state.seq = 1
  runChanged(1)
  await wait(1_000)
  await waitFor(() => expect(roundNames()).toEqual(range(54, 4)), afterOneSecond)

  await input.click(screen.getByRole('button', { name: '더 보기' }))
  await waitFor(() => expect(roundNames()).toEqual(range(54, 1)))

  state.last = 56
  state.seq = 2
  state.reads = []
  runChanged(2)
  await wait(1_000)
  await waitFor(() => expect(roundNames()).toEqual(range(56, 1)), afterOneSecond)
  expect(state.reads).toEqual([null, '7'])
})

/** 다음 쪽을 붙든 채 「더 보기」를 누르고, 신호로 다시 읽을 간격을 넘긴 뒤 놓고, 한 번 더 읽을 1초를 흘린다. 이어지는 확인에는 `afterOneSecond`를 쓴다. */
async function changeWhileReadingOlder(
  state: ReturnType<typeof historyServer>,
  input: Awaited<ReturnType<typeof openHistory>>['input'],
  after: string,
  change: () => void,
) {
  const { pending, release } = holdResponse()
  state.held = { after, pending }
  await input.click(screen.getByRole('button', { name: '더 보기' }))
  await waitFor(() => expect(state.reads).toContain(after))
  change()
  state.seq += 1
  runChanged(state.seq)
  await wait(1_200)
  state.held = null
  release()
  await wait(1_000)
}

test('더 보기를 읽는 동안 새 실행이 생겨도 사이의 행이 빠지지 않는다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const state = historyServer()
  state.last = 101
  const { input } = await openHistory()
  await screen.findByRole('button', { name: '더 보기' })
  state.last = 102
  state.seq = 1
  runChanged(1)
  await wait(1_000)
  await waitFor(() => expect(roundNames()).toEqual(range(102, 52)), afterOneSecond)

  await changeWhileReadingOlder(state, input, '3', () => {
    state.last = 104
  })

  await waitFor(() => expect(roundNames()).toEqual(range(104, 2)), afterOneSecond)
})

test('더 보기를 읽는 동안 끝난 실행은 옛 상태로 남지 않는다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const state = historyServer()
  state.last = 100
  state.running.add(50)
  const { input } = await openHistory()
  await screen.findByRole('button', { name: '더 보기' })

  await changeWhileReadingOlder(state, input, '51', () => state.running.clear())

  const result = () => within(screen.getByRole('link', { name: '50회차' }).closest('tr')!).getAllByRole('cell')[3]
  await waitFor(() => expect(result()).toHaveTextContent('PASS'), afterOneSecond)
})

test('다음 쪽의 커서가 거절되면 첫 쪽부터 한 번 다시 읽고, 또 거절되면 실패로 보인다', async () => {
  const state = historyServer()
  const { input } = await openHistory()
  await screen.findByRole('button', { name: '더 보기' })
  state.reads = []
  state.rejectKeys = 2
  await input.click(screen.getByRole('button', { name: '더 보기' }))

  expect(await screen.findByText('이전 실행을 불러오지 못했습니다.')).toBeInTheDocument()
  expect(state.reads).toEqual([null, '4', null, '4'])
  expect(roundNames()).toEqual(range(53, 4))

  state.rejectKeys = 1
  await input.click(screen.getByRole('button', { name: '다시 시도' }))

  await waitFor(() => expect(roundNames()).toEqual(range(53, 1)))
  expect(screen.queryByText('이전 실행을 불러오지 못했습니다.')).not.toBeInTheDocument()
})

test('더 보기가 접근 거절되면 다시 읽기를 기다리지 않고 이력과 링크를 지운다', async () => {
  const state = historyServer()
  state.deny = true
  server.use(http.get(endpoint(caseEditor.listPath), () => HttpResponse.json([])))
  const { input } = await openHistory()
  await input.click(await screen.findByRole('button', { name: '더 보기' }))

  expect(await screen.findByText('실행 이력을 불러오지 못했습니다.')).toBeInTheDocument()
  expect(screen.queryByRole('table', { name: '실행 이력' })).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '53회차' })).not.toBeInTheDocument()
  expect(screen.queryByText('이전 실행을 불러오지 못했습니다.')).not.toBeInTheDocument()
})

test('접근을 잃었다가 되찾으면 앞서 실패한 「더 보기」는 남지 않는다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const state = historyServer()
  state.failNext = true
  server.use(http.get(endpoint(caseEditor.listPath), () => HttpResponse.json([])))
  const { input } = await openHistory()
  await input.click(await screen.findByRole('button', { name: '더 보기' }))
  await screen.findByText('이전 실행을 불러오지 못했습니다.')

  state.revoked = true
  state.seq = 1
  runChanged(1)
  await wait(1_000)
  await screen.findByText('실행 이력을 불러오지 못했습니다.', undefined, afterOneSecond)

  state.revoked = false
  await input.click(screen.getByRole('button', { name: '다시 시도' }))

  expect(await screen.findByRole('button', { name: '더 보기' })).toBeInTheDocument()
  expect(screen.queryByText('이전 실행을 불러오지 못했습니다.')).not.toBeInTheDocument()
})

test('신호가 없으면 다시 읽지 않고, 앞서 적용한 값보다 늦은 옛 응답은 버린다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const state = historyServer()
  state.last = 2
  state.seq = 3
  await openHistory()
  await screen.findByRole('table', { name: '실행 이력' })
  const reads = state.reads.length

  await wait(60_000)
  expect(state.reads).toHaveLength(reads)

  state.last = 1
  state.seq = 2
  runChanged(4)
  await waitFor(() => expect(state.reads).toHaveLength(reads + 1))
  await wait(100)
  expect(roundNames()).toEqual(range(2, 1))
})

test('접근을 잃으면 이력과 링크를 함께 지운다', async () => {
  server.use(
    caseDetailResponse(),
    http.get(runHistoryPath, () => HttpResponse.json(runHistoryBody({ items: newest(2, 1) }))),
    http.get(endpoint(caseEditor.listPath), () => HttpResponse.json([])),
  )
  await openHistory()
  await screen.findByRole('link', { name: '2회차' })

  server.use(http.get(runHistoryPath, denied))
  streams.current()!.reset('scope_changed')

  expect(await screen.findByText('실행 이력을 불러오지 못했습니다.')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '2회차' })).not.toBeInTheDocument()
  expect(screen.queryByRole('table', { name: '실행 이력' })).not.toBeInTheDocument()
})
