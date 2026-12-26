import '@testing-library/jest-dom/vitest'

import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, onTestFinished, test } from 'vitest'

import type { ExecutionView, RoundView, RoundViewCase } from '@/api/schema.gen'
import { endpoint, project, setupCatalogServer, show, user } from '@/test/catalog-page'
import { roundChanged, streamPosition } from '@/test/event-source'
import { chooseTableView, runAttempt, runDetail, runRound, runTc } from '@/test/runs'

const server = setupCatalogServer()

const attempt = (tc: number, attemptNo: number, over: Parameters<typeof runAttempt>[0] = {}) =>
  runAttempt({ runId: `dddddddd-0000-4000-8000-0000000000${tc}${attemptNo}`, attemptNo, ...over })
const passed = { status: 'recorded', verdict: 'PASS', startedAt: '2026-12-25T00:00:00Z' } as const
const testCase = (tc: number, name: string, attempts: RoundViewCase['attempts']): RoundViewCase => ({
  tcId: `cccccccc-0000-4000-8000-00000000000${tc}`,
  tcKey: `QA-00${tc}`,
  name,
  attempts,
})

/** 시도가 둘인 TC, 없는 TC, 하나인 TC다. */
const initial = () => [
  testCase(1, '로그인', [attempt(1, 1, passed), attempt(1, 2, passed)]),
  testCase(2, '결제', []),
  testCase(3, '검색', [attempt(3, 1, { waitReason: 'login' })]),
]

/** 돌려받은 값을 바꾸면 다음 조회부터 새 값을 보낸다. */
function serve(over: Partial<RoundView> = {}) {
  const state = { cases: initial(), over }
  server.use(
    http.get(endpoint(`/projects/${project.id}/execution-view`), ({ request }) => {
      const params = new URL(request.url).searchParams
      const row = runRound({ tcCount: 3, ...state.over })
      const view = { ...streamPosition, canWriteRounds: true }
      if (params.get('screen') === 'S4')
        return HttpResponse.json<ExecutionView>({ ...view, screen: 'S4', rounds: [row] })
      const rounds = [{ ...row, cases: state.cases }]
      if (params.get('screen') === 'S6') return HttpResponse.json<ExecutionView>({ ...view, screen: 'S6', rounds })
      const found = state.cases.flatMap((tc) => tc.attempts).find((item) => item.runId === params.get('runId'))!
      return HttpResponse.json<ExecutionView>({ ...view, screen: 'S7', rounds, detail: runDetail({ attempt: found }) })
    }),
  )
  return state
}

const address = '/rounds/12?project=QA'
const grid = () => screen.findByRole('grid', { name: '회차 격자' })
const table = () => screen.findByRole('table', { name: 'TC 목록' })
const first = () => screen.getByRole('link', { name: 'QA-001 로그인 · 시도 1 · PASS' })
const second = () => screen.getByRole('link', { name: 'QA-001 로그인 · 시도 2 · PASS' })
const missing = () => screen.getByRole('button', { name: 'QA-002 결제 · 미실행' })
const held = () => screen.getByRole('link', { name: 'QA-003 검색 · 시도 1 · 실행 대기 · 로그인 필요' })

test.each([
  ['in_progress', grid],
  ['awaiting_review', table],
] as const)('고른 보기가 없으면 %s 회차의 기본 보기로 연다', async (phase, view) => {
  serve({ phase })
  show(address)
  expect(await view()).toBeVisible()
})

test('고른 보기를 계정별로 저장하고, 열린 화면의 회차 상태가 바뀌어도 보기를 바꾸지 않는다', async () => {
  localStorage.setItem('qarness.round-view.another-user', 'table')
  const state = serve()
  const { input } = show(address)
  await grid()
  await input.click(screen.getByRole('button', { name: '표 보기' }))
  expect(await table()).toBeVisible()
  expect(localStorage.getItem(`qarness.round-view.${user.id}`)).toBe('table')
  cleanup()

  const next = show(address)
  await table()
  await next.input.click(screen.getByRole('button', { name: '격자 보기' }))
  await grid()
  state.over = { phase: 'awaiting_review' }
  roundChanged(project.id, project.id)
  expect(await screen.findByText('실행 끝남')).toBeVisible()
  expect(screen.getByRole('grid', { name: '회차 격자' })).toBeVisible()
})

test('Tab이 들어갈 칸은 하나이고, 화살표는 시도가 없으면 가장 가까운 칸으로 옮긴다', async () => {
  serve()
  const { input } = show(address)
  await grid()
  expect([first(), second(), missing(), held()].map((cell) => cell.tabIndex)).toEqual([0, -1, -1, -1])
  act(() => first().focus())
  await input.keyboard('{ArrowLeft}{ArrowUp}')
  expect(first()).toHaveFocus()
  await input.keyboard('{ArrowRight}')
  expect(second()).toHaveFocus()
  // 시도 3은 없고, 아래 TC에는 시도 2가 없어 「미실행」 칸에 멈춘다.
  await input.keyboard('{ArrowRight}{ArrowDown}')
  expect(missing()).toHaveFocus()
  expect(missing().tabIndex).toBe(0)
  await input.keyboard('{ArrowRight}{ArrowDown}')
  expect(held()).toHaveFocus()
  await input.keyboard('{ArrowDown}{ArrowUp}{ArrowUp}')
  expect(first()).toHaveFocus()

  await input.keyboard('{ArrowDown}[Space]')
  expect(screen.getByRole('checkbox', { name: 'QA-002 결제' })).toBeChecked()
  expect(screen.getByText('1개 선택')).toBeVisible()
  await input.keyboard('{Enter}')
  expect(screen.queryByRole('region', { name: '실행 상세' })).toBeNull()
})

test('격자 머리에서 Tab과 Space로 모두 고르고, 표 보기로 바꿔도 선택이 남는다', async () => {
  serve()
  const { input } = show(address)
  await grid()
  const all = () => screen.getByRole('checkbox', { name: 'TC 모두 선택' })
  act(() => screen.getByRole('button', { name: '표 보기' }).focus())
  while (document.activeElement !== all()) await input.tab()
  await input.keyboard('[Space]')
  expect(screen.getByText('3개 선택')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '표 보기' }))
  await table()
  expect(all()).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'QA-003 검색' })).toBeChecked()
})

test('칸에서 연 상세는 Esc 한 번이나 닫기로 닫고, 연 칸으로 초점을 돌린다', async () => {
  serve()
  const { input, router } = show(address)
  await grid()
  const entries = router.history.length
  act(() => first().focus())
  await input.keyboard('{ArrowRight}{Enter}')
  expect(await screen.findByRole('region', { name: '실행 상세' })).toBeVisible()
  expect(router.state.location.pathname).toBe('/rounds/12/runs/QA-001/2')
  expect(second()).toHaveAttribute('aria-current', 'true')
  // 격자에서 고른 것은 방문 기록을 더하지 않는다.
  expect(router.history.length).toBe(entries)
  // 상세 본문의 글자를 누르면 바깥 회차 화면에 초점이 남는다.
  await input.click(await screen.findByText('실행 Agent · 1차 판정'))
  await input.keyboard('{Escape}')
  await waitFor(() => expect(second()).toHaveFocus())

  await input.click(held())
  const panel = await screen.findByRole('region', { name: '실행 상세' })
  // Safari에서 마우스를 누르면 닫기 버튼 대신 회차 화면이 초점을 받은 채 클릭이 발생한다.
  act(() => panel.closest<HTMLElement>('[data-round-screen]')!.focus())
  fireEvent.click(within(panel).getByRole('button', { name: /닫기/ }))
  await waitFor(() => expect(held()).toHaveFocus())
})

test('TC 이름과 여백은 최신 시도를 열고, 상세를 닫으면 그 시도 칸으로 돌아간다', async () => {
  serve()
  const { input, router } = show(address)
  const view = within(await grid())
  const name = view.getByRole('link', { name: 'QA-001 로그인' })
  expect(name.tabIndex).toBe(-1)
  act(() => name.focus())
  await input.keyboard('{ArrowRight}[Space]')
  expect(name).toHaveFocus()
  expect(first().tabIndex).toBe(0)
  expect(view.getByRole('checkbox', { name: 'QA-001 로그인' })).not.toBeChecked()

  await input.click(name)
  const panel = await screen.findByRole('region', { name: '실행 상세' })
  expect(router.state.location.pathname).toBe('/rounds/12/runs/QA-001/2')
  await input.click(within(panel).getByRole('button', { name: /닫기/ }))
  await waitFor(() => expect(second()).toHaveFocus())

  await input.click(view.getByRole('rowheader', { name: /QA-003 검색/ }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/rounds/12/runs/QA-003/1'))
  await input.keyboard('{Escape}')
  await waitFor(() => expect(held()).toHaveFocus())
})

test('상세의 글자를 고른 뒤 다른 TC 이름을 누르면 그 TC의 상세를 연다', async () => {
  serve()
  const { input } = show(address)
  const view = within(await grid())
  await input.click(view.getByRole('link', { name: 'QA-001 로그인' }))
  const panel = within(await screen.findByRole('region', { name: '실행 상세' }))
  const range = document.createRange()
  range.selectNodeContents(panel.getByRole('heading', { name: 'QA-001 로그인' }))
  const selection = window.getSelection()!
  selection.removeAllRanges()
  selection.addRange(range)
  onTestFinished(() => selection.removeAllRanges())
  expect(selection.toString()).toBe('QA-001 로그인')

  fireEvent.click(view.getByRole('link', { name: 'QA-003 검색' }))

  expect(await panel.findByRole('heading', { name: 'QA-003 검색' })).toBeVisible()
})

test('미실행 TC와 시도 사이 빈 칸에서는 상세를 열지 않는다', async () => {
  serve()
  const { input, router } = show(address)
  const view = within(await grid())
  const header = view.getByRole('rowheader', { name: /QA-002 결제/ })
  expect(within(header).queryByRole('link')).toBeNull()
  await input.click(header)
  await input.click(within(held().closest('tr')!).getByRole('gridcell', { name: '' }))
  expect(router.state.location.pathname).toBe('/rounds/12')
})

test('다른 곳의 변경은 바뀐 칸만 강조하고 선택과 초점을 그대로 둔다', async () => {
  const shown: Element[] = []
  // jsdom에는 animate가 없다.
  Element.prototype.animate = function animate(this: Element) {
    shown.push(this)
    return {} as Animation
  }
  onTestFinished(() => void Reflect.deleteProperty(Element.prototype, 'animate'))
  const state = serve()
  const { input } = show(address)
  await grid()
  await input.click(screen.getByRole('checkbox', { name: 'QA-001 로그인' }))
  const focused = missing()
  act(() => focused.focus())
  expect(shown).toEqual([])

  state.cases = state.cases.map((tc, index) => (index === 1 ? { ...tc, attempts: [attempt(2, 1)] } : tc))
  roundChanged(project.id, project.id)
  await waitFor(() => expect(focused).toHaveAccessibleName('QA-002 결제 · 시도 1 · 실행 대기'))
  expect(focused).toHaveFocus()
  expect(focused.tabIndex).toBe(0)
  expect(screen.getByRole('checkbox', { name: 'QA-001 로그인' })).toBeChecked()
  expect(shown).toEqual([focused])
})

test('요약은 최신 시도로 세고, 실행이 끝나면 TC 수와 PASS가 아닌 TC 안내를 보인다', async () => {
  const summary = {
    ...runRound().summary,
    waiting: 1,
    ended: 1,
    unexecuted: 1,
    verdictCounts: { PASS: 1, FAIL: 0, BLOCKED: 0, INCONCLUSIVE: 0 },
  }
  const state = serve({ summary })
  const { input } = show(address)
  await grid()
  const line = (text: string) => screen.getByText((_, node) => node?.tagName === 'P' && node.textContent === text)
  expect(line('TC 3 · 대기 1 · 끝남 1 · 미실행 1')).toBeVisible()
  expect(line('최신 시도 결과 · PASS 1')).toBeVisible()
  const notice = 'PASS가 아닌 TC를 확인하고, 필요하면 다시 실행하세요.'
  expect(screen.queryByText(notice)).toBeNull()
  await input.click(screen.getByRole('button', { name: '범례' }))
  expect(within(screen.getByRole('list', { name: '범례' })).getByText('조치가 필요한 대기')).toBeVisible()

  state.over = { phase: 'awaiting_review', summary: { ...summary, waiting: 0, unexecuted: 0, ended: 3 } }
  roundChanged(project.id, project.id)
  expect(await screen.findByText(notice)).toBeVisible()
  expect(line('TC 3')).toBeVisible()
  expect(line('최신 시도 결과 · PASS 1 · 판정 없이 끝남 2')).toBeVisible()
})

test.each([
  ['시도가 하나도 없으면 「#1」 한 열이다', [testCase(1, runTc.name, [])], ['TC', '#1']],
  ['시도 열은 가장 많은 시도 번호까지다', initial(), ['TC', '#1', '#2']],
])('%s', async (_, cases, expected) => {
  const state = serve()
  state.cases = cases
  show(address)
  const headers = within(await grid()).getAllByRole('columnheader')
  expect(headers.map((header) => header.textContent)).toEqual(expected)
})

const mine = { requesterId: user.id, requesterName: user.email }
const theirs = { requesterId: project.id, requesterName: 'other@example.org' }
const exitUnconfirmed = { status: 'running', startedAt: passed.startedAt, exitUnconfirmed: true } as const

test.each([
  ['내 로그인 대기', mine, { waitReason: 'login' }, '실행 대기 · 로그인 필요', /조치 필요 ·\s*로그인 필요/],
  [
    '남의 로그인 대기',
    theirs,
    { waitReason: 'login' },
    '실행 대기 · 실행자 로그인 필요',
    /^실행 대기\s*실행자 로그인 필요$/,
  ],
  ['내 종료 미확인', mine, exitUnconfirmed, 'PC 확인 필요', /조치 필요 ·\s*PC 확인 필요/],
  ['남의 PC 연결 대기', theirs, { waitReason: 'connection' }, '실행 대기 · PC 연결 대기', /^실행 대기\s*PC 연결 대기$/],
  ['남의 종료 미확인', theirs, exitUnconfirmed, '실행자 PC 확인 필요', /^실행 중\s*실행자 PC 확인 필요$/],
] as const)('%s: 누구의 일인지에 맞춰 부른다', async (_, actor, over, label, cell) => {
  const state = serve()
  state.cases = [testCase(1, '로그인', [attempt(1, 1, { ...over, ...actor })])]
  const { input } = show(address)
  await grid()
  const link = screen.getByRole('link', { name: `QA-001 로그인 · 시도 1 · ${label}` })
  fireEvent.pointerOver(link)
  await waitFor(() =>
    expect(document.querySelector('[data-cell-tip]')).toHaveTextContent(`${label} · 실행자 ${actor.requesterName}`),
  )
  await input.click(screen.getByRole('button', { name: '표 보기' }))
  expect(within(await table()).getByRole('cell', { name: cell })).toBeVisible()
})

test('도움말은 같은 칸의 아이콘으로 옮겨도 남고 칸을 벗어나면 사라진다', async () => {
  serve()
  show(address)
  await grid()
  const cell = first()
  const icon = cell.querySelector('svg')!
  const tip = () => document.querySelector('[data-cell-tip]')
  fireEvent.pointerOver(cell)
  await waitFor(() => expect(tip()).toHaveTextContent('PASS'))
  fireEvent.pointerOut(cell, { relatedTarget: icon })
  fireEvent.pointerOver(icon, { relatedTarget: cell })
  expect(tip()).toHaveTextContent('PASS')
  fireEvent.pointerOut(icon, { relatedTarget: cell.closest('td') })
  expect(tip()).toBeNull()
})

const tip = () => document.querySelector('[data-cell-tip]')

test('표에서 상태 칸을 누르면 도움말을 닫는다', async () => {
  chooseTableView()
  serve()
  const { input } = show(address)
  const cell = within(await table()).getAllByRole('cell', { name: /판정 제출/ })[0]!
  fireEvent.pointerOver(cell)
  await waitFor(() => expect(tip()).toHaveTextContent(`실행자 ${user.email}`))
  await input.click(cell)
  expect(tip()).toBeNull()
})

test('다시 읽어 도움말의 기준 요소가 사라지면 닫는다', async () => {
  chooseTableView()
  const state = serve()
  show(address)
  const name = within(await table())
    .getByText('결제')
    .closest<HTMLElement>('[data-tip]')!
  // 말줄임된 이름만 도움말을 띄운다.
  Object.defineProperty(name, 'scrollWidth', { value: 1 })
  fireEvent.pointerOver(name)
  await waitFor(() => expect(tip()).toHaveTextContent('QA-002 결제'))
  state.cases = [testCase(2, '결제', [attempt(2, 1, passed)])]
  roundChanged(project.id, project.id)
  await screen.findByRole('link', { name: 'QA-002 결제' })
  expect(tip()).not.toBeVisible()
})
