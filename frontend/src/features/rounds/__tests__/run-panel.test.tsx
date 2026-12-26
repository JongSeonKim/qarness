import '@testing-library/jest-dom/vitest'

import { onlineManager } from '@tanstack/react-query'
import { act, screen, waitFor, within } from '@testing-library/react'
import { delay, http, HttpResponse } from 'msw'
import { toast } from 'sonner'
import { afterEach, beforeEach, describe, expect, onTestFinished, test, vi } from 'vitest'

import type {
  Attempt,
  Batch,
  BatchResult,
  CancelWaiting,
  Cleanup,
  ContractError,
  ExecutionView,
  Observation,
  Reason,
  RoundView,
  RunAbortCause,
  RunDetail,
  Step,
  StopView,
  WaitingCancelled,
} from '@/api/schema.gen'
import { endpoint, item, project, setupCatalogServer, show, user } from '@/test/catalog-page'
import { clickTwiceBeforeRender } from '@/test/click-twice-before-render'
import { refusal } from '@/test/contract-error'
import { connectedEnvironment } from '@/test/environment'
import { environmentChanged, roundChanged, signal, streamPosition, streams } from '@/test/event-source'
import { holdRequest } from '@/test/hold-response'
import {
  builtinProfile as builtin,
  chooseTableView,
  runAttempt as attempt,
  runDetail,
  runRound,
  runTc as tc,
} from '@/test/runs'

const server = setupCatalogServer()
beforeEach(chooseTableView)
const path = endpoint('/projects/' + project.id)

afterEach(() => {
  toast.dismiss()
  localStorage.clear()
  act(() => onlineManager.setOnline(true))
})

const aborted = (abortCause: RunAbortCause, over: Partial<Attempt> = {}) =>
  attempt({ status: 'aborted', abortCause, ...over })
const second = (over: Partial<Attempt> = {}) =>
  attempt({ runId: 'dddddddd-0000-4000-8000-000000000002', attemptNo: 2, ...over })
const other = { requesterId: 'eeeeeeee-0000-4000-8000-000000000001', requesterName: 'other@example.org' }
const step = (position: number, title: string, over: Partial<Step> = {}): Step => ({
  stepId: String(position),
  position,
  title,
  evidence: [],
  ...over,
})
const seen = (over: Partial<Observation> = {}): Observation => ({
  launchId: 'dddddddd-0000-4000-8000-000000000001',
  provider: 'claude',
  cliVersion: '1.0.0',
  appliedRevision: 1,
  observedModel: 'mock-exec',
  source: 'provider_event',
  ...over,
})

function detailOf(shown: Attempt, over: Partial<RunDetail> = {}): RunDetail {
  return runDetail({
    attempt: shown,
    tcRevision: 2,
    steps: [{ stepId: '1', position: 1, title: '첫 단계', evidence: [] }],
    daemonConnection: shown.status === 'waiting' || shown.status === 'running' ? 'connected' : 'none',
    ...(shown.abortCause ? { abortCause: shown.abortCause } : {}),
    ...over,
  })
}

const round = (attempts: Attempt[], phase: RoundView['phase'] = 'in_progress'): RoundView =>
  runRound({ phase, cases: [{ ...tc, attempts }] })

/** 서버의 값이 바뀌었다는 신호다. 회차 화면과 실행 환경을 다시 읽는다. */
function changed() {
  roundChanged(project.id, project.id)
  environmentChanged(user.id)
}

/** 서버가 지금 답하는 시도들이다. 시험이 바꿔 가며 쓴다. */
function serve(
  attempts: Attempt[],
  details: Partial<RunDetail> = {},
  options: { phase?: RoundView['phase']; canWrite?: boolean } = {},
) {
  const current: {
    attempts: Attempt[]
    details: Partial<RunDetail>
    fail: boolean
    phase: RoundView['phase']
    canWrite: boolean
  } = {
    attempts,
    details,
    fail: false,
    phase: options.phase ?? 'in_progress',
    canWrite: options.canWrite ?? true,
  }
  server.use(
    http.get('*/api/v1/console/me/daemon', () => HttpResponse.json({ ...connectedEnvironment, profiles: [builtin] })),
    http.get(path + '/execution-view', ({ request }): Response => {
      const query = new URL(request.url).searchParams
      const screenName = query.get('screen') as 'S4' | 'S6' | 'S7'
      const view: ExecutionView = {
        ...streamPosition,
        canWriteRounds: current.canWrite,
        screen: screenName,
        rounds: [round(current.attempts, current.phase)],
      }
      if (screenName !== 'S7') return HttpResponse.json(view)
      if (current.fail) {
        return HttpResponse.json<ContractError>(
          { code: 'UNAVAILABLE', reason: 'UNAVAILABLE', retryable: true },
          { status: 503 },
        )
      }
      const found = current.attempts.find((entry) => entry.runId === query.get('runId'))!
      return HttpResponse.json<ExecutionView>({ ...view, detail: detailOf(found, current.details) })
    }),
  )
  return current
}

const address = '/rounds/12/runs/QA-001/1?project=QA'
const failed = '요청하지 못했습니다. 다시 시도하세요.'
const panel = () => screen.findByRole('region', { name: '실행 상세' })
const title = () => screen.getByRole('heading', { name: 'QA-001 로그인 검사' })
const name = () => screen.getByRole('link', { name: 'QA-001 로그인 검사' })
const tab = (label: string) => screen.getByRole('tab', { name: label })
const attemptTrigger = (no: number) =>
  screen.getByRole('button', { name: new RegExp(`^시도 #${no} .*다른 시도 고르기$`) })
const attemptRow = (no: number) =>
  within(screen.getByRole('group', { name: '시도' })).getByRole('button', { name: new RegExp(`^#${no} `) })

test('프로바이더 확인 대기에는 그 시도에 고정한 프로바이더를 적는다', async () => {
  // 지금 고른 프로필은 Claude Code다.
  serve([attempt({ waitReason: 'not_ready', waitProvider: 'codex' })])
  const page = show('/rounds/12?project=QA')
  expect(await screen.findByRole('cell', { name: /Codex CLI 확인 대기/ })).toBeVisible()
  expect(screen.getByRole('cell', { name: '없음' })).toBeVisible()

  await page.input.click(name())
  const detail = await panel()
  expect(within(detail.querySelector('header')!).getByText('Codex CLI 확인 대기')).toBeVisible()
})

test('열어 둔 시도의 run.changed 신호만 받아도 상세를 다시 읽는다', async () => {
  const state = serve([startedRun()])
  show(address + '&tab=environment')
  await within(await panel()).findByText('TC 저장 버전')

  state.details = { ...state.details, deviceName: '다른 PC' }
  signal({ type: 'run.changed', entityId: startedRun().runId, projectId: project.id })
  expect(await within(await panel()).findByText('다른 PC')).toBeVisible()
})

test('TC 이름을 누르면 최신 시도를 열고 닫으면 그 이름으로 초점이 돌아온다', async () => {
  serve([aborted('timeout'), second()])
  const page = show('/rounds/12?project=QA')
  await page.input.click(await screen.findByRole('link', { name: 'QA-001 로그인 검사' }))
  await waitFor(() => expect(title()).toHaveFocus())
  expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/2')

  // Esc는 전체 화면을 나누어 보기로 돌리고, 그다음에 상세를 닫는다.
  await page.input.click(screen.getByRole('button', { name: '전체 화면' }))
  act(() => title().focus())
  await page.input.keyboard('{Escape}')
  expect(screen.getByRole('button', { name: '전체 화면' })).toHaveAttribute('aria-pressed', 'false')
  await page.input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('region', { name: '실행 상세' })).not.toBeInTheDocument())
  await waitFor(() => expect(name()).toHaveFocus())
  expect(page.router.state.location.pathname).toBe('/rounds/12')
})

test('주소로 열면 그 시도와 탭을 보이고 새 시도가 생겨도 보던 시도를 지킨다', async () => {
  const state = serve([aborted('timeout')])
  const page = show(address + '&tab=environment')
  await waitFor(async () => expect(within(await panel()).getByText('TC 저장 버전')).toBeVisible())
  expect(tab('환경')).toHaveAttribute('aria-selected', 'true')
  expect(title()).toHaveFocus()

  expect(screen.queryByRole('button', { name: /다른 시도 고르기/ })).not.toBeInTheDocument()

  state.attempts = [aborted('timeout'), second()]
  changed()
  const trigger = await screen.findByRole('button', { name: /^시도 #1 .*다른 시도 고르기$/ })
  expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/1')

  trigger.focus()
  await page.input.keyboard('{ArrowDown}')
  expect(attemptRow(1)).toHaveFocus()
  expect(attemptRow(1)).toHaveAttribute('aria-pressed', 'true')

  state.attempts = [...state.attempts, attempt({ attemptNo: 3, runId: 'dddddddd-0000-4000-8000-000000000003' })]
  changed()
  expect(await within(screen.getByRole('group', { name: '시도' })).findByRole('button', { name: /^#3 / })).toBeVisible()
  expect(attemptRow(1)).toHaveFocus()
  expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/1')

  await page.input.keyboard('{Home}{ArrowUp}{ArrowDown}')
  expect(attemptRow(2)).toHaveFocus()
  await page.input.keyboard('{Enter}')
  await waitFor(() => expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/2'))
  expect(attemptTrigger(2)).toHaveFocus()
  expect(tab('환경')).toHaveAttribute('aria-selected', 'true')

  await page.input.keyboard(' ')
  expect(attemptRow(2)).toHaveFocus()
  await page.input.tab({ shift: true })
  expect(attemptTrigger(2)).toHaveFocus()
  expect(attemptTrigger(2)).toHaveAttribute('aria-expanded', 'false')

  await page.input.keyboard('{Enter}')
  await page.input.tab()
  expect(screen.queryByRole('group', { name: '시도' })).not.toBeInTheDocument()
  expect(attemptTrigger(2)).not.toHaveFocus()

  await page.input.click(attemptTrigger(2))
  await page.input.keyboard('{Escape}')
  expect(attemptTrigger(2)).toHaveFocus()
  expect(attemptTrigger(2)).toHaveAttribute('aria-expanded', 'false')
  await page.input.keyboard('{Escape}')
  await waitFor(() => expect(page.router.state.location.pathname).toBe('/rounds/12'))
})

test('다시 읽어 상태가 바뀌어도 고른 탭과 초점을 지키고, 읽지 못하면 마지막 값을 남긴다', async () => {
  const state = serve([attempt()])
  const page = show(address)
  await screen.findByRole('tab', { name: '증거' })
  await page.input.click(tab('증거'))
  expect(tab('증거')).toHaveFocus()

  state.attempts = [attempt({ status: 'running' })]
  changed()
  await waitFor(async () => expect(within(await panel()).getAllByText('시작하는 중')[0]).toBeVisible())
  expect(tab('증거')).toHaveAttribute('aria-selected', 'true')
  expect(tab('증거')).toHaveFocus()

  state.fail = true
  changed()
  await waitFor(async () => expect(within(await panel()).getByRole('button', { name: '다시 시도' })).toBeVisible())
  expect(tab('증거')).toBeVisible()
})

test.each([
  ['대기', attempt({ waitReason: 'login' }), attempt({ waitReason: 'login', ...other })],
  ['시작 못 함', aborted('spawn_failed'), aborted('spawn_failed', other)],
])('%s 안내의 해결 링크는 실행자 본인에게만 둔다', async (_, mine, theirs) => {
  const state = serve([mine], { daemonConnection: 'offline' })
  show(address)
  await waitFor(async () => expect(within(await panel()).getAllByRole('link')).toHaveLength(1))

  state.attempts = [theirs]
  changed()
  await waitFor(async () => expect(within(await panel()).getByText('실행자 other@example.org')).toBeVisible())
  expect(within(await panel()).queryByRole('link')).not.toBeInTheDocument()
})

test('표에 없는 끝난 사유가 와도 시도와 단계를 보인다', async () => {
  serve([aborted('something_new' as RunAbortCause)])
  show(address)
  await waitFor(async () => expect(within(await panel()).getByText('첫 단계')).toBeVisible())
  expect(within(await panel()).getByRole('button', { name: '이 TC 실행' })).toBeEnabled()
})

test('「이 TC 실행」은 다음 시도를 요청하고 접수한 새 시도를 보인다', async () => {
  const state = serve([aborted('timeout')])
  const sent: Batch[] = []
  server.use(
    http.post(endpoint(`/rounds/${project.id}/runs`), async ({ request }) => {
      const body = (await request.json()) as Batch
      sent.push(body)
      state.attempts = [aborted('timeout'), second()]
      return HttpResponse.json<BatchResult>({
        items: body.items.map((entry) => ({
          tcId: entry.tcId,
          itemKey: entry.itemKey,
          state: 'accepted',
          runId: second().runId,
          attemptNo: 2,
        })),
      })
    }),
  )
  const page = show(address)
  const run = await screen.findByRole('button', { name: '이 TC 실행' })
  await waitFor(() => expect(run).toBeEnabled())
  await page.input.click(run)
  const dialog = await screen.findByRole('dialog', { name: '선택한 TC 실행' })
  await page.input.click(await within(dialog).findByRole('button', { name: '1개 실행' }))

  await waitFor(() => expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/2'))
  expect(sent[0]!.items).toMatchObject([{ tcId: item.id, expectedAttemptNo: 1 }])
  await waitFor(() => expect(name()).toHaveFocus())
})

test('접수한 시도에서 이전 시도로 돌아가도 목록과 초점을 지킨다', async () => {
  const first = aborted('timeout')
  const state = serve([first])
  const oldDetail = holdRequest()
  onTestFinished(oldDetail.release)
  let submitted = false
  server.use(
    http.get(path + '/execution-view', async ({ request }) => {
      const query = new URL(request.url).searchParams
      if (submitted && query.get('runId') === first.runId) {
        await oldDetail.waitForRelease()
      }
    }),
    http.post(endpoint(`/rounds/${project.id}/runs`), async ({ request }) => {
      const body = (await request.json()) as Batch
      state.attempts = [first, second()]
      submitted = true
      return HttpResponse.json<BatchResult>({
        items: body.items.map(({ tcId, itemKey }) => ({
          tcId,
          itemKey,
          state: 'accepted',
          runId: second().runId,
          attemptNo: 2,
        })),
      })
    }),
  )
  const page = show(address)
  const execute = await screen.findByRole('button', { name: '이 TC 실행' })
  await waitFor(() => expect(execute).toBeEnabled())
  await page.input.click(execute)
  const dialog = await screen.findByRole('dialog', { name: '선택한 TC 실행' })
  await page.input.click(await within(dialog).findByRole('button', { name: '1개 실행' }))
  await waitFor(() => expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/2'))

  await page.input.click(attemptTrigger(2))
  await page.input.click(attemptRow(1))
  await oldDetail.started
  expect(attemptTrigger(1)).toHaveFocus()
  await page.input.keyboard('{Enter}')
  expect(attemptRow(2)).toBeVisible()
  await page.input.keyboard('{Escape}')

  expect(attemptTrigger(1)).toHaveFocus()
})

test('상세가 회차보다 오래됐으면 현재 시도의 판정과 실행 버튼을 회차 상태에 맞춘다', async () => {
  const first = aborted('timeout')
  const running = second({ status: 'running', startedAt })
  const finished = { ...running, status: 'recorded', verdict: 'FAIL' } satisfies Attempt
  serve([first, running])
  server.use(
    http.get(path + '/execution-view', ({ request }) => {
      if (new URL(request.url).searchParams.get('screen') !== 'S6') return undefined
      return HttpResponse.json<ExecutionView>({
        ...streamPosition,
        projectSeq: streamPosition.projectSeq + 1,
        canWriteRounds: true,
        screen: 'S6',
        rounds: [round([first, finished])],
      })
    }),
  )

  const page = show('/rounds/12/runs/QA-001/2?project=QA')
  await screen.findByRole('tab', { name: '단계' })
  const region = await panel()
  expect(within(region).queryByRole('button', { name: '실행 중단' })).not.toBeInTheDocument()
  expect(within(region).queryByRole('button', { name: '실행 취소' })).not.toBeInTheDocument()
  expect(within(region).getByRole('button', { name: '이 TC 실행' })).toBeEnabled()

  const trigger = attemptTrigger(2)
  expect(trigger).toHaveAccessibleName(/^시도 #2 FAIL ·/)
  await page.input.click(trigger)
  expect(attemptRow(2)).toHaveAccessibleName(/^#2 FAIL ·/)
})

const list = () => screen.getByRole('region', { name: '회차 TC' })

test('목록이 상세에 덮이면 접수 결과를 상세가 보이고, 나누어 보기로 돌아오면 목록이 이어받는다', async () => {
  serve([aborted('timeout')])
  let sends = 0
  server.use(
    http.get(endpoint('/me/requests/:key'), () =>
      HttpResponse.json<ContractError>({ code: 'NOT_FOUND', reason: 'NOT_FOUND', retryable: false }, { status: 404 }),
    ),
    http.post(endpoint(`/rounds/${project.id}/runs`), async ({ request }) => {
      sends += 1
      if (sends === 1) return HttpResponse.error()
      const body = (await request.json()) as Batch
      return HttpResponse.json<BatchResult>({
        items: body.items.map((entry) => ({
          tcId: entry.tcId,
          itemKey: entry.itemKey,
          state: 'rejected',
          error: { code: 'RUN_ALREADY_ACTIVE', reason: 'RUN_ALREADY_ACTIVE', retryable: false },
        })),
      })
    }),
  )
  const page = show(address)
  await page.input.click(await screen.findByRole('button', { name: '전체 화면' }))
  const run = screen.getByRole('button', { name: '이 TC 실행' })
  await waitFor(() => expect(run).toBeEnabled())
  await page.input.click(run)
  const dialog = await screen.findByRole('dialog', { name: '선택한 TC 실행' })
  await page.input.click(await within(dialog).findByRole('button', { name: '1개 실행' }))

  // 결과를 모르는 동안의 확인 동작은 덮인 목록이 아니라 상세에 하나만 있다.
  const recheck = await within(await panel()).findByRole('button', { name: '결과 다시 확인' })
  expect(screen.getAllByRole('button', { name: '결과 다시 확인' })).toHaveLength(1)
  await page.input.click(recheck)
  const refused = '실행 1건을 대기열에 추가하지 못했습니다.'
  await waitFor(async () => expect(within(await panel()).getByText(refused)).toBeVisible())
  expect(screen.getAllByText(refused)).toHaveLength(1)
  expect(title()).toHaveFocus()

  await page.input.click(screen.getByRole('button', { name: '나누어 보기' }))
  expect(within(list()).getByText(refused)).toBeVisible()
  expect(screen.getAllByText(refused)).toHaveLength(1)

  await page.input.click(screen.getByRole('button', { name: '닫기 · 회차 표로 돌아가기' }))
  await waitFor(() => expect(screen.queryByRole('region', { name: '실행 상세' })).not.toBeInTheDocument())
  expect(within(list()).getByText(refused)).toBeVisible()
})

test('그사이 새 시도가 생겨 「이 TC 실행」이 사라지면 초점은 상세 제목에 남는다', async () => {
  const state = serve([aborted('timeout')])
  server.use(
    http.post(endpoint(`/rounds/${project.id}/runs`), async ({ request }) => {
      const body = (await request.json()) as Batch
      state.attempts = [aborted('timeout'), second()]
      return HttpResponse.json<BatchResult>({
        items: body.items.map((entry) => ({
          tcId: entry.tcId,
          itemKey: entry.itemKey,
          state: 'rejected',
          error: { code: 'ATTEMPT_CHANGED', reason: 'ATTEMPT_CHANGED', retryable: false },
        })),
      })
    }),
  )
  const page = show(address)
  const run = await screen.findByRole('button', { name: '이 TC 실행' })
  await waitFor(() => expect(run).toBeEnabled())
  await page.input.click(run)
  const dialog = await screen.findByRole('dialog', { name: '선택한 TC 실행' })
  await page.input.click(await within(dialog).findByRole('button', { name: '1개 실행' }))

  await waitFor(() => expect(screen.queryByRole('button', { name: '이 TC 실행' })).not.toBeInTheDocument())
  expect(title()).toHaveFocus()
})

test.each([
  ['없는 시도 번호', [aborted('timeout')], '/rounds/12/runs/QA-001/9?project=QA'],
  ['숫자가 아닌 시도', [aborted('timeout')], '/rounds/12/runs/QA-001/abc?project=QA'],
  ['회차에 없는 TC', [aborted('timeout')], '/rounds/12/runs/QA-999/1?project=QA'],
  ['미실행 TC', [], '/rounds/12/runs/QA-001/1?project=QA'],
] as [string, Attempt[], string][])(
  '유효하지 않은 실행 주소(%s)는 회차 주소로 바꾸고 회차 제목에 초점을 준다',
  async (_, attempts, path) => {
    serve(attempts)
    const page = show(path)
    const heading = await screen.findByRole('heading', { level: 1, name: '배포' })
    await waitFor(() => expect(page.router.state.location.pathname).toBe('/rounds/12'))
    await waitFor(() => expect(heading).toHaveFocus())
    expect(page.router.history.length).toBe(1)
    expect(screen.queryByRole('region', { name: '실행 상세' })).not.toBeInTheDocument()
  },
)

test('실행 상세만 404면 회차를 한 번 다시 읽어 되살리고, 거절 안내는 상세 자리에만 남긴다', async () => {
  let roundReads = 0
  let runReads = 0
  server.use(
    http.get('*/api/v1/console/me/daemon', () => HttpResponse.json({ ...connectedEnvironment, profiles: [builtin] })),
    http.get(path + '/execution-view', ({ request }): Response => {
      const query = new URL(request.url).searchParams
      const screenName = query.get('screen') as 'S4' | 'S6' | 'S7'
      if (screenName === 'S7') {
        runReads += 1
        return HttpResponse.json<ContractError>(
          { code: 'NOT_FOUND', reason: 'NOT_FOUND', retryable: false },
          { status: 404 },
        )
      }
      if (screenName === 'S6') roundReads += 1
      return HttpResponse.json<ExecutionView>({
        ...streamPosition,
        canWriteRounds: false,
        screen: screenName,
        rounds: [round([aborted('timeout')])],
      })
    }),
  )
  show(address)
  await waitFor(() => expect(roundReads).toBeGreaterThan(1))
  await waitFor(async () =>
    expect(within(await panel()).getByText('프로젝트 또는 회차를 찾을 수 없습니다.')).toBeVisible(),
  )
  expect(within(await panel()).getByText('중단')).toBeVisible()
  expect(screen.queryByRole('button', { name: '이 TC 실행' })).not.toBeInTheDocument()
  expect(document.getElementById('run-panel-block')).toBeNull()

  // 다시 읽기가 되풀이되지 않고, 상세가 또 거절돼도 회차를 다시 가리지 않는다.
  const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 200)))
  await settle()
  const link = name()
  const [roundsRead, runsRead] = [roundReads, runReads]
  await settle()
  expect([roundReads, runReads]).toEqual([roundsRead, runsRead])
  changed()
  await waitFor(() => expect(runReads).toBeGreaterThan(runsRead))
  await settle()
  expect(link).toBeInTheDocument()
})

test('회차에 없는 시도라서 실행 상세가 404여도 읽어 둔 회차 목록은 남는다', async () => {
  serve([attempt()])
  const { queryClient, router } = show('/rounds?project=QA')
  await screen.findByRole('link', { name: '12회차 · 배포' })
  server.use(
    http.get(path + '/execution-view', ({ request }) =>
      new URL(request.url).searchParams.get('screen') === 'S7' ? refusal('NOT_FOUND', 404) : undefined,
    ),
  )

  act(() => router.history.push(address))
  await waitFor(async () =>
    expect(within(await panel()).getByText('프로젝트 또는 회차를 찾을 수 없습니다.')).toBeVisible(),
  )
  expect(queryClient.getQueryData(['rounds', user.id, project.id, 'list', ''])).toBeDefined()
})

test.each([
  ['회차가 확정되면', { phase: 'finalized' as const }],
  ['쓰기 권한이 사라지면', { canWrite: false }],
])('목록이 덮인 동안 %s 잠금 초점은 상세 제목으로 간다', async (_, change) => {
  const state = serve([aborted('timeout')])
  const page = show(address)
  const run = await screen.findByRole('button', { name: '이 TC 실행' })
  await waitFor(() => expect(run).toBeEnabled())
  await page.input.click(screen.getByRole('button', { name: '전체 화면' }))
  await screen.findByRole('button', { name: '나누어 보기' })
  const profileField = screen.getByRole('combobox', { name: '내 회차 프로필' })
  profileField.focus()
  expect(profileField).toHaveFocus()
  Object.assign(state, change)
  changed()
  await waitFor(() => expect(screen.queryByRole('combobox', { name: '내 회차 프로필' })).not.toBeInTheDocument())
  await waitFor(() => expect(title()).toHaveFocus())
})

test('시도의 상태가 바뀌면 경과 시간을 기다리지 않고 지금 시각으로 다시 계산한다', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  try {
    vi.setSystemTime(new Date('2026-12-24T05:00:00Z'))
    const state = serve([attempt()])
    show(address)
    expect(await within(await panel()).findByText('실행 대기')).toBeVisible()
    vi.setSystemTime(new Date('2026-12-24T05:04:00Z'))
    state.attempts = [attempt({ status: 'running', startedAt: '2026-12-24T05:03:00Z' })]
    changed()
    expect(await screen.findByText('1분 경과')).toBeVisible()
  } finally {
    vi.useRealTimers()
  }
})

test('판정과 이유, 끝난 실행의 단계 결과별 건수와 펼친 관찰·사유를 보인다', async () => {
  const reason = '<b>위험</b>\n둘째 줄'
  serve([attempt({ status: 'recorded', verdict: 'FAIL', startedAt: '2026-12-24T05:03:00Z' })], {
    verdictReason: reason,
    endedAt: '2026-12-24T05:05:00Z',
    steps: [
      step(1, '주문 조회', { outcome: 'passed', observation: '첫 줄\n둘째 줄' }),
      step(2, '응답 확인', { outcome: 'failed', observation: '<i>다른 응답</i>\n자세히' }),
      step(3, '재시도', { outcome: 'not_run', reason: '앞 단계가 실패해 실행하지 않았습니다.' }),
    ],
  })
  const page = show(address)
  await waitFor(async () => expect(within(await panel()).getByRole('region', { name: '1차 판정' })).toBeVisible())
  const region = await panel()
  const verdict = within(region).getByRole('region', { name: '1차 판정' })
  expect(within(verdict).getByText('FAIL')).toBeVisible()
  expect(within(verdict).getByText((_, node) => node?.tagName === 'P' && node.textContent === reason)).toBeVisible()
  expect(verdict.querySelector('b')).toBeNull()
  expect(within(region).getByText('AI 검토 없음')).toBeVisible()
  expect(within(region).getByText('통과 1 · 실패 1 · 실행 안 함 1')).toBeVisible()

  const passed = within(region).getByRole('button', { name: /주문 조회/ })
  await page.input.click(passed)
  expect(passed).toHaveAttribute('aria-expanded', 'true')
  expect(
    within(region).getByText((_, node) => node?.tagName === 'P' && node.textContent === '첫 줄\n둘째 줄'),
  ).toBeVisible()

  const failed = within(region).getByRole('button', { name: /응답 확인/ })
  await page.input.click(failed)
  expect(region.querySelector('i')).toBeNull()
  expect(
    within(region).getByText((_, node) => node?.tagName === 'P' && node.textContent === '<i>다른 응답</i>\n자세히'),
  ).toBeVisible()

  const notRun = within(region).getByRole('button', { name: /재시도/ })
  await page.input.click(notRun)
  expect(within(region).getByText('앞 단계가 실패해 실행하지 않았습니다.')).toBeVisible()
})

test.each(['unconfirmed', 'update_required'] as const)(
  '증거를 올리는 동안 받은 단계 결과를 보이고 PC 연결 상태가 %s이면 남은 파일을 알린다',
  async (daemonConnection) => {
    const state = serve([attempt({ status: 'running', startedAt: '2026-12-24T05:03:00Z' })], {
      pendingEvidence: 2,
      steps: [
        step(1, '주문 조회', { outcome: 'passed', observation: '조회했다' }),
        step(2, '응답 확인', { outcome: 'failed', observation: '다르다' }),
      ],
    })
    show(address)
    await waitFor(async () =>
      expect(within(await panel()).getByText('실행이 끝나 증거 파일 2개를 올리고 있습니다.')).toBeVisible(),
    )
    const region = await panel()
    expect(within(region).getByText('실행 중')).toBeVisible()
    expect(within(region).getByText('통과')).toBeVisible()
    expect(within(region).getByText('실패')).toBeVisible()
    expect(within(region).getByRole('button', { name: /응답 확인/ })).toHaveAttribute('aria-expanded', 'false')

    state.details = { ...state.details, daemonConnection, deviceName: 'QA-Desktop', lastSeenAt: startedAt }
    changed()
    const notice = await within(region).findByText(/실행은 끝났지만 증거 파일 2개를 아직 받지 못했습니다/)
    expect(notice).toHaveTextContent(
      '이후로 QA-Desktop의 상태를 확인하지 못했습니다. 실행은 끝났지만 증거 파일 2개를 아직 받지 못했습니다. PC를 켜고 연결하세요. 다시 연결되면 남은 파일을 자동으로 받습니다.',
    )
  },
)

test('시작 뒤 중단된 실행은 기록된 단계 결과를 보이고 나머지에만 기록 없음을 보인다', async () => {
  serve([aborted('model_mismatch', { startedAt: '2026-12-24T05:03:00Z' })], {
    steps: [step(1, '주문 조회', { outcome: 'passed' }), step(2, '응답 확인')],
  })
  show(address)
  await waitFor(async () => expect(within(await panel()).getByText('통과')).toBeVisible())
  const region = await panel()
  expect(within(region).getByText('중단되어 기록이 없음')).toBeVisible()
})

test('환경 탭은 관측한 모델을 적고, 확인하지 못했으면 요청한 모델과 나눠 적는다', async () => {
  const state = serve([attempt({ status: 'recorded', verdict: 'PASS', startedAt: '2026-12-24T05:03:00Z' })], {
    verdictReason: '모두 통과',
    observations: [seen({ provider: 'codex', observedModel: 'mock-other' })],
  })
  show(address + '&tab=environment')
  const region = await panel()
  await waitFor(() => expect(within(region).getByText('실제 모델')).toBeVisible())
  expect(within(region).getByText('Codex CLI · mock-other')).toBeVisible()
  state.details = { ...state.details, observations: [seen({ observedModel: null, source: 'unknown' })] }
  changed()
  expect(await within(region).findByText('실제 모델 미확인 · 요청한 모델: opus')).toBeVisible()
})

test.each([
  ['실행 중인 시도', () => startedRun()],
  ['시작하지 않은 시도', () => aborted('spawn_failed')],
])('%s의 환경 탭에는 실제 모델 줄을 두지 않는다', async (_, run) => {
  serve([run()])
  show(address + '&tab=environment')
  const region = await panel()
  expect(await within(region).findByText('TC 저장 버전')).toBeVisible()
  expect(within(region).queryByText('실제 모델')).not.toBeInTheDocument()
})

test('다시 읽어도 펼친 단계와 초점을 지키고 시도를 바꾸면 처음 모습으로 돌아간다', async () => {
  const state = serve(
    [
      attempt({ status: 'recorded', verdict: 'PASS', startedAt: '2026-12-24T05:03:00Z' }),
      second({ status: 'recorded', verdict: 'FAIL', startedAt: '2026-12-24T05:03:00Z' }),
    ],
    {
      verdictReason: '처음 이유',
      steps: [
        step(1, '주문 조회', { outcome: 'passed', observation: '조회 관찰' }),
        step(2, '응답 확인', { outcome: 'failed', observation: '다른 관찰' }),
      ],
    },
  )
  const page = show(address)
  await waitFor(() =>
    expect(within(screen.getByRole('region', { name: '실행 상세' })).getByText('처음 이유')).toBeVisible(),
  )
  const trigger = within(await panel()).getByRole('button', { name: /주문 조회/ })
  await page.input.click(trigger)
  expect(trigger).toHaveAttribute('aria-expanded', 'true')
  expect(within(await panel()).getByText('조회 관찰')).toBeVisible()

  state.details = { ...state.details, verdictReason: '바뀐 이유' }
  changed()
  await waitFor(() =>
    expect(within(screen.getByRole('region', { name: '실행 상세' })).getByText('바뀐 이유')).toBeVisible(),
  )
  const kept = within(await panel()).getByRole('button', { name: /주문 조회/ })
  expect(kept).toHaveAttribute('aria-expanded', 'true')
  expect(kept).toHaveFocus()
  expect(within(await panel()).getByText('조회 관찰')).toBeVisible()

  await page.input.click(attemptTrigger(1))
  await page.input.click(attemptRow(2))
  await waitFor(() => expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/2'))
  await waitFor(() =>
    expect(
      within(screen.getByRole('region', { name: '실행 상세' })).getByRole('button', { name: /주문 조회/ }),
    ).toHaveAttribute('aria-expanded', 'false'),
  )
  expect(within(await panel()).queryByText('조회 관찰')).not.toBeInTheDocument()
})

test('「이 TC 실행」이 꺼지는 순간 초점이 문서로 빠져도 상세 제목으로 옮긴다', async () => {
  serve([aborted('timeout')])
  show(address)
  const run = await screen.findByRole('button', { name: '이 TC 실행' })
  await waitFor(() => expect(run).toBeEnabled())
  act(() => run.focus())
  expect(run).toHaveFocus()

  // Safari에서 버튼이 꺼질 때 초점이 먼저 문서로 빠지고 blur를 받지 않는 경우를 만든다.
  Object.defineProperty(document, 'activeElement', { configurable: true, get: () => document.body })
  try {
    server.use(
      http.get('*/api/v1/console/me/daemon', () =>
        HttpResponse.json({ ...connectedEnvironment, connection: 'offline', profiles: [builtin] }),
      ),
    )
    changed()
    await waitFor(() => expect(run).toBeDisabled())
  } finally {
    Reflect.deleteProperty(document, 'activeElement')
  }
  await waitFor(() => expect(title()).toHaveFocus())
})

test('관찰과 사유가 비어 있는 단계는 펼침 버튼과 빈 문단을 두지 않는다', async () => {
  serve([attempt({ status: 'recorded', verdict: 'PASS', startedAt: '2026-12-24T05:03:00Z' })], {
    verdictReason: '모두 통과',
    steps: [
      step(1, '빈 단계', { outcome: 'passed', observation: '   ', reason: '\n\t' }),
      step(2, '관찰만 있는 단계', { outcome: 'failed', observation: '관찰 내용', reason: '  ' }),
    ],
  })
  const page = show(address)
  const region = await panel()
  await waitFor(() => expect(within(region).getByText('빈 단계')).toBeVisible())
  const emptyRow = within(region).getByText('빈 단계').closest('li')!
  expect(within(emptyRow).queryByRole('button')).not.toBeInTheDocument()
  expect(emptyRow.querySelector('svg')).toBeNull()
  expect(emptyRow.querySelector('p')).toBeNull()
  expect(within(emptyRow).getByText('통과')).toBeVisible()

  const onlyObservation = within(region).getByRole('button', { name: /관찰만 있는 단계/ })
  await page.input.click(onlyObservation)
  const paragraphs = onlyObservation.closest('li')!.querySelectorAll('p')
  expect(paragraphs).toHaveLength(1)
  expect(paragraphs[0]).toHaveTextContent('관찰 내용')
})

test('꺼진 실행 버튼 밖으로 초점이 옮겨진 뒤 바탕을 눌러 다시 그려도 제목이 초점을 받지 않는다', async () => {
  const state = serve([aborted('timeout')])
  show(address + '&tab=environment')
  const run = await screen.findByRole('button', { name: '이 TC 실행' })
  await waitFor(() => expect(run).toBeEnabled())
  act(() => run.focus())
  const elsewhere = screen.getByRole('tab', { name: '환경' })
  // Safari처럼 버튼이 꺼지며 초점이 다른 요소로 옮겨질 때 blur가 오지 않는 상황을 만든다.
  const noBlur = (event: FocusEvent) => event.stopPropagation()
  run.addEventListener('focusout', noBlur)

  server.use(
    http.get('*/api/v1/console/me/daemon', () =>
      HttpResponse.json({ ...connectedEnvironment, connection: 'offline', profiles: [builtin] }),
    ),
  )
  try {
    Object.defineProperty(document, 'activeElement', { configurable: true, get: () => elsewhere })
    changed()
    await waitFor(() => expect(run).toBeDisabled())

    Object.defineProperty(document, 'activeElement', { configurable: true, get: () => document.body })
    state.details = { ...state.details, deviceName: '다른 PC' }
    changed()
    await waitFor(async () => expect(within(await panel()).getByText('다른 PC')).toBeVisible())
  } finally {
    run.removeEventListener('focusout', noBlur)
    Reflect.deleteProperty(document, 'activeElement')
  }
  expect(title()).not.toHaveFocus()
})

test('같은 시도에서 단계와 환경 탭을 오가도 펼친 단계를 유지한다', async () => {
  serve([attempt({ status: 'recorded', verdict: 'PASS', startedAt: '2026-12-24T05:03:00Z' })], {
    verdictReason: '모두 통과',
    steps: [step(1, '주문 조회', { outcome: 'passed', observation: '조회 관찰' })],
  })
  const page = show(address)
  const region = await panel()
  await waitFor(() => expect(within(region).getByText('통과', { exact: true })).toBeVisible())
  const trigger = within(region).getByRole('button', { name: /주문 조회/ })
  await page.input.click(trigger)
  expect(trigger).toHaveAttribute('aria-expanded', 'true')

  await page.input.click(tab('환경'))
  await waitFor(() => expect(within(region).getByText('TC 저장 버전')).toBeVisible())
  expect(tab('환경')).toHaveAttribute('aria-selected', 'true')
  expect(screen.queryByText('조회 관찰')).not.toBeInTheDocument()

  await page.input.click(tab('단계'))
  await waitFor(() => expect(tab('단계')).toHaveAttribute('aria-selected', 'true'))
  const kept = within(await panel()).getByRole('button', { name: /주문 조회/ })
  expect(kept).toHaveAttribute('aria-expanded', 'true')
  expect(within(await panel()).getByText('조회 관찰')).toBeVisible()
})

test('올리는 파일 수를 모를 때는 개수를 빼고 결과를 받은 뒤의 문구를 보인다', async () => {
  const state = serve([attempt({ status: 'running', startedAt: '2026-12-24T05:03:00Z' })], {
    pendingEvidence: null,
  })
  show(address)
  await waitFor(async () =>
    expect(within(await panel()).getByText('단계 결과와 증거는 실행이 끝나면 확인할 수 있습니다.')).toBeVisible(),
  )

  state.details = {
    ...state.details,
    steps: [step(1, '주문 조회', { outcome: 'passed', observation: '조회했다' })],
  }
  changed()
  await waitFor(async () =>
    expect(within(await panel()).getByText('실행이 끝나 증거 파일을 올리고 있습니다.')).toBeVisible(),
  )
  expect(within(await panel()).queryByText(/증거 파일 \d+개/)).not.toBeInTheDocument()
})

const evidence = (id: string, mediaType: 'image/png' | 'text/plain' = 'text/plain'): Step['evidence'][number] => ({
  evidenceId: id,
  name: mediaType === 'image/png' ? 's1-1.png' : 's1-t.txt',
  mediaType,
  registeredAt: item.updatedAt,
  bytes: 4,
  sha256: '0'.repeat(64),
})
const recorded = () => attempt({ status: 'recorded', verdict: 'FAIL', startedAt: '2026-12-24T05:03:00Z' })
const withFiles = (...files: Step['evidence']): Partial<RunDetail> => ({
  steps: [step(1, '주문 조회', { outcome: 'failed', observation: '다르다', evidence: files })],
})
const originals = '*/api/v1/console/runs/:runId/evidence/:evidenceId'
const text = (body: string) => new HttpResponse(body, { headers: { 'Content-Type': 'text/plain; charset=utf-8' } })
const viewer = () => screen.findByRole('dialog')

const cancelUrl = endpoint('/runs/' + attempt().runId + '/cancel')
const stopUrl = endpoint('/runs/' + attempt().runId + '/stop')
const cleanupUrl = '*/api/v1/console/runs/:runId/cleanup'
const startedAt = '2026-12-24T05:03:00Z'
const endedAt = '2026-12-24T05:32:00Z'
const startedRun = (over: Partial<Attempt> = {}) => attempt({ status: 'running', startedAt, ...over })
const stopView = (phase: StopView['phase'], pendingEvidence: number | null = null): StopView => ({
  runId: attempt().runId,
  phase,
  exitUnconfirmed: false,
  pendingEvidence,
})
const waitingCancelled: WaitingCancelled = {
  runId: attempt().runId,
  status: 'aborted',
  abortCause: 'waiting_cancelled',
  endedAt,
}
const cleaned: Cleanup = {
  runId: attempt().runId,
  status: 'aborted',
  recordedBy: user.id,
  recordedAt: '2026-12-24T05:20:00Z',
  reason: null,
  preservedCount: 0,
  exitConfirmedAt: null,
}
const alertOf = (inside: HTMLElement) => inside.closest<HTMLElement>('[data-slot="alert"]')!
const dialogClosed = () => waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument())

/** 상세의 버튼으로 확인 창을 연다. */
async function openHalt(page: ReturnType<typeof show>, label: string) {
  await page.input.click(await screen.findByRole('button', { name: label }))
  return screen.findByRole('alertdialog')
}

/** 확인 창을 열고 같은 이름의 확인 버튼을 누른다. */
async function requestHalt(page: ReturnType<typeof show>, label: string) {
  await page.input.click(within(await openHalt(page, label)).getByRole('button', { name: label }))
}

test('대기 실행을 취소하면 확인 창을 거쳐 취소 배지와 시작하지 않은 안내를 남긴다', async () => {
  const state = serve([attempt(other)], { deviceName: 'QA-Desktop' })
  const sent: { key: string | null; body: CancelWaiting }[] = []
  server.use(
    http.post(cancelUrl, async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      sent.push({
        key: request.headers.get('Idempotency-Key'),
        body: (await request.json()) as CancelWaiting,
      })
      state.attempts = [aborted('waiting_cancelled')]
      state.details = { ...state.details, abortActor: user.email, endedAt }
      return HttpResponse.json(waitingCancelled)
    }),
  )
  const page = show(address)
  await page.input.click(await screen.findByRole('button', { name: '실행 취소' }))
  const dialog = await screen.findByRole('alertdialog', { name: '대기 중인 실행을 취소할까요?' })
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '닫기' })).toHaveFocus())
  expect(dialog).toHaveTextContent('QA-001 로그인 검사 · 시도 #1 · QA-Desktop')
  const otherLine = within(dialog).getByText('other@example.org 님이 실행한 TC입니다.')
  expect(otherLine).toHaveClass('font-semibold')
  expect(
    within(dialog).getByText('아직 시작하지 않아 단계 기록과 증거가 남지 않습니다. 이 시도는 「취소」로 남습니다.'),
  ).toBeVisible()

  await page.input.click(within(dialog).getByRole('button', { name: '실행 취소' }))
  await dialogClosed()
  await waitFor(() => expect(title()).toHaveFocus())
  expect(sent).toHaveLength(1)
  expect(sent[0]!.key).toBeTruthy()
  expect(sent[0]!.body).toEqual({ expectedAttemptNo: 1 })

  await waitFor(async () => expect(within(await panel()).getByText(/에 취소했습니다\.$/)).toBeVisible())
  const region = await panel()
  const noticeBox = alertOf(within(region).getByText(/에 취소했습니다\.$/))
  expect(noticeBox).toHaveTextContent('writer@example.org ·')
  expect(noticeBox.querySelector('time')).toHaveAttribute('dateTime', endedAt)
  const badge = within(region).getByText('취소')
  expect(badge).toHaveAttribute('data-slot', 'badge')
  expect(badge).toHaveClass('bg-neutral')
  expect(within(region).getByText('TC를 시작하지 않아 단계 기록이 없습니다.')).toBeVisible()
  await page.input.click(tab('증거'))
  expect(within(region).getByText('TC를 시작하지 않아 증거가 없습니다.')).toBeVisible()
})

test('취소하는 사이 시작되면 창을 닫고 경고 상자에 안내하며 초점을 옮긴다', async () => {
  const state = serve([attempt(other)])
  server.use(
    http.post(cancelUrl, () => {
      state.attempts = [startedRun()]
      return refusal('USE_STOP', 409)
    }),
  )
  const page = show(address)
  await requestHalt(page, '실행 취소')
  await dialogClosed()

  const region = await panel()
  const notice = await within(region).findByText(
    '이미 시작되어 취소하지 않았습니다. 멈추려면 「실행 중단」을 누르세요.',
  )
  const box = alertOf(notice)
  expect(box).toHaveFocus()
  expect(within(region).getByRole('button', { name: '실행 중단' })).toBeVisible()
})

test('확인 창을 닫으면 연 버튼으로 초점이 돌아간다', async () => {
  serve([attempt()])
  const page = show(address)
  const trigger = await screen.findByRole('button', { name: '실행 취소' })
  await page.input.click(trigger)
  const dialog = await screen.findByRole('alertdialog', { name: '대기 중인 실행을 취소할까요?' })
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '닫기' })).toHaveFocus())
  await page.input.click(within(dialog).getByRole('button', { name: '닫기' }))
  await dialogClosed()
  await waitFor(() => expect(trigger).toHaveFocus())
})

test('실행 중단은 사유를 선택으로 받고, 실패를 다시 보내면 같은 키로 이어지며 단계별 안내를 보인다', async () => {
  const state = serve([startedRun()])
  const sent: { key: string | null; body: Reason }[] = []
  let tries = 0
  server.use(
    http.post(stopUrl, async ({ request }) => {
      sent.push({
        key: request.headers.get('Idempotency-Key'),
        body: (await request.json()) as Reason,
      })
      tries += 1
      if (tries === 1) return HttpResponse.error()
      state.attempts = [startedRun({ stop: stopView('requested') })]
      return HttpResponse.json<StopView>(stopView('requested'), { status: 202 })
    }),
  )
  const page = show(address)
  await page.input.click(await screen.findByRole('button', { name: '실행 중단' }))
  const dialog = await screen.findByRole('alertdialog', { name: '실행을 중단할까요?' })
  await waitFor(() => expect(within(dialog).getByRole('button', { name: '닫기' })).toHaveFocus())
  expect(dialog).toHaveTextContent('QA-001 로그인 검사 · 시도 #1')
  expect(
    within(dialog).getByText(
      'PC에 중단을 요청합니다. 이미 실행한 내용은 되돌리지 않습니다. 저장한 증거는 남고, 판정 없이 「중단」이 됩니다.',
    ),
  ).toBeVisible()
  const reason = within(dialog).getByLabelText('사유(선택)')
  expect(within(dialog).getByRole('button', { name: '실행 중단' })).toHaveAttribute('aria-disabled', 'false')

  await page.input.type(reason, '점검')
  await page.input.click(within(dialog).getByRole('button', { name: '실행 중단' }))
  expect(await within(dialog).findByText('요청하지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(reason).toHaveValue('점검')
  await page.input.click(within(dialog).getByRole('button', { name: '실행 중단' }))
  await dialogClosed()
  await waitFor(() => expect(title()).toHaveFocus())
  expect(sent).toHaveLength(2)
  expect(sent[0]!.body).toEqual({ expectedAttemptNo: 1, reason: '점검' })
  expect(sent[1]).toEqual(sent[0])

  await waitFor(async () => expect(within(await panel()).getByText('중단 요청됨')).toBeVisible())
  expect(within(await panel()).getByText('PC에 중단을 요청했습니다. PC가 받으면 실행을 멈춥니다.')).toBeVisible()

  state.attempts = [startedRun({ stop: stopView('terminating') })]
  changed()
  await waitFor(async () => expect(within(await panel()).getByText('중단하는 중')).toBeVisible())
  expect(
    within(await panel()).getByText('PC가 중단 요청을 받았습니다. 실행 프로그램이 끝났는지 확인하고 있습니다.'),
  ).toBeVisible()

  state.attempts = [startedRun({ stop: stopView('evidence_pending', 3) })]
  changed()
  await waitFor(async () => expect(within(await panel()).getByText('증거 올리는 중')).toBeVisible())
  expect(
    within(await panel()).getByText(
      'PC에서 실행이 끝났습니다. 증거 파일 3개를 올리고 있습니다. 모두 올리면 실행 상태가 「중단」으로 바뀝니다.',
    ),
  ).toBeVisible()

  state.attempts = [aborted('human_stop', { startedAt })]
  state.details = { ...state.details, abortActor: user.email, abortReason: '점검', endedAt }
  changed()
  await waitFor(async () => expect(within(await panel()).getByText(/에 중단했습니다\.$/)).toBeVisible())
  const region = await panel()
  const noticeBox = alertOf(within(region).getByText(/에 중단했습니다\.$/))
  expect(noticeBox).toHaveTextContent('writer@example.org ·')
  expect(noticeBox).toHaveTextContent('사유: 점검')
  expect(noticeBox).toHaveTextContent(
    'TC의 일부가 실행됐을 수 있습니다. 이번 실행으로 바뀐 내용이 테스트 대상에 남아 있는지 확인한 뒤 다시 실행하세요.',
  )
  expect(within(region).getByText('중단', { exact: true })).toHaveAttribute('data-slot', 'badge')
})

test('보내는 중에는 확인 버튼을 두 번 눌러도 요청을 한 번만 보낸다', async () => {
  serve([attempt()])
  const hold = holdRequest()
  let sends = 0
  server.use(
    http.post(cancelUrl, async () => {
      sends += 1
      await hold.waitForRelease()
      return HttpResponse.json(waitingCancelled)
    }),
  )
  const page = show(address)
  const dialog = await openHalt(page, '실행 취소')
  clickTwiceBeforeRender(within(dialog).getByRole('button', { name: '실행 취소' }))
  await hold.started
  await waitFor(() =>
    expect(within(dialog).getByRole('button', { name: '요청 중' })).toHaveAttribute('aria-disabled', 'true'),
  )
  expect(within(dialog).getByRole('button', { name: '닫기' })).toHaveAttribute('aria-disabled', 'true')
  expect(sends).toBe(1)
  act(() => hold.release())
  await dialogClosed()
  expect(sends).toBe(1)
})

test.each([
  ['대기 실행', attempt(), '실행 취소', '실행 대기'],
  ['실행 중', startedRun(), '실행 중단', '실행 중'],
])('쓰기 권한이 없으면 %s의 버튼을 두지 않는다', async (_, current, label, status) => {
  serve([current], {}, { canWrite: false })
  show(address)
  const region = await panel()
  await waitFor(() => expect(within(region).getByText(status, { exact: true })).toBeVisible())
  expect(within(region).queryByRole('button', { name: label })).not.toBeInTheDocument()
})

test('다른 시도를 열면 거절 상자가 사라진다', async () => {
  const state = serve([startedRun(), second()])
  server.use(
    http.post(stopUrl, () => {
      state.attempts = [startedRun({ stop: stopView('requested') }), second()]
      return refusal('STOP_REQUESTED', 409)
    }),
  )
  const page = show(address)
  await requestHalt(page, '실행 중단')
  await dialogClosed()
  const notice = await within(await panel()).findByText('이미 중단을 요청한 실행입니다.')
  expect(alertOf(notice)).toHaveFocus()

  await page.input.click(attemptTrigger(1))
  await page.input.click(attemptRow(2))
  await waitFor(() => expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/2'))
  await waitFor(() => expect(screen.queryByText('이미 중단을 요청한 실행입니다.')).not.toBeInTheDocument())
  await page.input.click(attemptTrigger(2))
  await page.input.click(attemptRow(1))
  await waitFor(() => expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/1'))
  await screen.findByRole('button', { name: /^시도 #1 중단 요청됨/ })
  expect(screen.queryByText('이미 중단을 요청한 실행입니다.')).not.toBeInTheDocument()
})

test('S6 실행 상태는 중단 단계 이름과 취소를 쓴다', async () => {
  const state = serve([startedRun({ stop: stopView('terminating') })])
  show('/rounds/12?project=QA')
  expect(await screen.findByText('중단하는 중')).toBeVisible()
  state.attempts = [startedRun({ stop: stopView('evidence_pending', 2) })]
  changed()
  expect(await screen.findByText('증거 올리는 중')).toBeVisible()
  state.attempts = [aborted('waiting_cancelled')]
  changed()
  const badge = await screen.findByText('취소')
  expect(badge).toHaveAttribute('data-slot', 'badge')
  expect(badge).toHaveClass('bg-neutral')
})

test('끝난 뒤 중단 안내와 저장한 단계 결과·증거를 함께 보인다', async () => {
  const saved = evidence('saved')
  serve([aborted('human_stop', { startedAt })], {
    abortActor: 'other@example.org',
    abortReason: '점검',
    endedAt,
    steps: [step(1, '주문 조회', { outcome: 'passed', observation: '조회했다', evidence: [saved] })],
  })
  const page = show(address)
  const region = await panel()
  await waitFor(() => expect(within(region).getByText(/에 중단했습니다\.$/)).toBeVisible())
  const noticeBox = alertOf(within(region).getByText(/에 중단했습니다\.$/))
  expect(noticeBox).toHaveTextContent('other@example.org ·')
  expect(noticeBox).toHaveTextContent('사유: 점검')
  expect(noticeBox).toHaveTextContent(
    'TC의 일부가 실행됐을 수 있습니다. 이번 실행으로 바뀐 내용이 테스트 대상에 남아 있는지 확인한 뒤 다시 실행하세요.',
  )
  expect(within(region).getByText('통과', { exact: true })).toBeVisible()
  await page.input.click(tab('증거'))
  expect(await within(region).findByRole('button', { name: '1단계 텍스트' })).toBeVisible()
})

test('서버 연결이 끊긴 동안 취소·중단 버튼과 확인을 막고 연결이 돌아오면 사유를 그대로 보낸다', async () => {
  const state = serve([startedRun()])
  const sent: Reason[] = []
  server.use(
    http.post(stopUrl, async ({ request }) => {
      sent.push((await request.json()) as Reason)
      state.attempts = [startedRun({ stop: stopView('requested') })]
      return HttpResponse.json<StopView>(stopView('requested'), { status: 202 })
    }),
  )
  const page = show(address)
  const trigger = await screen.findByRole('button', { name: '실행 중단' })
  expect(trigger).toBeEnabled()

  act(() => onlineManager.setOnline(false))
  // 끊긴 것만으로 막힌 버튼은 초점을 받고, 누르면 끊김 띠로 간다.
  await waitFor(() => expect(trigger).toHaveAttribute('aria-disabled', 'true'))
  expect(trigger).toHaveAccessibleDescription(/^서버 연결 끊김/)
  await page.input.click(trigger)
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  expect(screen.getByText(/^서버 연결 끊김/)).toHaveFocus()

  act(() => onlineManager.setOnline(true))
  await waitFor(() => expect(trigger).not.toHaveAttribute('aria-disabled'))
  await page.input.click(trigger)
  const dialog = await screen.findByRole('alertdialog', { name: '실행을 중단할까요?' })
  const reason = within(dialog).getByLabelText('사유(선택)')
  await page.input.type(reason, '점검')

  act(() => onlineManager.setOnline(false))
  expect(await within(dialog).findByText(/^서버 연결 끊김/)).toBeVisible()
  const confirm = within(dialog).getByRole('button', { name: '실행 중단' })
  await waitFor(() => expect(confirm).toHaveAttribute('aria-disabled', 'true'))
  expect(confirm).toHaveAccessibleDescription(/^서버 연결 끊김/)
  confirm.focus()
  await page.input.keyboard('{Enter}')
  expect(sent).toHaveLength(0)
  expect(reason).toHaveValue('점검')
  expect(within(dialog).getByText(/^서버 연결 끊김/)).toHaveFocus()

  const retry = within(dialog).getByRole('button', { name: '다시 시도' })
  retry.focus()
  act(() => onlineManager.setOnline(true))
  await waitFor(() => expect(within(dialog).queryByText(/^서버 연결 끊김/)).not.toBeInTheDocument())
  await waitFor(() => expect(dialog).toContainElement(document.activeElement as HTMLElement))
  await waitFor(() => expect(confirm).toHaveAttribute('aria-disabled', 'false'))
  await page.input.click(confirm)
  await dialogClosed()
  expect(sent).toEqual([{ expectedAttemptNo: 1, reason: '점검' }])
})

test('거절 뒤 다시 읽지 못하면 이전 상태의 문장을 보이지 않고 새로 읽은 판정에 맞춰 안내한다', async () => {
  const state = serve([startedRun()])
  let failRead = false
  let deniedReads = 0
  server.use(
    http.get(path + '/execution-view', ({ request }) => {
      if (failRead && new URL(request.url).searchParams.get('screen') === 'S7') {
        failRead = false
        deniedReads += 1
        return refusal('UNAVAILABLE', 503)
      }
      return undefined
    }),
    http.post(stopUrl, () => {
      state.attempts = [attempt({ status: 'recorded', verdict: 'PASS', startedAt })]
      state.details = { ...state.details, verdictReason: '모두 통과' }
      failRead = true
      return refusal('ALREADY_ENDED', 409)
    }),
  )
  const page = show(address)
  await requestHalt(page, '실행 중단')
  await dialogClosed()
  await waitFor(() => expect(deniedReads).toBe(1))

  const region = await panel()
  expect(within(region).getByText('실행 중')).toBeVisible()
  expect(within(region).queryByText('이미 끝난 실행이라 중단하지 않았습니다.')).not.toBeInTheDocument()
  expect(within(region).queryByText('이미 판정이 기록되어 중단하지 않았습니다.')).not.toBeInTheDocument()
  expect(title()).toHaveFocus()

  changed()
  await waitFor(() => expect(within(title().closest('header')!).getByText('PASS')).toBeVisible())
  const notice = await within(region).findByText('이미 판정이 기록되어 중단하지 않았습니다.')
  const box = alertOf(notice)
  await waitFor(() => expect(box).toHaveFocus())
  expect(box).toHaveClass('bg-muted')
})

test('보내는 사이 다른 읽기가 끼고 거절 뒤 다시 읽지 못하면 옛 화면에 문장을 두지 않는다', async () => {
  const state = serve([startedRun()])
  const held = holdRequest()
  server.use(
    http.post(stopUrl, async () => {
      await held.waitForRelease()
      state.fail = true
      return refusal('ALREADY_ENDED', 409)
    }),
  )
  const page = show(address + '&tab=environment')
  await requestHalt(page, '실행 중단')
  await held.started

  const behind = screen.getByRole('region', { name: '실행 상세', hidden: true })
  state.details = { ...state.details, deviceName: '새로 읽은 PC' }
  changed()
  await waitFor(() => expect(within(behind).getByText('새로 읽은 PC')).toBeInTheDocument())

  act(() => held.release())
  await dialogClosed()
  expect(await within(await panel()).findByText('불러오지 못했습니다.')).toBeVisible()
  expect(screen.queryByText('이미 끝난 실행이라 중단하지 않았습니다.')).not.toBeInTheDocument()
})

test('창을 연 사이 새 값을 읽었고 거절 뒤 다시 읽은 값이 같아도 안내한다', async () => {
  const state = serve([startedRun()])
  const held = holdRequest()
  let holdRead = false
  server.use(
    http.get(path + '/execution-view', async ({ request }) => {
      if (holdRead && new URL(request.url).searchParams.get('screen') === 'S7') {
        holdRead = false
        await held.waitForRelease()
      }
      return undefined
    }),
    http.post(stopUrl, () => {
      holdRead = true
      return refusal('ALREADY_ENDED', 409)
    }),
  )
  const page = show(address)
  const dialog = await openHalt(page, '실행 중단')
  state.attempts = [attempt({ status: 'recorded', verdict: 'PASS', startedAt })]
  state.details = { ...state.details, verdictReason: '모두 통과' }
  changed()
  const behind = await screen.findByRole('region', { name: '실행 상세', hidden: true })
  await waitFor(() => expect(within(behind.querySelector('header')!).getByText('PASS')).toBeInTheDocument())

  await page.input.click(within(dialog).getByRole('button', { name: '실행 중단' }))
  await dialogClosed()
  await held.started
  act(() => held.release())
  expect(await within(behind).findByText('이미 판정이 기록되어 중단하지 않았습니다.')).toBeVisible()
})

test('취소 창을 연 사이 실행 중으로 바뀐 뒤 닫으면 상세 제목에 초점을 둔다', async () => {
  const state = serve([attempt()])
  const page = show(address)
  const dialog = await openHalt(page, '실행 취소')
  state.attempts = [startedRun()]
  changed()
  const behind = await screen.findByRole('region', { name: '실행 상세', hidden: true })
  await waitFor(() => expect(within(behind).getByText('실행 중')).toBeInTheDocument())
  await page.input.click(within(dialog).getByRole('button', { name: '닫기' }))
  await dialogClosed()
  await waitFor(() => expect(title()).toHaveFocus())
})

test('확인 창을 연 채 다른 시도로 돌아가면 창을 닫는다', async () => {
  serve([startedRun(), second({ status: 'running', startedAt })])
  const page = show(address)
  await screen.findByRole('button', { name: '실행 중단' })
  act(() => page.router.history.push('/rounds/12/runs/QA-001/2?project=QA'))
  await waitFor(() => expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/2'))
  await screen.findByRole('button', { name: '실행 중단' })
  await page.input.click(screen.getByRole('button', { name: '실행 중단' }))
  expect(await screen.findByRole('alertdialog', { name: '실행을 중단할까요?' })).toBeVisible()

  act(() => page.router.history.back())
  await waitFor(() => expect(page.router.state.location.pathname).toBe('/rounds/12/runs/QA-001/1'))
  await dialogClosed()
})

test('PC 확인 필요는 표에 보이고, 상세는 끊김을 먼저 알리다가 다시 연결되면 원인을 바꾼다', async () => {
  const state = serve([cutRun], {
    exitUnconfirmed: true,
    daemonConnection: 'offline',
    lastSeenAt: '2026-12-24T05:10:00Z',
    deviceName: '모의 · dev',
  })
  const page = show('/rounds/12?project=QA')
  expect(await screen.findByRole('cell', { name: /실행 중.*조치 필요.*PC 확인 필요/ })).toBeVisible()

  await page.input.click(name())
  const region = await panel()
  expect(await within(region).findByText('PC와 연결이 끊겼습니다')).toBeVisible()
  expect(within(region).getByText(/모의 · dev의 상태를 확인하지 못했습니다/)).toBeVisible()
  expect(within(region).queryByText('실행이 끝났는지 확인하지 못했습니다')).not.toBeInTheDocument()
  expect(within(region).getByRole('link', { name: '도움말 보기' })).toHaveAttribute(
    'href',
    '/settings/help#exit-unconfirmed',
  )

  state.details = { ...state.details, daemonConnection: 'connected' }
  changed()
  expect(await within(region).findByText('실행이 끝났는지 확인하지 못했습니다')).toBeVisible()
  expect(within(region).queryByText('PC와 연결이 끊겼습니다')).not.toBeInTheDocument()
})

test('같은 TC의 새 시도는 이전 PC를 알리며 기다리고, 남이 봐도 도움말을 두며 취소할 수 있다', async () => {
  serve([attempt({ waitReason: 'cleanup', waitDeviceName: 'QA-Laptop', ...other })])
  const page = show('/rounds/12?project=QA')
  expect(await screen.findByRole('cell', { name: /^실행 대기\s*이전 실행 종료 대기$/ })).toBeVisible()

  await page.input.click(name())
  const region = await panel()
  expect(await within(region).findByText(/QA-Laptop을 켜고 연결해야 합니다/)).toBeVisible()
  expect(within(region).getByRole('link', { name: '도움말 보기' })).toHaveAttribute(
    'href',
    '/settings/help#exit-unconfirmed',
  )
  expect(within(region).getByRole('button', { name: '실행 취소' })).toBeEnabled()
})

test.each(['unconfirmed', 'update_required'] as const)(
  '끊김으로 보지 않는 %s에서는 앞 안내를 두고, 중단을 요청했으면 전달을 알린다',
  async (daemonConnection) => {
    serve([startedRun({ stop: stopView('delivery_pending') })], { daemonConnection })
    show(address)
    const region = await panel()
    expect(await within(region).findByText(/PC의 상태를 확인하지 못했습니다/)).toBeVisible()
    expect(within(region).getByText(/연결되면 중단 요청을 전달합니다/)).toBeVisible()
    expect(within(region).queryByRole('button', { name: '기록만 중단으로 바꾸기' })).not.toBeInTheDocument()
  },
)

const cutRun = startedRun({ exitUnconfirmed: true })
const cutDetail: Partial<RunDetail> = {
  exitUnconfirmed: true,
  daemonConnection: 'offline',
  deviceName: '모의 · dev',
  cleanupAllowed: true,
}
const cleanupButton = () => screen.findByRole('button', { name: '기록만 중단으로 바꾸기' })

test('기록만 중단으로 바꾸면 확인 창을 거쳐 남긴 증거를 알리고, 종료가 확인되면 경고를 거둔다', async () => {
  const state = serve([cutRun], cutDetail)
  const sent: Reason[] = []
  server.use(
    http.post(cleanupUrl, async ({ request }) => {
      sent.push((await request.json()) as Reason)
      state.attempts = [aborted('cleanup', { startedAt })]
      state.details = {
        deviceName: '모의 · dev',
        abortActor: user.email,
        abortReason: null,
        endedAt: '2026-12-24T05:20:00Z',
        cleanup: cleaned,
      }
      return HttpResponse.json<Cleanup>(cleaned)
    }),
  )
  const page = show(address)
  await page.input.click(await cleanupButton())
  const dialog = await screen.findByRole('alertdialog', { name: '기록만 중단으로 바꿀까요?' })
  expect(within(dialog).getByRole('button', { name: '닫기' })).toHaveFocus()
  await page.input.click(within(dialog).getByRole('button', { name: '기록만 중단으로 바꾸기' }))
  await dialogClosed()
  expect(sent).toEqual([{ expectedAttemptNo: 1 }])
  await waitFor(() => expect(title()).toHaveFocus())

  const region = await panel()
  const box = alertOf(await within(region).findByText('기록만 중단으로 바꿨습니다'))
  expect(box).toHaveClass('bg-warning')
  expect(box).toHaveTextContent('저장된 증거가 없습니다.')
  expect(box).not.toHaveTextContent('사유')
  expect(within(region).getByText('기록 없음')).toBeVisible()

  state.details = { ...state.details, cleanup: { ...cleaned, exitConfirmedAt: '2026-12-24T05:30:00Z' } }
  changed()
  await waitFor(() => expect(box).toHaveClass('bg-muted'))
  expect(box).toHaveTextContent('종료를 확인했습니다.')
  expect(box).not.toHaveTextContent('아직 돌고 있을 수 있습니다')
})

test('회차의 중단 단계가 먼저 바뀌어도 정리를 할 수 있고, 접수 뒤 회차가 끝나면 잠긴다', async () => {
  const requested = { ...cutRun, stop: stopView('requested') }
  const terminating = { ...cutRun, stop: stopView('terminating') }
  const ended = aborted('cleanup', { startedAt })
  const details = { ...cutDetail, daemonConnection: 'connected' } satisfies Partial<RunDetail>
  serve([requested], details)
  const read = holdRequest()
  onTestFinished(read.release)
  let accepted = false
  let roundAttempt: Attempt | undefined
  server.use(
    http.post(cleanupUrl, () => {
      accepted = true
      return HttpResponse.json<Cleanup>(cleaned)
    }),
    http.get(path + '/execution-view', async ({ request }) => {
      const screen = new URL(request.url).searchParams.get('screen')
      if (accepted && screen === 'S7') {
        await read.waitForRelease()
        return HttpResponse.json<ExecutionView>({
          ...streamPosition,
          projectSeq: streamPosition.projectSeq + 2,
          canWriteRounds: true,
          screen,
          rounds: [round([ended])],
          detail: detailOf(ended, { cleanup: cleaned }),
        })
      }
      if (roundAttempt && screen === 'S6') {
        return HttpResponse.json<ExecutionView>({
          ...streamPosition,
          projectSeq: streamPosition.projectSeq + (roundAttempt === ended ? 2 : 1),
          canWriteRounds: true,
          screen,
          rounds: [round([roundAttempt])],
        })
      }
      return undefined
    }),
  )

  const page = show(address)
  const button = await cleanupButton()
  const region = await panel()
  const warning = within(region).getByText('실행이 끝났는지 확인하지 못했습니다')
  const stepTitle = within(region).getByText('첫 단계')
  expect(button).toBeEnabled()
  expect(within(region).getByText('중단 요청됨', { exact: true })).toBeVisible()
  button.focus()

  roundAttempt = terminating
  changed()
  expect(await within(region).findByText('중단하는 중', { exact: true })).toBeVisible()
  expect(warning).toBeVisible()
  expect(button).toBeEnabled()
  expect(button).toHaveFocus()

  await requestHalt(page, '기록만 중단으로 바꾸기')
  await read.started
  await dialogClosed()
  expect(button).toBeDisabled()

  roundAttempt = ended
  changed()
  expect(await within(region).findByText('중단', { exact: true })).toBeVisible()
  expect(button).toBeDisabled()
  expect(warning).not.toBeVisible()
  expect(stepTitle).toBeVisible()

  read.release()
  expect(await within(region).findByText('기록만 중단으로 바꿨습니다')).toBeVisible()
  expect(within(region).queryByRole('button', { name: '기록만 중단으로 바꾸기' })).not.toBeInTheDocument()
})

test('쓰기 권한이 없으면 누르라는 문장 없이 버튼을 끄고 사유를 둔다', async () => {
  serve(
    [cutRun],
    { ...cutDetail, cleanupAllowed: false, cleanupDeniedReason: '회차를 변경할 권한이 없습니다.' },
    { canWrite: false },
  )
  show(address)
  const button = await cleanupButton()
  expect(button).toBeDisabled()
  expect(button).toHaveAccessibleDescription('회차를 변경할 권한이 없습니다.')
  expect(screen.queryByText(/아래 버튼을 누르세요/)).not.toBeInTheDocument()
})

test.each([
  ['중단 요청 전', undefined, /멈추려면 「실행 중단」을 누르세요/],
  ['중단 요청 뒤', stopView('terminating'), /이미 요청한 중단을 PC에서 진행합니다/],
])('창을 연 사이 PC가 다시 연결되면 거절을 안내한다: %s', async (_, stop, expected) => {
  const state = serve([cutRun], cutDetail)
  server.use(
    http.post(cleanupUrl, () => {
      state.attempts = [startedRun({ stop })]
      state.details = { daemonConnection: 'connected' }
      return refusal('USE_STOP', 409)
    }),
  )
  const page = show(address)
  await requestHalt(page, '기록만 중단으로 바꾸기')
  const notice = await screen.findByText(expected)
  await waitFor(() => expect(alertOf(notice)).toHaveFocus())
  expect(screen.queryByRole('button', { name: '기록만 중단으로 바꾸기' })).not.toBeInTheDocument()
})

test.each([
  ['실행 취소', 'cancel', attempt()],
  ['실행 중단', 'stop', startedRun()],
  ['기록만 중단으로 바꾸기', 'cleanup', cutRun],
])('%s: 접수가 상세에 드러나기 전에는 그 시도에서 다시 요청할 수 없다', async (label, action, open) => {
  const state = serve([open], cutDetail)
  let failing = false
  let sent = 0
  server.use(
    http.get(path + '/execution-view', ({ request }) => {
      const failed = failing && new URL(request.url).searchParams.get('runId') === open.runId
      return failed ? refusal('UNAVAILABLE', 503) : undefined
    }),
    http.post(`*/api/v1/console/runs/:runId/${action}`, () => {
      sent += 1
      failing = true
      // 그사이 다른 시도가 생겼다.
      state.attempts = [open, second({ status: 'running', startedAt })]
      return HttpResponse.json({ runId: open.runId })
    }),
  )
  const page = show(address)
  const button = () => within(screen.getByRole('region', { name: '실행 상세' })).getByRole('button', { name: label })
  await requestHalt(page, label)
  expect(await within(await panel()).findByText('불러오지 못했습니다.')).toBeVisible()
  expect(button()).toBeDisabled()

  // 다른 시도의 버튼은 막지 않고, 닫았다가 돌아와도 접수한 시도는 막혀 있다.
  await page.input.click(screen.getByRole('button', { name: '닫기 · 회차 표로 돌아가기' }))
  await page.input.click(await screen.findByRole('link', { name: 'QA-001 로그인 검사' }))
  await waitFor(() => expect(screen.getByRole('button', { name: '실행 중단' })).toBeEnabled())
  await page.input.click(attemptTrigger(2))
  await page.input.click(attemptRow(1))
  await waitFor(() => expect(button()).toBeDisabled())
  expect(sent).toBe(1)

  failing = false
  state.attempts = [aborted('timeout', { startedAt }), second({ status: 'running', startedAt })]
  changed()
  await waitFor(() => expect(screen.queryByRole('button', { name: label })).not.toBeInTheDocument())
})

describe.each([
  ['실행 취소', 'cancel', attempt()],
  ['실행 중단', 'stop', startedRun()],
  ['기록만 중단으로 바꾸기', 'cleanup', cutRun],
])('%s 요청이 FORBIDDEN일 때', (label, action, open) => {
  async function refuseHalt(me: () => Response | Promise<Response>) {
    serve([open], cutDetail)
    const sent = { count: 0 }
    server.use(
      http.post(`*/api/v1/console/runs/:runId/${action}`, () => {
        sent.count += 1
        server.use(http.get(endpoint('/me'), me))
        return refusal('FORBIDDEN', 403)
      }),
    )
    const page = show(address)
    const dialog = await openHalt(page, label)
    const confirm = within(dialog).getByRole('button', { name: label })
    await page.input.click(confirm)
    return { page, dialog, confirm, sent }
  }

  test('계정이 그대로면 로그인 안내 없이 실패를 알리고, 세션을 읽는 동안 다시 보내지 않는다', async () => {
    const held = holdRequest()
    const { page, dialog, confirm, sent } = await refuseHalt(async () => {
      await held.waitForRelease()
      return HttpResponse.json(user)
    })
    await held.started
    await page.input.click(confirm)
    held.release()
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(failed)
    expect(sent.count).toBe(1)
  })

  test.each([
    ['다른 탭에서 계정이 바뀌었으면', () => HttpResponse.json({ ...user, id: other.requesterId })],
    ['로그인이 끝났으면', () => refusal('SESSION_EXPIRED', 401)],
  ])('%s 로그인 화면을 보인다', async (_, me) => {
    await refuseHalt(me)
    expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  })

  test('세션을 다시 읽지 못하면 일반 실패를 알린다', async () => {
    const { dialog } = await refuseHalt(() => HttpResponse.error())
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(failed)
  })
})

test('거절된 뒤 같은 시도에서 접수되면 이전 거절 안내를 지운다', async () => {
  const state = serve([cutRun], cutDetail)
  let sent = 0
  server.use(
    http.post(cleanupUrl, () => {
      sent += 1
      if (sent === 1) return refusal('USE_STOP', 409)
      state.attempts = [aborted('cleanup', { startedAt })]
      state.details = { cleanup: cleaned }
      return HttpResponse.json(cleaned)
    }),
  )
  const page = show(address)
  await requestHalt(page, '기록만 중단으로 바꾸기')
  expect(await screen.findByText(/기록을 바꾸지 않았습니다/)).toBeVisible()

  await requestHalt(page, '기록만 중단으로 바꾸기')
  expect(await screen.findByText('기록만 중단으로 바꿨습니다')).toBeVisible()
  expect(screen.queryByText(/기록을 바꾸지 않았습니다/)).not.toBeInTheDocument()
})

/** 접수하기 전의 시도를 담은 상세 응답이다. 접수 전에 보낸 조회가 늦게 받는다. */
const before = (shown: Attempt, details: Partial<RunDetail> = {}) =>
  HttpResponse.json<ExecutionView>({
    ...streamPosition,
    canWriteRounds: true,
    screen: 'S7',
    rounds: [round([shown])],
    detail: detailOf(shown, details),
  })
const isDetail = (request: Request) => new URL(request.url).searchParams.get('screen') === 'S7'

test('실행 중단: 접수 전에 보낸 첫 상세가 늦게 와도 잠그고, 요청이 드러나면 끊긴 실행의 기록을 바꿀 수 있다', async () => {
  const running = startedRun()
  const state = serve([running])
  const held = holdRequest()
  let sent = 0
  server.use(
    http.get(path + '/execution-view', async ({ request }) => {
      if (!isDetail(request) || sent > 0) return undefined
      await held.waitForRelease()
      return before(running)
    }),
    http.post(stopUrl, () => {
      sent += 1
      return HttpResponse.json({ runId: running.runId }, { status: 202 })
    }),
  )
  const page = show(address)
  await held.started
  await requestHalt(page, '실행 중단')
  await dialogClosed()
  act(() => held.release())
  const region = await panel()
  expect(await within(region).findByText('첫 단계')).toBeVisible()
  expect(within(region).getByRole('button', { name: '실행 중단' })).toBeDisabled()

  // 중단을 요청한 뒤 PC가 끊겼다.
  state.attempts = [{ ...cutRun, stop: { ...stopView('delivery_pending'), exitUnconfirmed: true } }]
  state.details = cutDetail
  changed()
  await waitFor(async () => expect(await cleanupButton()).toBeEnabled())
  expect(sent).toBe(1)
})

test('기록만 중단으로 바꾸기: 창을 다시 연 사이 보낸 조회가 늦게 와도 잠근다', async () => {
  serve([cutRun], cutDetail)
  const post = holdRequest()
  const read = holdRequest()
  let answered = false
  let sent = 0
  server.use(
    http.post(cleanupUrl, async () => {
      sent += 1
      await post.waitForRelease()
      answered = true
      return HttpResponse.json({ runId: cutRun.runId })
    }),
  )
  const page = show(address)
  await requestHalt(page, '기록만 중단으로 바꾸기')
  await post.started

  // 응답을 기다리는 사이 화면을 벗어났다가 돌아온다. 접수 전에 보낸 조회는 접수 뒤에 옛 내용으로 온다.
  act(() => page.router.history.push('/rounds/12?project=QA'))
  await dialogClosed()
  server.use(
    http.get(path + '/execution-view', async ({ request }): Promise<Response | undefined> => {
      if (!isDetail(request)) return undefined
      if (answered) return refusal('UNAVAILABLE', 503)
      await read.waitForRelease()
      return before(cutRun, cutDetail)
    }),
  )
  await page.input.click(await screen.findByRole('link', { name: 'QA-001 로그인 검사' }))
  await read.started
  act(() => post.release())
  const button = await cleanupButton()
  await waitFor(() => expect(button).toBeDisabled())
  const stored = () => page.queryClient.getQueryCache().findAll({ queryKey: ['rounds'], fetchStatus: 'fetching' })
  act(() => read.release())
  await waitFor(() => expect(stored()).toHaveLength(0))
  expect(await cleanupButton()).toBeDisabled()
  expect(sent).toBe(1)
})

describe('증거 창', () => {
  let made: string[]
  let revoked: string[]
  beforeEach(() => {
    made = []
    revoked = []
    // jsdom에는 객체 주소가 없다.
    Object.assign(URL, {
      createObjectURL: () => {
        made.push(`blob:${made.length + 1}`)
        return made.at(-1)!
      },
      revokeObjectURL: (url: string) => revoked.push(url),
    })
  })
  afterEach(() => {
    Reflect.deleteProperty(URL, 'createObjectURL')
    Reflect.deleteProperty(URL, 'revokeObjectURL')
  })

  test('닫은 창의 늦은 응답은 다른 파일의 창에 보이지 않고 객체 주소를 만들지 않는다', async () => {
    serve([recorded()], withFiles(evidence('slow'), evidence('fast', 'image/png')))
    const held = holdRequest()
    let aborted = false
    server.use(
      http.get(originals, async ({ params, request }) => {
        if (params.evidenceId === 'fast') return text('두 번째')
        request.signal.addEventListener('abort', () => (aborted = true))
        await held.waitForRelease()
        return text('첫 번째')
      }),
    )
    const page = show(address + '&tab=evidence')
    await page.input.click(await screen.findByRole('button', { name: '1단계 텍스트' }))
    await held.started
    await page.input.click(within(await viewer()).getByRole('button', { name: '닫기' }))
    await waitFor(() => expect(aborted).toBe(true))

    await page.input.click(screen.getByRole('button', { name: '1단계 이미지' }))
    const shown = await viewer()
    await waitFor(() => expect(within(shown).getByRole('img')).toHaveAttribute('src', 'blob:1'))
    await act(async () => {
      held.release()
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(within(shown).queryByText('첫 번째')).not.toBeInTheDocument()
    expect(made).toEqual(['blob:1'])
  })

  test('받은 파일을 내려받기에도 쓰고, 창을 닫으면 객체 주소를 해제하고 연 버튼으로 돌아간다', async () => {
    serve([recorded()], withFiles(evidence('log')))
    let reads = 0
    server.use(
      http.get(originals, () => {
        reads += 1
        return text('<b>원문</b>')
      }),
    )
    const page = show(address + '&tab=evidence')
    const opener = await screen.findByRole('button', { name: '1단계 텍스트' })
    await page.input.click(opener)
    const shown = await viewer()
    expect(await within(shown).findByText('<b>원문</b>')).toBeVisible()
    const download = within(shown).getByRole('link', { name: '내려받기' })
    expect(download).toHaveAttribute('href', 'blob:1')
    expect(download).toHaveAttribute('download', 's1-t.txt')
    // StrictMode는 처음 요청을 한 번 취소하고 다시 보낸다.
    const first = reads
    expect(revoked).toEqual([])
    await page.input.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(revoked).toEqual(['blob:1'])
    expect(reads).toBe(first)
    await waitFor(() => expect(opener).toHaveFocus())
    expect(screen.getByRole('region', { name: '실행 상세' })).toBeVisible()
  })

  test('다시 읽어 값이 바뀌어도 연 창을 두고 파일을 다시 받지 않는다', async () => {
    const state = serve([recorded()], { ...withFiles(evidence('log')), verdictReason: '처음 이유' })
    let reads = 0
    server.use(
      http.get(originals, () => {
        reads += 1
        return text('원문')
      }),
    )
    const page = show(address + '&tab=evidence')
    await page.input.click(await screen.findByRole('button', { name: '1단계 텍스트' }))
    const shown = await viewer()
    const content = await within(shown).findByText('원문')
    const first = reads

    state.details = { ...state.details, verdictReason: '바뀐 이유' }
    changed()
    await waitFor(() => expect(screen.getByText('바뀐 이유')).toBeInTheDocument())
    expect(content).toBeInTheDocument()
    expect(reads).toBe(first)
    expect(revoked).toEqual([])
  })

  test('다시 시도하면 본문에 초점을 두고, 다시 실패하면 「다시 시도」로 옮긴다', async () => {
    serve([recorded()], withFiles(evidence('log')))
    const held = holdRequest()
    let retried = false
    server.use(
      http.get(originals, async () => {
        if (retried) await held.waitForRelease()
        return refusal('STORAGE_UNAVAILABLE', 503)
      }),
    )
    const page = show(address + '&tab=evidence')
    await page.input.click(await screen.findByRole('button', { name: '1단계 텍스트' }))
    const shown = await viewer()
    const retry = await within(shown).findByRole('button', { name: '다시 시도' })
    expect(within(shown).getByRole('button', { name: '내려받기' })).toHaveAttribute('aria-disabled', 'true')

    retried = true
    await page.input.click(retry)
    await held.started
    expect(within(shown).getByRole('region', { name: '1단계 텍스트 내용' })).toHaveFocus()
    held.release()
    await waitFor(() => expect(within(shown).getByRole('button', { name: '다시 시도' })).toHaveFocus())
  })

  test.each([
    [403, 'FORBIDDEN'],
    [404, 'NOT_FOUND'],
  ] as const)('원본 조회가 %i이면 창을 닫고 실행 상세를 다시 읽어, 거절되면 값을 지운다', async (status, code) => {
    serve([recorded()], { ...withFiles(evidence('log')), verdictReason: '지워질 이유' })
    server.use(
      http.get(originals, () => {
        server.use(http.get(path + '/execution-view', () => refusal(code, status)))
        return refusal(code, status)
      }),
    )
    const page = show(address + '&tab=evidence')
    await page.input.click(await screen.findByRole('button', { name: '1단계 텍스트' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(screen.queryByText('지워질 이유')).not.toBeInTheDocument())
    await waitFor(() => expect(screen.queryByRole('link', { name: 'QA-001 로그인 검사' })).not.toBeInTheDocument())
    expect(made).toEqual([])
  })
})

test('판정 아래 건수는 모든 단계의 격리와 누락을 합치고, 받은 파일이 없어도 저장된 증거가 없다고 하지 않는다', async () => {
  serve([recorded()], {
    steps: [
      step(1, '주문 조회', { outcome: 'failed', observation: '', quarantinedCount: 2, missingCount: 0 }),
      step(2, '응답 확인', { outcome: 'failed', observation: '', quarantinedCount: 0, missingCount: 3 }),
    ],
  })
  show(address + '&tab=evidence')
  const region = await panel()
  expect(await within(region).findByText(/^증거 파일 5개를 볼 수 없습니다/)).toBeVisible()
  expect(within(region).getAllByText(/비밀값이 들어 있을 수 있어/)).toHaveLength(2)
  expect(within(region).getByText('서버가 PC에서 파일 3개를 받지 못했습니다.')).toBeVisible()
  expect(within(region).queryByText('저장된 증거가 없습니다.')).not.toBeInTheDocument()
})

test('실행 상세가 거절되면 회차를 다시 읽지 못하는 동안 회차의 값을 가리고, 읽으면 다시 보인다', async () => {
  serve([recorded()], { verdictReason: '가려질 이유' })
  show(address)
  expect(await screen.findByText('가려질 이유')).toBeVisible()

  let readable = false
  let failed = 0
  server.use(
    http.get(path + '/execution-view', ({ request }) => {
      if (new URL(request.url).searchParams.get('screen') === 'S7') return refusal('FORBIDDEN', 403)
      if (readable) return undefined
      failed += 1
      return refusal('UNAVAILABLE', 503)
    }),
  )
  changed()
  await waitFor(() => expect(screen.queryByText('가려질 이유')).not.toBeInTheDocument())
  await waitFor(() => expect(failed).toBeGreaterThan(0))
  await act(() => new Promise((resolve) => setTimeout(resolve, 100)))
  expect(screen.getByRole('alert')).toHaveTextContent('접근 권한이 없습니다.')
  expect(screen.queryByRole('link', { name: 'QA-001 로그인 검사' })).not.toBeInTheDocument()
  expect(screen.queryByText(user.email, { exact: false, selector: 'td, span' })).not.toBeInTheDocument()

  readable = true
  changed()
  expect(await screen.findByRole('link', { name: 'QA-001 로그인 검사' })).toBeVisible()
})

/** 강조를 건 칸의 글이다. */
function highlights(targets?: Element[]) {
  const shown: string[] = []
  // jsdom에는 animate가 없다.
  Element.prototype.animate = function animate() {
    shown.push(this.textContent)
    targets?.push(this)
    return {} as Animation
  }
  onTestFinished(() => void Reflect.deleteProperty(Element.prototype, 'animate'))
  return shown
}

test('다른 곳에서 바뀐 실행 상태와 판정 칸, 열어 둔 상세의 상태만 강조한다', async () => {
  const targets: Element[] = []
  const shown = highlights(targets)
  const state = serve([startedRun()])
  const page = show(address)
  await within(await panel()).findAllByText('실행 중')
  expect(shown).toEqual([])

  state.attempts = [startedRun({ status: 'recorded', verdict: 'PASS' })]
  changed()
  await waitFor(() => expect(shown).toHaveLength(3))
  expect(shown.filter((text) => text.includes('PASS'))).not.toHaveLength(0)

  state.attempts = [...state.attempts, second({ status: 'running', startedAt })]
  changed()
  const trigger = await screen.findByRole('button', { name: /^시도 #1 PASS/ })
  await page.input.click(trigger)
  await page.input.click(attemptRow(2))
  const selected = attemptTrigger(2)
  expect(selected).toHaveAccessibleName(/^시도 #2 실행 중/)
  targets.length = 0

  state.attempts = [state.attempts[0]!, second({ status: 'recorded', verdict: 'FAIL', startedAt })]
  changed()
  await waitFor(() => expect(targets.some((node) => selected.contains(node) && node.textContent === 'FAIL')).toBe(true))
  expect(selected).toHaveAccessibleName(/^시도 #2 FAIL/)
  const header = within((await panel()).querySelector('header')!)
  const meta = within(header.getByText(`실행자 ${user.email}`).parentElement!)
  expect(meta.getByText('FAIL')).toBeInTheDocument()
})

test('움직임을 줄인 설정과 다시 연결해 읽은 값은 강조하지 않는다', async () => {
  const shown = highlights()
  const media = window.matchMedia.bind(window)
  const preference = vi.spyOn(window, 'matchMedia')
  preference.mockImplementation(media)
  onTestFinished(() => preference.mockRestore())
  const state = serve([startedRun()])
  show(address)
  await within(await panel()).findAllByText('실행 중')

  // 열리기 전의 연결이 끊기면 권한을 확인하는 조회가 끊긴 동안 새 값을 읽는다.
  await waitFor(() => expect(streams.current()).toMatchObject({ opened: true }))
  expect(streams.current()!.url.searchParams.get('projectId')).toBe(project.id)
  state.attempts = [startedRun({ status: 'recorded', verdict: 'PASS' })]
  act(() => streams.current()!.fail())
  await waitFor(async () => expect(within(await panel()).getAllByText('PASS')[0]).toBeVisible(), { timeout: 4000 })
  expect(shown).toEqual([])

  preference.mockImplementation((query) => ({ ...media(query), matches: query === '(prefers-reduced-motion: reduce)' }))
  await waitFor(() => expect(screen.queryByText(/^서버 연결 끊김|^서버에 다시 연결 중/)).not.toBeInTheDocument())
  state.attempts = [startedRun({ status: 'recorded', verdict: 'FAIL' })]
  changed()
  await waitFor(async () => expect(within(await panel()).getAllByText('FAIL')[0]).toBeVisible())
  expect(shown).toEqual([])
})

test('본인이 취소해 바뀐 상태는 강조하지 않는다', async () => {
  const shown = highlights()
  const state = serve([attempt()])
  server.use(
    http.post(endpoint('/runs/' + attempt().runId + '/cancel'), async () => {
      state.attempts = [aborted('waiting_cancelled')]
      // 요청의 답보다 신호가 먼저 오고, 신호로 읽은 값이 먼저 그려진다.
      changed()
      await delay(300)
      return HttpResponse.json<WaitingCancelled>(
        { runId: attempt().runId, status: 'aborted', abortCause: 'waiting_cancelled', endedAt },
        { status: 202 },
      )
    }),
  )
  const page = show(address)
  await page.input.click(await screen.findByRole('button', { name: '실행 취소' }))
  const dialog = await screen.findByRole('alertdialog', { name: '대기 중인 실행을 취소할까요?' })
  await page.input.click(within(dialog).getByRole('button', { name: '실행 취소' }))

  await waitFor(async () => expect(within(await panel()).getAllByText('취소')[0]).toBeVisible())
  expect(shown).toEqual([])
})

test('서버 연결이 끊기면 경과 시간이 마지막 값에서 멈춘다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  onTestFinished(() => void vi.useRealTimers())
  vi.setSystemTime(new Date('2026-12-24T05:05:00Z'))
  serve([startedRun({ startedAt: '2026-12-24T05:03:00Z' })])
  show(address)
  expect(await screen.findByText('2분 경과')).toBeVisible()

  act(() => onlineManager.setOnline(false))
  await act(() => vi.advanceTimersByTimeAsync(180_000))
  expect(screen.getByText('2분 경과')).toBeVisible()

  act(() => onlineManager.setOnline(true))
  await act(() => vi.advanceTimersByTimeAsync(100))
  expect(await screen.findByText('5분 경과')).toBeVisible()
})

test('서버 연결이 끊긴 동안 TC 추가·담당자 변경·이 TC 실행은 누르면 끊김 띠로 간다', async () => {
  serve([aborted('timeout')])
  const page = show(address)
  const run = await screen.findByRole('button', { name: '이 TC 실행' })
  await waitFor(() => expect(run).toBeEnabled())

  act(() => onlineManager.setOnline(false))
  for (const label of ['TC 추가', '담당자 변경', '이 TC 실행']) {
    const button = screen.getByRole('button', { name: label })
    await waitFor(() => expect(button).toHaveAttribute('aria-disabled', 'true'))
    await page.input.click(button)
    expect(screen.getByText(/^서버 연결 끊김/)).toHaveFocus()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  }
})

test('접근을 잃었다는 신호를 받으면 그 프로젝트의 구독을 버리고 거절 안내를 보인다', async () => {
  serve([attempt()])
  show(address)
  await within(await panel()).findByText('실행 대기')

  server.use(http.get(path + '/execution-view', () => refusal('FORBIDDEN', 403)))
  act(() => streams.current()!.reset('scope_changed'))

  expect(await screen.findByText('접근 권한이 없습니다.')).toBeVisible()
  await waitFor(() => expect(streams.current()?.url.searchParams.get('projectId')).toBeNull())
})

test('다른 사유로 막힌 「이 TC 실행」은 서버 연결이 끊겨도 그 사유로 막혀 있다', async () => {
  serve([aborted('timeout')])
  const blocked = { state: 'blocked', reason: 'login_required' } as const
  server.use(
    http.get('*/api/v1/console/me/daemon', () =>
      HttpResponse.json({
        ...connectedEnvironment,
        tcExecution: blocked,
        profiles: [{ ...builtin, tcExecution: blocked }],
      }),
    ),
  )
  show(address)
  const button = await screen.findByRole('button', { name: '이 TC 실행' })
  await waitFor(() => expect(button).toHaveAccessibleDescription(/.+/))
  const reason = document.getElementById(button.getAttribute('aria-describedby')!)!.textContent

  act(() => onlineManager.setOnline(false))
  expect(await screen.findByText(/^서버 연결 끊김/)).toBeVisible()
  expect(button).toBeDisabled()
  expect(button).not.toHaveAttribute('aria-disabled')
  expect(button).toHaveAccessibleDescription(reason)
})
