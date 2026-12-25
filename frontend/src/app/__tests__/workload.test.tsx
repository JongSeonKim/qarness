import '@testing-library/jest-dom/vitest'

import { onlineManager } from '@tanstack/react-query'
import { act, cleanup, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, test, vi } from 'vitest'

import type { EnvironmentView, ProjectView, Workload, WorkloadJob } from '@/api/schema.gen'
import { owner as user } from '@/test/account'
import { refusal } from '@/test/contract-error'
import contract from '@/test/contracts/workload.json'
import { connectedEnvironment, noWorkload } from '@/test/environment'
import { environmentChanged, returnToTab, signal, streamPosition, streams } from '@/test/event-source'
import { holdResponse } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'
import { renderRoute as show } from '@/test/render-route'
import { runAttempt, runDetail, runRound } from '@/test/runs'
import { afterOneSecond, wait } from '@/test/wait'

const endpoint = (path: string) => `*/api/v1/console${path}`
const project: ProjectView = { id: '11111111-1111-4111-8111-111111111111', key: 'QA', name: '웹 검사', tcCount: 1 }
const other: ProjectView = { id: '22222222-2222-4222-8222-222222222222', key: 'PAY', name: '결제', tcCount: 1 }

const slots = { used: 1, total: 3, byProvider: { codex: null, claude: null }, observedAt: '2026-12-25T00:00:00Z' }
const connected: EnvironmentView = { ...connectedEnvironment, slots }

const asOf = '2026-12-25T00:10:00Z'
function job(number: number, change: Partial<WorkloadJob> = {}): WorkloadJob {
  return {
    jobId: `job-${number}`,
    projectId: project.id,
    projectName: project.name,
    roundId: 'round-12',
    roundNo: 12,
    roundName: null,
    tcId: `tc-${number}`,
    tcKey: `TC-${number}`,
    tcName: `작업 ${number}`,
    runId: `run-${number}`,
    attemptNo: 1,
    role: 'tc',
    state: 'waiting',
    phase: 'queued',
    since: '2026-12-25T00:00:00Z',
    waitReason: null,
    ...change,
  }
}
const running = (number: number, change: Partial<WorkloadJob> = {}) =>
  job(number, { state: 'running', phase: 'executing', since: '2026-12-25T00:08:00Z', ...change })

const server = {
  view: connected,
  jobs: [] as WorkloadJob[],
  connection: 'connected' as Workload['connection'],
  version: 0,
  /** 읽은 조회다. `summary`, `jobs`, `jobs@p50`처럼 적는다. */
  reads: [] as string[],
}

function totals(view: Workload['view']): Workload {
  return {
    ...noWorkload,
    view,
    asOf,
    connection: server.connection,
    slots: server.view.slots,
    running: server.jobs.filter((item) => item.state === 'running').length,
    waiting: server.jobs.filter((item) => item.state === 'waiting').length,
    reserved: server.jobs.filter((item) => item.phase === 'reserved').length,
    selfSeq: server.version,
    version: server.version,
  }
}

function workload(request: Request) {
  const search = new URL(request.url).searchParams
  const view = search.get('view') === 'jobs' ? 'jobs' : 'summary'
  const after = search.get('pageAfter')
  server.reads.push(after ? `${view}@${after}` : view)
  if (view === 'summary') return HttpResponse.json(totals(view))
  const from = after ? Number(after.slice(1)) : 0
  const next = from + 50
  return HttpResponse.json<Workload>({
    ...totals(view),
    items: server.jobs.slice(from, next),
    nextPage: server.jobs.length > next ? `p${next}` : null,
  })
}

const msw = setupServer(
  inboxHandler,
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/me/daemon'), () => HttpResponse.json(server.view)),
  http.get(endpoint('/me/workload'), ({ request }) => workload(request)),
  http.get(endpoint('/projects'), () => HttpResponse.json([project, other])),
  http.get(endpoint('/me/author-key'), () => HttpResponse.json(null)),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  msw.listen({ onUnhandledFrame: 'error' })
})
beforeEach(() => {
  Object.assign(server, { view: connected, jobs: [], connection: 'connected', version: 1, reads: [] })
})
afterEach(() => {
  cleanup()
  // 시험이 중간에 실패해도 `fetch` 대역이 다음 시험에 남지 않게 한다.
  vi.restoreAllMocks()
  vi.useRealTimers()
  onlineManager.setOnline(true)
  sessionStorage.clear()
  localStorage.clear()
  msw.resetHandlers()
})
afterAll(() => {
  vi.unstubAllGlobals()
  msw.close()
})

const chip = (name: string | RegExp) => screen.findByRole('button', { name })
const popover = async () => within(await screen.findByRole('dialog', { name: '내 PC 작업' }))
const changed = (impact: 'summary' | 'detail') => {
  server.version += 1
  signal({ type: 'workload.changed', entityId: user.id, impact, version: server.version }, server.version)
}
/** 답은 요청을 받은 때의 값이고, `held`를 풀 때까지 보내지 않는다. */
const holdWorkload = (held: ReturnType<typeof holdResponse>, hold: (search: URLSearchParams) => boolean) =>
  msw.use(
    http.get(endpoint('/me/workload'), async ({ request }) => {
      const response = workload(request)
      if (hold(new URL(request.url).searchParams)) await held.pending
      return response
    }),
  )
/** 처음 보내는 다음 쪽 요청만 붙든다. */
const holdFirstNextPage = (held: ReturnType<typeof holdResponse>) => {
  let first = true
  holdWorkload(held, (search) => {
    if (!first || !search.has('pageAfter')) return false
    first = false
    return true
  })
}
const row = (name: string | RegExp) => screen.getByRole('link', { name })

async function open(path = '/account?project=QA') {
  const shown = show(path)
  await shown.input.click(await chip(/^실행 환경 · 슬롯 /))
  return { ...shown, list: await popover() }
}

describe('읽는 조회', () => {
  test('닫힌 칩은 합계만 읽고, 펼치면 목록을 읽으며, 신호가 없으면 다시 읽지 않는다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.jobs = [running(1)]
    const { input } = show('/account')
    expect(await chip('실행 환경 · 슬롯 1/3 · 실행 중 1')).toBeVisible()
    await wait(60_000)
    expect(server.reads).toEqual(['summary'])

    await input.click(await chip(/^실행 환경 · 슬롯 /))
    expect(await (await popover()).findByRole('link', { name: 'TC-1 · 작업 1' })).toBeVisible()
    await wait(60_000)
    expect(server.reads).toEqual(['summary', 'jobs'])
  })

  test('닫힌 칩은 합계가 달라지는 신호에만, 펼친 목록은 두 신호 모두에 그 뷰를 읽는다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const { input } = show('/account')
    await chip('실행 환경 · 슬롯 1/3')
    // 칩의 이름은 PC 상태만으로도 보여, 첫 합계 읽기를 따로 기다린다.
    await waitFor(() => expect(server.reads).toEqual(['summary']))

    server.reads = []
    changed('detail')
    await wait(2_000)
    expect(server.reads).toEqual([])

    server.jobs = [job(1)]
    changed('summary')
    await wait(1_000)
    const waiting = await screen.findByRole('button', { name: '실행 환경 · 슬롯 1/3 · 대기 1' }, afterOneSecond)
    expect(waiting).toBeVisible()
    expect(server.reads).toEqual(['summary'])

    await input.click(await chip(/^실행 환경 · 슬롯 /))
    await (await popover()).findByRole('link', { name: /TC-1/ })
    server.reads = []
    changed('detail')
    await wait(2_000)
    server.jobs = [job(1), job(2)]
    changed('summary')
    await wait(2_000)
    expect(server.reads).toEqual(['jobs', 'jobs'])
    // 목록에서 읽은 합계가 칩의 값이다.
    expect(screen.getByRole('button', { name: '실행 환경 · 슬롯 1/3 · 대기 2', hidden: true })).toBeInTheDocument()
  })

  test.each(contract.workload_tabs.filter(([state]) => state !== 'restricted'))(
    '%s 탭에 1초 구간마다 %j번 신호가 오면 자동 조회는 %s번까지이고 연결을 더 열지 않는다',
    async (state, changes, limit, extra) => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
      show('/account')
      await chip('실행 환경 · 슬롯 1/3')
      await wait(100)
      const connections = streams.all.filter((source) => !source.closed).length
      server.reads = []

      const visibility = vi.spyOn(document, 'visibilityState', 'get')
      if (state === 'hidden') {
        visibility.mockReturnValue('hidden')
        act(() => void document.dispatchEvent(new Event('visibilitychange')))
      }
      if (state === 'resume') returnToTab()
      for (const count of changes as number[]) {
        for (let index = 0; index < count; index += 1) changed('summary')
        await wait(1_000)
      }
      await wait(2_000)

      expect(server.reads.length).toBeLessThanOrEqual(limit as number)
      // 돌아온 탭은 한 번은 읽어야 한다.
      if (state === 'resume') expect(server.reads).toHaveLength(1)
      if (state === 'visible' && limit) expect(server.reads.length).toBeGreaterThan(0)
      expect(streams.all.filter((source) => !source.closed)).toHaveLength(connections + (extra as number))
      visibility.mockRestore()
    },
  )

  test('요약을 읽는 중에 칩을 열어도 요청은 하나만 돈다', async () => {
    const running = new Set<object>()
    let most = 0
    const send = globalThis.fetch
    const spy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      if (!String(input instanceof Request ? input.url : input).includes('/me/workload')) return send(input, init)
      const request = {}
      running.add(request)
      most = Math.max(most, running.size)
      // 취소한 요청은 답을 기다리지 않고 끝난 것이다.
      init?.signal?.addEventListener('abort', () => running.delete(request))
      try {
        return await send(input, init)
      } finally {
        running.delete(request)
      }
    })
    const held = holdResponse()
    holdWorkload(held, (search) => search.get('view') === 'summary')
    server.jobs = [job(1)]
    const { list } = await open()
    expect(await list.findByRole('link', { name: 'TC-1 · 작업 1' })).toBeVisible()
    expect(server.reads).toEqual(['summary', 'jobs'])
    expect(most).toBe(1)
    held.release()
    spy.mockRestore()
  })

  test('처음 읽는 중에 신호가 오면 그 답을 보인 뒤 한 번 다시 읽는다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.jobs = [job(1)]
    const first = holdResponse()
    const second = holdResponse()
    let sent = 0
    msw.use(
      http.get(endpoint('/me/workload'), async ({ request }) => {
        const response = workload(request)
        if (new URL(request.url).searchParams.get('view') === 'jobs') await [first, second][sent++]?.pending
        return response
      }),
    )
    const { list } = await open()
    server.jobs = [job(2)]
    changed('summary')
    await wait(2_000)
    expect(server.reads).toEqual(['summary', 'jobs'])

    first.release()
    expect(await list.findByRole('link', { name: 'TC-1 · 작업 1' })).toBeVisible()
    second.release()
    expect(await list.findByRole('link', { name: 'TC-2 · 작업 2' })).toBeVisible()
    expect(server.reads).toEqual(['summary', 'jobs', 'jobs'])
  })

  test('응답이 신호 간격보다 느려도 목록이 갱신되고 요청은 하나씩 보낸다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.jobs = [job(1, { tcName: '처음' })]
    const { list } = await open()
    await list.findByRole('link', { name: 'TC-1 · 처음' })
    let sending = 0
    let most = 0
    msw.use(
      http.get(endpoint('/me/workload'), async ({ request }) => {
        const response = workload(request)
        sending += 1
        most = Math.max(most, sending)
        await new Promise((resolve) => setTimeout(resolve, 2_000))
        sending -= 1
        return response
      }),
    )
    for (let second = 1; second <= 8; second += 1) {
      server.jobs = [job(1, { tcName: `${second}초` })]
      changed('detail')
      await wait(1_000)
    }
    // 신호가 아직 이어지는 동안에도 받은 답이 보인다.
    expect(rows()[0]).toHaveAccessibleName(/[3-8]초/)
    expect(most).toBe(1)
    await wait(5_000)
    expect(row('TC-1 · 8초')).toBeVisible()
  })

  test('범위가 바뀌거나 계정이 바뀌면 앞 목록을 바로 비운다', async () => {
    server.jobs = [job(1)]
    const { list, client } = await open()
    await list.findByRole('link', { name: 'TC-1 · 작업 1' })

    const held = holdResponse()
    holdWorkload(held, () => true)
    server.jobs = [job(2)]
    act(() => streams.current()?.reset('scope_changed'))
    // 새 답이 오기 전에 감춘 줄까지 비운다.
    await waitFor(() => expect(screen.queryByRole('link', { name: /^TC-/, hidden: true })).not.toBeInTheDocument())
    held.release()
    expect(await list.findByRole('link', { name: 'TC-2 · 작업 2' })).toBeVisible()

    const next = { ...user, id: '3c0e9b5a-2f0e-4a53-9a43-5d2f6f7c8a10', email: 'other@example.org' }
    msw.use(http.get(endpoint('/me'), () => HttpResponse.json(next)))
    await act(() => client.refetchQueries({ queryKey: ['console-session'] }))
    expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
    expect(rows()).toHaveLength(0)
    expect(client.getQueryData(['workload', user.id, 'summary'])).toBeUndefined()
  })

  test('암호를 바꿔야 하는 세션에서는 읽지 않는다', async () => {
    msw.use(http.get(endpoint('/me'), () => refusal('PASSWORD_CHANGE_REQUIRED', 403)))
    show('/')
    await screen.findByRole('heading', { name: /암호/ })
    expect(server.reads).toEqual([])
  })
})

describe('목록의 줄', () => {
  test('진행과 대기를 나눠 상태와 경과 시간, 대기 사유를 적고 다른 프로젝트는 이름을 붙여 그 시도로 연다', async () => {
    server.jobs = [
      running(1, { phase: 'starting' }),
      running(2, { phase: 'stopping', projectId: other.id, projectName: other.name, roundNo: 3, attemptNo: 2 }),
      running(3, { phase: 'exit_unconfirmed' }),
      job(4, { waitReason: 'person_limit' }),
      job(5, { phase: 'reserved' }),
    ]
    const opened = runAttempt({ runId: 'run-2', attemptNo: 2, status: 'running' })
    const round = runRound({
      roundNo: 3,
      roundId: 'round-12',
      cases: [{ tcId: 'tc-2', tcKey: 'TC-2', name: '작업 2', attempts: [opened] }],
    })
    msw.use(
      http.get(endpoint(`/projects/${other.id}/execution-view`), ({ request }) => {
        const screen = new URL(request.url).searchParams.get('screen') === 'S7' ? 'S7' : 'S6'
        return HttpResponse.json({
          ...streamPosition,
          screen,
          rounds: [round],
          canWriteRounds: false,
          ...(screen === 'S7' ? { detail: runDetail({ attempt: opened }) } : {}),
        })
      }),
    )
    const { list, input, router } = await open()

    expect(await list.findByRole('heading', { name: '진행 중' })).toBeVisible()
    expect(row('TC-1 · 작업 1')).toHaveAccessibleDescription('12회차 · 시작하는 중 · 2분 경과')
    expect(row('TC-2 · 작업 2')).toHaveAccessibleDescription('결제 · 3회차 · 중단하는 중 · 2분 경과')
    expect(row('TC-3 · 작업 3')).toHaveAccessibleDescription('12회차 · PC 확인 필요 · 2분 경과')
    expect(row('TC-4 · 작업 4')).toHaveAccessibleDescription('12회차 · 동시 실행 한도 대기')
    expect(row('TC-5 · 작업 5')).toHaveAccessibleDescription('12회차')
    expect(list.getByText('예약 1건 · 실행 시작 대기')).toBeVisible()
    expect(row('TC-2 · 작업 2')).toHaveAttribute('href', '/rounds/3/runs/TC-2/2?project=PAY')

    // 그냥 닫으면 초점은 칩으로 돌아오고, 화면을 옮기며 닫으면 돌아오지 않는다.
    const trigger = () => screen.getByRole('button', { name: /^실행 환경 · 슬롯 / })
    const reopen = async () => {
      await input.click(trigger())
      await (await popover()).findByRole('link', { name: 'TC-2 · 작업 2' })
    }
    /** 닫은 뒤의 초점 처리는 다음 태스크에서 한다. */
    const leftForAnotherScreen = async (path: string) => {
      await waitFor(() => expect(router.state.location.pathname).toBe(path))
      expect(screen.queryByRole('dialog', { name: '내 PC 작업' })).not.toBeInTheDocument()
      await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
      expect(trigger()).not.toHaveFocus()
    }
    await input.keyboard('{Escape}')
    await waitFor(() => expect(trigger()).toHaveFocus())

    await reopen()
    await input.click(screen.getByRole('link', { name: '실행 환경 자세히 보기' }))
    await leftForAnotherScreen('/environment')

    await reopen()
    await input.click(row('TC-2 · 작업 2'))
    await leftForAnotherScreen('/rounds/3/runs/TC-2/2')
  })

  test.each([
    ['pc', 'claude', '12회차 · 슬롯 대기'],
    ['provider', 'codex', '12회차 · Codex CLI 동시 실행 한도 도달'],
    ['both', 'claude', '12회차 · 슬롯 대기 · Claude Code 동시 실행 한도 도달'],
    ['unknown', 'codex', '12회차'],
  ] as const)('슬롯 대기는 찬 한도가 %s이면 %s 작업에 「%s」로 적는다', async (scope, provider, text) => {
    server.jobs = [job(1, { waitReason: 'slot', slotWait: { scope, provider } })]
    const { list } = await open()
    expect(await list.findByRole('link', { name: 'TC-1 · 작업 1' })).toHaveAccessibleDescription(text)
  })

  test('경과 시간은 흐르고, 종료를 확인하지 못한 실행은 읽은 값에 머문다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.jobs = [running(1, { since: '2026-12-25T00:09:30Z' }), running(2, { phase: 'exit_unconfirmed' })]
    const { list } = await open()
    await list.findByRole('link', { name: 'TC-1 · 작업 1' })
    expect(row('TC-1 · 작업 1')).toHaveAccessibleDescription(/ · 3\d초 경과$/)

    await wait(60_000)
    expect(row('TC-1 · 작업 1')).toHaveAccessibleDescription(/ · 1분 경과$/)
    expect(row('TC-2 · 작업 2')).toHaveAccessibleDescription(/ · 2분 경과$/)
  })

  test('작업이 없으면 그렇게 적고, 읽지 못하면 다시 시도한다', async () => {
    msw.use(
      http.get(endpoint('/me/workload'), ({ request }) =>
        new URL(request.url).searchParams.get('view') === 'jobs' ? refusal('INVALID_PAYLOAD', 422) : workload(request),
      ),
    )
    const { list, input } = await open()
    expect(await list.findByText('작업 목록을 불러오지 못했습니다.')).toBeVisible()

    const held = holdResponse()
    msw.use(
      http.get(endpoint('/me/workload'), async ({ request }) => {
        await held.pending
        return workload(request)
      }),
    )
    await input.click(list.getByRole('button', { name: '다시 시도' }))
    expect(list.getByRole('button', { name: '다시 시도' })).toHaveAttribute('aria-disabled', 'true')
    held.release()
    expect(await list.findByText('작업 없음')).toBeVisible()
  })

  test('첫 응답을 받기 전에는 불러오는 중이다', async () => {
    const held = holdResponse()
    msw.use(
      http.get(endpoint('/me/workload'), async ({ request }) => {
        if (new URL(request.url).searchParams.get('view') === 'jobs') await held.pending
        return workload(request)
      }),
    )
    const { list } = await open()
    expect(list.getByText('불러오는 중')).toBeVisible()
    held.release()
    expect(await list.findByText('작업 없음')).toBeVisible()
  })
})

const many = (count: number) => Array.from({ length: count }, (_, index) => job(index + 1))
const rows = () => screen.queryAllByRole('link', { name: /^TC-/ })

describe('긴 목록', () => {
  test('세 건 뒤를 펼치고, 다음 50건은 새로 나온 첫 작업에 초점을 둔다', async () => {
    server.jobs = many(60)
    const { list, input } = await open()
    const more = await list.findByRole('button', { name: '57건 더 보기' })
    expect(rows()).toHaveLength(3)
    expect(list.queryByRole('button', { name: '다음 작업 보기' })).not.toBeInTheDocument()

    await input.click(more)
    expect(rows()).toHaveLength(50)
    await input.click(list.getByRole('button', { name: '다음 작업 보기' }))
    await waitFor(() => expect(row('TC-51 · 작업 51')).toHaveFocus())
    expect(rows()).toHaveLength(60)
    // 다음 작업은 첫 쪽부터 그 쪽까지 읽는다.
    expect(server.reads).toEqual(['summary', 'jobs', 'jobs', 'jobs@p50'])
    expect(list.queryByRole('button', { name: '다음 작업 보기' })).not.toBeInTheDocument()

    await input.click(list.getByRole('button', { name: '접기' }))
    expect(rows()).toHaveLength(3)
  })

  test('다음 페이지를 읽지 못하면 받은 줄을 남기고, 키가 거절되면 첫 페이지부터 한 번 다시 읽는다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.jobs = many(110)
    const { list, input } = await open()
    await input.click(await list.findByRole('button', { name: '107건 더 보기' }))
    const fail = () => msw.use(http.get(endpoint('/me/workload'), () => new HttpResponse(null, { status: 500 })))
    const nextPage = () => list.getByRole('button', { name: '다음 작업 보기' })
    const failure = () => list.queryByText('다음 작업을 불러오지 못했습니다.')
    /** 다음 페이지의 키를 한 번 거절한다. 거절한 뒤의 첫 쪽은 `firstPage`로 바꿀 수 있다. */
    const reject = (firstPage?: () => Response) => {
      let rejected = false
      msw.use(
        http.get(endpoint('/me/workload'), ({ request }) => {
          if (!new URL(request.url).searchParams.has('pageAfter'))
            return (rejected ? firstPage?.() : undefined) ?? workload(request)
          if (rejected) return workload(request)
          rejected = true
          return refusal('INVALID_PAYLOAD', 422)
        }),
      )
    }

    fail()
    await input.click(nextPage())
    await waitFor(() => expect(failure()).toBeVisible())
    expect(rows()).toHaveLength(50)

    // 목록이 새로 바뀌면 앞의 실패는 지운다.
    msw.resetHandlers()
    changed('detail')
    await wait(2_000)
    expect(failure()).not.toBeInTheDocument()

    // 신호로 다시 읽다가 실패한 것은 다음 작업의 실패가 아니다.
    msw.use(http.get(endpoint('/me/workload'), () => refusal('INVALID_PAYLOAD', 422)))
    changed('detail')
    await wait(2_000)
    expect(failure()).not.toBeInTheDocument()
    msw.resetHandlers()

    // 거절된 뒤 첫 페이지도 읽지 못하면 다음에 읽을 쪽은 그대로다.
    reject(() => new HttpResponse(null, { status: 500 }))
    await input.click(nextPage())
    await waitFor(() => expect(failure()).toBeVisible())

    msw.resetHandlers()
    server.jobs = [job(999), ...many(110)]
    server.reads = []
    reject()
    await input.click(list.getByRole('button', { name: '다시 시도' }))
    // 새 작업이 첫 페이지에 들어와도 초점은 다음 페이지의 첫 줄이다.
    await waitFor(() => expect(row('TC-50 · 작업 50')).toHaveFocus())
    expect(server.reads).toEqual(['jobs', 'jobs', 'jobs@p50'])
    expect(rows()).toHaveLength(100)

    // 불러온 페이지를 다시 읽다가 거절돼도 잘린 목록을 남기지 않는다.
    msw.resetHandlers()
    server.reads = []
    reject()
    changed('detail')
    await wait(2_000)
    expect(server.reads).toEqual(['jobs', 'jobs', 'jobs@p50'])
    expect(rows()).toHaveLength(100)
  })

  test('다음 페이지를 읽는 동안 신호가 오면 그 페이지를 붙이고 지금 쪽수만큼 다시 읽는다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.jobs = many(60)
    const { list, input } = await open()
    await input.click(await list.findByRole('button', { name: '57건 더 보기' }))
    const held = holdResponse()
    holdFirstNextPage(held)
    server.reads = []
    await input.click(list.getByRole('button', { name: '다음 작업 보기' }))

    server.jobs = [job(99), ...many(60)]
    changed('summary')
    await wait(2_000)
    expect(server.reads).toEqual(['jobs', 'jobs@p50'])
    held.release()
    await waitFor(() => expect(row('TC-51 · 작업 51')).toHaveFocus())

    await waitFor(() => expect(rows()).toHaveLength(61))
    expect(server.reads).toEqual(['jobs', 'jobs@p50', 'jobs', 'jobs@p50'])
    expect(rows()[0]).toHaveAccessibleName('TC-99 · 작업 99')
    expect(row('TC-51 · 작업 51')).toHaveFocus()
  })

  /** 60건 가운데 첫 쪽을 펼쳐 둔다. */
  async function openExpanded() {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.jobs = many(60)
    const shown = await open()
    await shown.input.click(await shown.list.findByRole('button', { name: '57건 더 보기' }))
    return { ...shown, next: () => shown.input.click(shown.list.getByRole('button', { name: '다음 작업 보기' })) }
  }
  const setVisibility = (state: DocumentVisibilityState) => {
    const spy = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(state)
    act(() => void document.dispatchEvent(new Event('visibilitychange')))
    return spy
  }

  test('다음 페이지를 기다리는 중에 서버에 다시 연결하면 그 요청에 묶이지 않는다', async () => {
    const { next } = await openExpanded()
    const held = holdResponse()
    holdFirstNextPage(held)
    await next()

    act(() => streams.current()?.fail())
    await waitFor(() => expect(rows()).toHaveLength(0))
    await wait(3_000)
    expect(rows()).toHaveLength(60)
    held.release()
  })

  test('목록을 읽는 중에 누르고 탭을 숨기면 새로 읽지 않고, 돌아오면 누른 쪽까지 읽는다', async () => {
    const { next } = await openExpanded()
    const held = holdResponse()
    holdWorkload(held, () => true)
    changed('detail')
    await wait(1_500)
    await next()

    server.reads = []
    const visibility = setVisibility('hidden')
    held.release()
    await wait(2_000)
    expect(server.reads).toEqual([])

    visibility.mockRestore()
    setVisibility('visible').mockRestore()
    await waitFor(() => expect(rows()).toHaveLength(60))
  })

  test('세 쪽을 불러온 뒤 신호를 모으는 사이에 눌러도 다음 쪽까지 읽는다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.jobs = many(160)
    const { list, input } = await open()
    await input.click(await list.findByRole('button', { name: '157건 더 보기' }))
    const next = () => input.click(list.getByRole('button', { name: '다음 작업 보기' }))
    await next()
    await waitFor(() => expect(rows()).toHaveLength(100))
    await next()
    await waitFor(() => expect(rows()).toHaveLength(150))

    server.reads = []
    changed('summary')
    await next()
    await waitFor(() => expect(row('TC-151 · 작업 151')).toHaveFocus())
    await wait(2_000)
    expect(server.reads).toEqual(['jobs', 'jobs@p50', 'jobs@p100', 'jobs@p150'])
    expect(rows()).toHaveLength(160)
  })

  test('답을 받은 뒤에 취소한 읽기는 합계를 덮어쓰지 않는다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.jobs = [job(1)]
    const { list, client } = await open()
    await list.findByRole('link', { name: 'TC-1 · 작업 1' })
    const send = globalThis.fetch
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const response = await send(input, init)
      const read = response.json.bind(response)
      // 본문을 다 읽은 순간에 닫기·숨김처럼 취소한다.
      response.json = async () => {
        const body: unknown = await read()
        void client.cancelQueries({ queryKey: ['workload', user.id] })
        return body
      }
      return response
    })

    server.jobs = [job(1), job(2)]
    server.reads = []
    changed('detail')
    await wait(2_000)
    expect(server.reads).toEqual(['jobs'])
    expect(client.getQueryData<Workload>(['workload', user.id, 'summary'])?.waiting).toBe(1)
    expect(rows()).toHaveLength(1)
  })

  test('받은 줄이 다 보이는 묶음은 펼치기 없이 다음 페이지를 읽는다', async () => {
    server.jobs = [
      ...Array.from({ length: 48 }, (_, index) => running(index + 1)),
      ...Array.from({ length: 12 }, (_, index) => job(index + 49)),
    ]
    const { list, input } = await open()
    await list.findByRole('button', { name: '45건 더 보기' })
    expect(rows()).toHaveLength(3 + 2)
    expect(list.getAllByRole('button', { name: /더 보기$/ })).toHaveLength(1)

    await input.click(list.getByRole('button', { name: '다음 작업 보기' }))
    await waitFor(() => expect(row('TC-51 · 작업 51')).toHaveFocus())
    expect(rows()).toHaveLength(3 + 12)
  })

  test('서버 연결이 끊겼다 돌아와도 펼친 상태와 불러온 페이지가 남는다', async () => {
    server.jobs = many(60)
    const { list, input } = await open()
    await input.click(await list.findByRole('button', { name: '57건 더 보기' }))
    await input.click(list.getByRole('button', { name: '다음 작업 보기' }))
    await waitFor(() => expect(rows()).toHaveLength(60))

    act(() => onlineManager.setOnline(false))
    await waitFor(() => expect(rows()).toHaveLength(0))
    act(() => onlineManager.setOnline(true))
    await waitFor(() => expect(rows()).toHaveLength(60))
    expect(list.getByRole('button', { name: '접기' })).toBeVisible()
  })

  test('다시 읽어도 펼친 상태와 초점이 남고, 초점을 둔 작업이 사라지면 가까운 줄로 옮긴다', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    server.jobs = many(60)
    const { list, input } = await open()
    await input.click(await list.findByRole('button', { name: '57건 더 보기' }))
    await input.click(list.getByRole('button', { name: '다음 작업 보기' }))
    await waitFor(() => expect(row('TC-51 · 작업 51')).toHaveFocus())

    // 단계만 바뀌면 불러온 페이지를 그대로 읽는다.
    server.reads = []
    changed('detail')
    await wait(2_000)
    expect(server.reads).toEqual(['jobs', 'jobs@p50'])
    expect(rows()).toHaveLength(60)
    expect(row('TC-51 · 작업 51')).toHaveFocus()

    // 작업 구성이 바뀌면 첫 페이지부터 읽는다.
    act(() => row('TC-5 · 작업 5').focus())
    server.jobs = server.jobs.filter((item) => item.jobId !== 'job-5')
    server.reads = []
    changed('summary')
    await wait(1_000)
    await waitFor(() => expect(row('TC-6 · 작업 6')).toHaveFocus(), afterOneSecond)
    expect(server.reads).toEqual(['jobs'])
    expect(rows()).toHaveLength(50)
    expect(list.getByRole('button', { name: '접기' })).toBeVisible()
    expect(list.getByRole('button', { name: '다음 작업 보기' })).toBeVisible()
  })
})

describe('끊긴 상태', () => {
  test('PC가 끊기면 칩에 멈춘 대기를 잇고, 서버에 닿지 않으면 남은 작업만 적는다', async () => {
    server.jobs = [running(1), job(2)]
    const { list } = await open()
    await list.findByRole('link', { name: 'TC-1 · 작업 1' })
    act(() => row('TC-1 · 작업 1').focus())

    server.view = { ...connected, connection: 'offline', slots: null }
    server.connection = 'offline'
    environmentChanged(user.id)
    expect(
      await screen.findByRole('button', { name: /^실행 환경 · 오프라인 · \d\d:\d\d · 대기 1건 멈춤$/, hidden: true }),
    ).toBeInTheDocument()

    act(() => onlineManager.setOnline(false))
    expect(await list.findByText('슬롯 미확인 · 남은 작업 2건')).toBeVisible()
    expect(list.queryByRole('link', { name: /^TC-/ })).not.toBeInTheDocument()
    // 초점은 감춘 줄에서 팝오버로 옮긴다.
    expect(screen.getByRole('dialog', { name: '내 PC 작업' })).toHaveFocus()

    act(() => onlineManager.setOnline(true))
    expect(await list.findByRole('link', { name: 'TC-1 · 작업 1' })).toBeVisible()
    expect(list.getByRole('link', { name: '실행 환경 자세히 보기' })).toBeVisible()
  })
})
