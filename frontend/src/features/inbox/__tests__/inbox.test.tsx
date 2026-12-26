import '@testing-library/jest-dom/vitest'

import { act, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { toast } from 'sonner'
import { afterEach, expect, onTestFinished, test, vi } from 'vitest'

import type { ExecutionView, InboxChange, InboxItem, InboxView } from '@/api/schema.gen'
import { endpoint, project, projectB, setupCatalogServer, show, user } from '@/test/catalog-page'
import { signal, streamPosition } from '@/test/event-source'
import { forbidWrite, sessions } from '@/test/forbidden-write'
import { holdResponse } from '@/test/hold-response'
import { emptyInbox } from '@/test/inbox'
import { runAttempt, runDetail, runRound } from '@/test/runs'

const server = setupCatalogServer()

// 닫히지 않은 안내는 다음 시험의 화면에 다시 그려진다.
afterEach(() => void toast.dismiss())

const roundId = 'eeeeeeee-0000-4000-8000-000000000012'

function item(n: number, over: Partial<InboxItem> = {}): InboxItem {
  return {
    itemId: `ffffffff-0000-4000-8000-${String(n).padStart(12, '0')}`,
    tab: 'inbox',
    grade: 'action_required',
    kind: 'execution_failed',
    abortCause: 'timeout',
    target: { roundNo: 12, tcKey: 'QA-001', tcName: `검사 ${n}`, attemptNo: 1 },
    updatedAt: new Date(Date.UTC(2026, 11, 25, 0, 0) - n * 60_000).toISOString(),
    unread: false,
    roundId,
    runId: 'dddddddd-0000-4000-8000-000000000001',
    ...over,
  }
}

const stalled = (n: number, over: Partial<InboxItem> = {}) =>
  item(n, { kind: 'wait_stalled', abortCause: undefined, waitingCount: 2, ...over })

/** 항목을 바꾸면 다음 조회부터 새 값을 보낸다. 쪽은 50건이다. */
function serve(items: InboxItem[], forProject = project) {
  const state = {
    items,
    changes: [] as [string, InboxChange][],
    /** 다음 조회를 실패시킨다. */
    failing: null as null | 'all' | 'next-page',
    /** 다음 변경의 답이다. 없으면 바꾼다. */
    answer: null as null | 'resolved' | 404 | 500,
  }
  server.use(
    http.get(endpoint(`/projects/${forProject.id}/inbox`), ({ request }) => {
      const params = new URL(request.url).searchParams
      const tab = params.get('tab') as InboxView['tab']
      const after = Number(params.get('pageAfter') ?? 0)
      if (state.failing === 'all' || (state.failing === 'next-page' && after)) {
        return HttpResponse.json({ code: 'UNAVAILABLE' }, { status: 503 })
      }
      const open = state.items.filter((entry) => entry.tab === 'inbox')
      const listed = state.items.filter((entry) => entry.tab === tab)
      return HttpResponse.json<InboxView>({
        ...emptyInbox,
        tab,
        inbox: {
          actionRequiredCount: open.length,
          snoozedCount: state.items.filter((entry) => entry.tab === 'snoozed').length,
          preview: open.slice(0, 3),
        },
        items: listed.slice(after, after + 50),
        nextPage: listed.length > after + 50 ? String(after + 50) : null,
      })
    }),
    http.patch(endpoint(`/projects/${forProject.id}/inbox/:itemId`), async ({ request, params }) => {
      const change = (await request.json()) as InboxChange
      const at = state.items.findIndex((entry) => entry.itemId === params.itemId)
      const entry = state.items[at]!
      if (change.read) {
        state.items[at] = { ...entry, unread: false }
        return HttpResponse.json(state.items[at])
      }
      state.changes.push([entry.itemId, change])
      const { answer } = state
      state.answer = null
      if (answer === 404) {
        state.items.splice(at, 1)
        return HttpResponse.json({ code: 'NOT_FOUND' }, { status: 404 })
      }
      if (answer === 500) return HttpResponse.json({ code: 'INTERNAL' }, { status: 500 })
      if (answer === 'resolved') {
        state.items[at] = { ...entry, tab: 'done', resolved: true }
      } else {
        const tab = change.completed ? 'done' : change.snoozed ? 'snoozed' : 'inbox'
        state.items[at] = { ...entry, tab }
      }
      return HttpResponse.json(state.items[at])
    }),
  )
  return state
}

function serveTwoProjects(inA: InboxItem[], inB: InboxItem[]) {
  server.use(http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])))
  serve(inA)
  serve(inB, projectB)
}

async function switchToProjectB(input: ReturnType<typeof show>['input']) {
  await input.click(screen.getByRole('button', { name: `${project.name} · 프로젝트 선택` }))
  await input.click(within(await screen.findByRole('menu')).getByRole('menuitemradio', { name: projectB.name }))
}

const list = () => screen.findByRole('region', { name: '받은 일 목록' })
const row = (name: string) => screen.findByRole('link', { name: new RegExp(name) })
const detail = (title: string) => screen.findByRole('region', { name: title })
const detailTitle = (title: string) => screen.findByRole('heading', { name: title, level: 2 })
const pageTitle = () => screen.getByRole('heading', { name: '받은 일', level: 1 })
const tab = (name: string | RegExp) => screen.findByRole('tab', { name })
const sidebar = () => screen.getByRole('navigation', { name: '사이드바' })
const badge = () => sidebar().querySelector('[data-slot="sidebar-menu-badge"]')

test.each([
  ['start_rejected', '실행을 시작하지 못했습니다'],
  ['output_invalid', '실행이 판정 없이 끝났습니다'],
  ['device_replaced', '실행이 중단됐습니다'],
] as const)('실행 실패의 사유 %s는 「%s」이고 완료와 미루기를 둔다', async (abortCause, title) => {
  serve([item(1, { abortCause })])
  show(`/inbox?item=${item(1).itemId}`)
  const panel = await detail(title)
  expect(panel).toHaveTextContent('12회차 · QA-001 검사 1 · #1')
  expect(panel).toHaveTextContent('다시 실행하지 않으려면 「완료」를 누르세요.')
  expect(within(panel).getByRole('link', { name: '실행 상세 열기' })).toBeVisible()
  expect(within(panel).getByRole('button', { name: '완료' })).toBeVisible()
  expect(within(panel).getByRole('button', { name: '미루기' })).toBeVisible()
})

test('PC 연결 대기는 남은 건수를 적고 실행 환경으로 보내며 완료를 두지 않는다', async () => {
  serve([stalled(1)])
  show(`/inbox?item=${item(1).itemId}`)
  const panel = await detail('PC 연결을 기다리고 있습니다')
  expect(panel).toHaveTextContent('12회차 · QA-001 검사 1 외 1건')
  expect(panel).not.toHaveTextContent('#1')
  expect(panel).toHaveTextContent('PC를 켜고 연결하세요.')
  expect(within(panel).getByRole('link', { name: '실행 환경 열기' })).toHaveAttribute('href', '/environment')
  expect(within(panel).getByRole('button', { name: '미루기' })).toBeVisible()
  expect(within(panel).queryByRole('button', { name: '완료' })).not.toBeInTheDocument()
})

test.each([
  ['snoozed', ['완료', '미룸 해제'], '다시 실행하세요.'],
  ['done', [], '처리가 끝난 항목입니다.'],
] as const)('%s 탭의 상세', async (view, buttons, sentence) => {
  serve([item(1, { tab: view })])
  show(`/inbox?tab=${view}&item=${item(1).itemId}`)
  const panel = await detail('실행이 중단됐습니다')
  expect(panel).toHaveTextContent(sentence)
  expect(within(panel).getByRole('link', { name: '실행 상세 열기' })).toBeVisible()
  const names = within(panel)
    .getAllByRole('button')
    .map((button) => button.textContent)
  expect(names.filter(Boolean)).toEqual(buttons)
})

test('탭과 사이드바의 건수는 같고, 화살표와 Enter로 연 항목은 Esc로 닫아 그 행으로 돌아간다', async () => {
  const state = serve([item(1), item(2, { unread: true }), item(3, { tab: 'snoozed' })])
  const { input, router } = show('/inbox')
  const first = await row('검사 1')
  expect(await tab('받은 일 2')).toBeVisible()
  expect(await tab('미룬 일 1')).toBeVisible()
  expect(await tab('완료')).toBeVisible()
  expect(badge()).toHaveTextContent('2')

  first.focus()
  await input.keyboard('{ArrowDown}')
  const second = await row('검사 2')
  expect(second).toHaveFocus()
  expect(second).toHaveAccessibleName(/읽지 않음/)
  await input.keyboard('{Enter}')
  await waitFor(async () => expect(await detailTitle('실행이 중단됐습니다')).toHaveFocus())
  expect(router.state.location.search).toEqual({ item: item(2).itemId })
  await waitFor(() => expect(second).not.toHaveAccessibleName(/읽지 않음/))
  expect(state.items[1]!.unread).toBe(false)

  await input.keyboard('{Escape}')
  await waitFor(async () => expect(await row('검사 2')).toHaveFocus())
  expect(router.state.location.search).toEqual({})

  await input.click(await tab('미룬 일 1'))
  expect(await row('검사 3')).toBeVisible()
  expect(router.state.location.search).toEqual({ tab: 'snoozed' })
  await input.click(await tab('완료'))
  expect(await within(await list()).findByText('완료된 일이 없습니다.')).toBeVisible()
  expect(screen.getByRole('link', { name: '홈으로' })).toHaveAttribute('href', '/')
})

test('주소의 항목이 읽은 목록에 없으면 상세를 열지 않는다', async () => {
  serve([item(1)])
  show(`/inbox?item=${item(9).itemId}`)
  await row('검사 1')
  expect(screen.queryByRole('heading', { level: 2 })).not.toBeInTheDocument()
})

test('바꾸면 상세를 닫고 알리며, 되돌리기는 같은 값을 반대로 보내고 그 행에 초점을 둔다', async () => {
  const state = serve([item(1), item(2)])
  const { input } = show('/inbox')
  await input.click(await row('검사 1'))
  await input.click(await screen.findByRole('button', { name: '완료' }))
  expect(await screen.findByText('완료했습니다.')).toBeVisible()
  await waitFor(() => expect(screen.queryByRole('link', { name: /검사 1/ })).not.toBeInTheDocument())
  expect(screen.queryByRole('heading', { level: 2 })).not.toBeInTheDocument()
  expect(pageTitle()).toHaveFocus()
  expect(badge()).toHaveTextContent('1')

  await input.click(screen.getByRole('button', { name: '되돌리기' }))
  await waitFor(async () => expect(await row('검사 1')).toHaveFocus())
  expect(state.changes).toEqual([
    [item(1).itemId, { completed: true }],
    [item(1).itemId, { completed: false }],
  ])
})

test('그사이 해결된 항목은 되돌리기 없이 알리고 상세를 끝난 항목으로 바꾼다', async () => {
  const state = serve([item(1)])
  const { input } = show('/inbox')
  await input.click(await row('검사 1'))
  state.answer = 'resolved'
  await input.click(await screen.findByRole('button', { name: '미루기' }))
  expect(await screen.findByText('이미 처리된 항목입니다.')).toBeVisible()
  expect(screen.queryByRole('button', { name: '되돌리기' })).not.toBeInTheDocument()
  const panel = await detail('실행이 중단됐습니다')
  expect(panel).toHaveTextContent('처리가 끝난 항목입니다.')
  expect(within(panel).queryByRole('button', { name: '미루기' })).not.toBeInTheDocument()
  await waitFor(() => expect(screen.queryByRole('link', { name: /검사 1/ })).not.toBeInTheDocument())
  expect(await detailTitle('실행이 중단됐습니다')).toHaveFocus()
})

test('항목이 없어졌으면 상세를 닫고 다시 읽은 뒤 알린다', async () => {
  const state = serve([item(1), item(2)])
  const { input } = show('/inbox')
  await input.click(await row('검사 1'))
  state.answer = 404
  await input.click(await screen.findByRole('button', { name: '미루기' }))
  expect(await screen.findByText('더 이상 볼 수 없는 항목입니다.')).toBeVisible()
  expect(screen.queryByRole('link', { name: /검사 1/ })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { level: 2 })).not.toBeInTheDocument()
  expect(pageTitle()).toHaveFocus()
})

test.each([
  ['inbox', '미루기', '미루지 못했습니다. 다시 시도하세요.'],
  ['inbox', '완료', '완료하지 못했습니다. 다시 시도하세요.'],
  ['snoozed', '미룸 해제', '미룸을 해제하지 못했습니다. 다시 시도하세요.'],
] as const)('%s 탭의 「%s」가 실패하면 그 동작으로 알리고 상세와 초점을 그대로 둔다', async (tab, name, message) => {
  const state = serve([item(1, { tab, grade: 'info' })])
  const { input } = show(tab === 'inbox' ? '/inbox' : `/inbox?tab=${tab}`)
  await input.click(await row('검사 1'))
  state.answer = 500
  const button = await screen.findByRole('button', { name })
  await input.click(button)
  expect(await screen.findByText(message)).toBeVisible()
  expect(button).toHaveFocus()
  expect(screen.getByRole('heading', { level: 2 })).toBeVisible()
})

test('「더 보기」가 실패하면 받은 행을 두고, 다시 시도하면 새로 온 첫 행에 초점을 둔다', async () => {
  const state = serve(Array.from({ length: 51 }, (_, n) => item(n + 1)))
  const { input } = show('/inbox')
  const more = await screen.findByRole('button', { name: '더 보기' })
  state.failing = 'next-page'
  await input.click(more)
  expect(await screen.findByText('다음 항목을 불러오지 못했습니다.')).toBeVisible()
  expect(within(await list()).getAllByRole('listitem')).toHaveLength(50)
  expect(screen.queryByText('목록을 불러오지 못했습니다.')).not.toBeInTheDocument()

  state.failing = null
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  await waitFor(async () => expect(await row('검사 51 ')).toHaveFocus())
  expect(screen.queryByRole('button', { name: '더 보기' })).not.toBeInTheDocument()
})

test('다시 읽지 못하면 탭과 사이드바에 건수를 두지 않는다', async () => {
  const state = serve([item(1)])
  show('/inbox')
  await row('검사 1')
  expect(badge()).toHaveTextContent('1')
  state.failing = 'all'
  signal({ type: 'inbox.changed', entityId: user.id }, 1)
  expect(await screen.findByText('목록을 불러오지 못했습니다.')).toBeVisible()
  expect(await tab('받은 일')).toBeVisible()
  expect(badge()).not.toBeInTheDocument()
})

test('처음부터 읽지 못하면 다른 화면의 사이드바에도 건수를 두지 않는다', async () => {
  const state = serve([item(1)])
  state.failing = 'all'
  const { queryClient } = show('/account')
  await waitFor(() =>
    expect(queryClient.getQueryState(['inbox', user.id, project.id, 'summary'])?.status).toBe('error'),
  )
  expect(badge()).not.toBeInTheDocument()
})

test('받은 일이 아닌 화면에서도 사이드바에 건수를 둔다', async () => {
  serve([item(1)])
  show('/account')
  await waitFor(() => expect(badge()).toHaveTextContent('1'))
})

test('프로젝트를 바꾸면 앞 프로젝트의 항목을, 계정이 바뀌면 앞 계정의 항목을 두지 않는다', async () => {
  serveTwoProjects([item(1)], [item(2)])
  const { input, queryClient } = show('/inbox')
  await input.click(await row('검사 1'))
  await switchToProjectB(input)
  expect(await row('검사 2')).toBeVisible()
  expect(screen.queryByText(/검사 1/)).not.toBeInTheDocument()

  server.use(http.get(endpoint('/me'), () => HttpResponse.json({ ...user, id: projectB.id })))
  await act(() => queryClient.refetchQueries({ queryKey: ['console-session'] }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(screen.queryByText(/검사 2/)).not.toBeInTheDocument()
  expect(queryClient.getQueriesData({ queryKey: ['inbox', user.id] })).toEqual([])
})

test('받은 일에서 연 실행 상세는 닫으면 원래 탭과 항목으로 돌아간다', async () => {
  serve([item(1, { tab: 'snoozed' })])
  const attempt = runAttempt({ status: 'aborted', abortCause: 'timeout' })
  const rounds = [
    runRound({ roundId, cases: [{ tcId: project.id, tcKey: 'QA-001', name: '로그인', attempts: [attempt] }] }),
  ]
  server.use(
    http.get(endpoint(`/projects/${project.id}/execution-view`), ({ request }) => {
      const screenName = new URL(request.url).searchParams.get('screen') as 'S6' | 'S7'
      const view = { ...streamPosition, canWriteRounds: true, screen: screenName, rounds }
      return HttpResponse.json<ExecutionView>(screenName === 'S7' ? { ...view, detail: runDetail({ attempt }) } : view)
    }),
  )
  const address = { tab: 'snoozed', item: item(1).itemId }
  const { input, router } = show(`/inbox?tab=snoozed&item=${item(1).itemId}`)

  for (const close of ['button', 'escape'] as const) {
    await input.click(await screen.findByRole('link', { name: '실행 상세 열기' }))
    const button = await screen.findByRole('button', { name: '닫기 · 받은 일로 돌아가기' })
    if (close === 'button') await input.click(button)
    else await input.keyboard('{Escape}')
    await waitFor(async () => expect(await detailTitle('실행이 중단됐습니다')).toHaveFocus())
    expect(router.state.location.search).toEqual(address)
  }
})

/** 연 항목을 미루고, 목록에서 빠질 때까지 기다린다. */
async function snooze(input: ReturnType<typeof show>['input'], name: string) {
  await input.click(await row(name))
  await input.click(await screen.findByRole('button', { name: '미루기' }))
  await waitFor(() => expect(screen.queryByRole('link', { name: new RegExp(name) })).not.toBeInTheDocument())
}
const undoButtons = () => screen.queryAllByRole('button', { name: '되돌리기' })

test.each(['resolved', 404] as const)(
  '되돌리기 안내는 마지막 것 하나이고, 실패하면 남으며 답이 %s면 닫는다',
  async (answer) => {
    const state = serve([item(1), item(2), item(3)])
    const { input } = show('/inbox')
    await snooze(input, '검사 1')
    await snooze(input, '검사 2')
    await waitFor(() => expect(undoButtons()).toHaveLength(1))

    state.answer = 500
    await input.click(undoButtons()[0]!)
    expect(await screen.findByText('되돌리지 못했습니다. 다시 시도하세요.')).toBeVisible()
    await waitFor(() => expect(undoButtons()).toHaveLength(1))

    state.answer = answer
    await input.click(undoButtons()[0]!)
    await waitFor(() => expect(undoButtons()).toHaveLength(0))
    expect(state.changes.at(-1)).toEqual([item(2).itemId, { snoozed: false }])
  },
)

test('키보드로 누른 되돌리기가 실패하면 다시 보인 「되돌리기」에 초점이 남는다', async () => {
  const state = serve([item(1), item(2)])
  const { input } = show('/inbox')
  await snooze(input, '검사 1')
  state.answer = 500
  const first = await screen.findByRole('button', { name: '되돌리기' })
  first.focus()
  await input.keyboard('{Enter}')
  expect(await screen.findByText('되돌리지 못했습니다. 다시 시도하세요.')).toBeVisible()
  await waitFor(() => expect(screen.getByRole('button', { name: '되돌리기' })).toHaveFocus())
})

/** 되돌리기의 답을 붙잡아 둔다. 돌려받은 함수를 부르면 답한다. */
function holdUndo() {
  const held = holdResponse()
  server.use(
    http.patch(endpoint(`/projects/${project.id}/inbox/:itemId`), async () => {
      await held.pending
      return HttpResponse.json(item(1))
    }),
  )
  return held.release
}

async function pressUndo(input: ReturnType<typeof show>['input']) {
  const undo = await screen.findByRole('button', { name: '되돌리기' })
  undo.focus()
  await input.keyboard('{Enter}')
}

test.each([
  ['다른 탭으로 옮겼으면', () => tab(/미룬 일/)],
  ['다른 항목을 열었으면', () => row('검사 2')],
])('되돌리기의 답을 기다리는 동안 %s 초점을 가져오지 않는다', async (_, find) => {
  serve([item(1), item(2)])
  const { input } = show('/inbox')
  await snooze(input, '검사 1')
  const answer = holdUndo()
  await pressUndo(input)
  await input.click(await find())
  const target = document.activeElement

  answer()
  await waitFor(() => expect(undoButtons()).toHaveLength(0))
  await act(() => new Promise((resolve) => setTimeout(resolve, 100)))
  expect(target).toHaveFocus()
})

test.each(['resolved', 404] as const)(
  '키보드로 누른 되돌리기의 답이 %s면 사라진 버튼 대신 화면 제목에 초점을 둔다',
  async (answer) => {
    const state = serve([item(1), item(2)])
    const { input } = show('/inbox')
    await snooze(input, '검사 1')
    state.answer = answer
    // 토스트에 들어오기 전 자리가 제목이 아니어야 토스트가 되돌린 초점과 구분된다.
    const before = await row('검사 2')
    before.focus()
    await pressUndo(input)
    await waitFor(() => expect(undoButtons()).toHaveLength(0))
    await waitFor(() => expect(pageTitle()).toHaveFocus())
  },
)

/** 거둔 토스트도 잠시 남아, 떠 있는 토스트의 「닫기」를 고른다. */
const closeToast = () =>
  within(screen.getByRole('region', { name: '알림' }))
    .getAllByRole('button', { name: '닫기' })
    .find((button) => !button.closest('[data-removed="true"]'))!

test('미루기 뒤 되돌리기에 실패한 토스트를 닫으면 들어오기 전 자리로 초점이 간다', async () => {
  const state = serve([item(1), item(2)])
  const { input } = show('/inbox')
  await snooze(input, '검사 1')
  // 화면 제목이 아닌 곳에서 들어와야 제목으로 보내는 대신 돌아온 것이 드러난다.
  const before = await row('검사 2')
  before.focus()
  state.answer = 500
  await pressUndo(input)
  expect(await screen.findByText('되돌리지 못했습니다. 다시 시도하세요.')).toBeVisible()
  await waitFor(() => expect(undoButtons()[0]).toHaveFocus())

  closeToast().focus()
  await input.keyboard('{Enter}')
  expect(before).toHaveFocus()
  await waitFor(() => expect(undoButtons()).toHaveLength(0))
})

test('되돌리기의 답을 기다리는 동안 닫아도 요청이 실패하면 다시 알린다', async () => {
  serve([item(1)])
  const { input } = show('/inbox')
  await snooze(input, '검사 1')
  const held = holdResponse()
  server.use(
    http.patch(endpoint(`/projects/${project.id}/inbox/:itemId`), async () => {
      await held.pending
      return HttpResponse.json({ code: 'UNAVAILABLE' }, { status: 500 })
    }),
  )
  await pressUndo(input)
  await input.click(closeToast())
  await waitFor(() => expect(undoButtons()).toHaveLength(0))

  held.release()
  expect(await screen.findByText('되돌리지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(undoButtons()).toHaveLength(1)
})

test('프로젝트를 바꾸면 앞 프로젝트의 되돌리기를 남기지 않는다', async () => {
  serveTwoProjects([item(1), item(2)], [item(3)])
  const { input } = show('/inbox')
  await snooze(input, '검사 1')
  await snooze(input, '검사 2')
  await switchToProjectB(input)
  await row('검사 3')
  await waitFor(() => expect(undoButtons()).toHaveLength(0))
})

test.each([
  ['FORBIDDEN', 403, '접근 권한이 없습니다.'],
  ['NOT_FOUND', 404, '프로젝트 또는 회차를 찾을 수 없습니다.'],
] as const)('변경과 다시 읽기가 %s면 접근 차단만 보이고 항목과 건수를 지운다', async (code, status, title) => {
  serve([item(1)])
  const { input } = show('/inbox')
  await input.click(await row('검사 1'))
  const refuse = () => HttpResponse.json({ code }, { status })
  server.use(
    http.get(endpoint(`/projects/${project.id}/inbox`), refuse),
    http.patch(endpoint(`/projects/${project.id}/inbox/:itemId`), refuse),
  )
  await input.click(await screen.findByRole('button', { name: '미루기' }))
  expect(await screen.findByText(title)).toBeVisible()
  // 토스트는 조금 뒤에 그려진다.
  await act(() => new Promise((resolve) => setTimeout(resolve, 100)))
  expect(screen.queryByText(/검사 1/)).not.toBeInTheDocument()
  expect(badge()).not.toBeInTheDocument()
  expect(screen.queryByText('미루지 못했습니다. 다시 시도하세요.')).not.toBeInTheDocument()
  expect(screen.queryByText('더 이상 볼 수 없는 항목입니다.')).not.toBeInTheDocument()
})

/** `/me`를 다시 읽은 횟수를 센다. */
function countSessionReads(expired = false) {
  const reads = { count: 0 }
  server.use(
    http.get(endpoint('/me'), () => {
      reads.count += 1
      return expired ? HttpResponse.json({ code: 'SESSION_EXPIRED' }, { status: 401 }) : HttpResponse.json(user)
    }),
  )
  return reads
}
const loginLost = '이 계정으로 다시 로그인한 뒤 시도하세요.'

test.each([
  ['SESSION_EXPIRED', 401],
  ['WRONG_OWNER', 403],
] as const)('변경이 %s로 거절되면 세션을 다시 읽는다', async (code, status) => {
  serve([item(1)])
  const { input } = show('/inbox')
  await input.click(await row('검사 1'))
  const reads = countSessionReads(code === 'SESSION_EXPIRED')
  server.use(
    http.patch(endpoint(`/projects/${project.id}/inbox/:itemId`), () => HttpResponse.json({ code }, { status })),
  )
  await input.click(await screen.findByRole('button', { name: '미루기' }))
  // 세션이 끝났으면 안내를 둔 화면 대신 로그인 화면이 보인다.
  if (code === 'SESSION_EXPIRED') expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  else expect(await screen.findByText(loginLost)).toBeVisible()
  await waitFor(() => expect(reads.count).toBeGreaterThan(0))
})

/** 변경을 FORBIDDEN으로 거절하고, 그 뒤 `/me`를 다시 읽으면 `me`로 답한다. */
async function refuseChange(me: () => Response | Promise<Response>) {
  const state = serve([item(1)])
  const { input } = show('/inbox')
  await input.click(await row('검사 1'))
  const sent = { count: 0 }
  server.use(
    http.patch(endpoint(`/projects/${project.id}/inbox/:itemId`), () => {
      sent.count += 1
      server.use(http.get(endpoint('/me'), me))
      return HttpResponse.json({ code: 'FORBIDDEN' }, { status: 403 })
    }),
  )
  return { state, input, sent, button: await screen.findByRole('button', { name: '미루기' }) }
}

test('변경이 FORBIDDEN이고 계정이 그대로면 로그인 안내 없이 받은 일을 다시 읽어 접근 차단을 보인다', async () => {
  const { input, button } = await refuseChange(() => {
    server.use(
      http.get(endpoint(`/projects/${project.id}/inbox`), () =>
        HttpResponse.json({ code: 'FORBIDDEN' }, { status: 403 }),
      ),
    )
    return HttpResponse.json(user)
  })
  await input.click(button)
  expect(await screen.findByText('접근 권한이 없습니다.')).toBeVisible()
  expect(screen.queryByText(loginLost)).not.toBeInTheDocument()
})

test('변경이 FORBIDDEN이고 다른 탭에서 계정이 바뀌었으면 로그인 화면을 보인다', async () => {
  const { input, button } = await refuseChange(() => HttpResponse.json({ ...user, id: projectB.id }))
  await input.click(button)
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
})

test('변경이 FORBIDDEN이면 세션을 읽는 동안 다시 보내지 않고, 읽지 못하면 일반 실패를 알린다', async () => {
  const held = holdResponse()
  const { input, sent, button } = await refuseChange(async () => {
    await held.pending
    return HttpResponse.error()
  })
  await input.click(button)
  await waitFor(() => expect(sent.count).toBe(1))
  await input.click(button)
  held.release()
  expect(await screen.findByText('미루지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(screen.queryByText(loginLost)).not.toBeInTheDocument()
  expect(sent.count).toBe(1)
})

test('탭의 계정이 바뀌었으면 변경을 보내지 않고 세션을 다시 읽는다', async () => {
  const state = serve([item(1)])
  const { input } = show('/inbox')
  await input.click(await row('검사 1'))
  const button = await screen.findByRole('button', { name: '미루기' })
  const reads = countSessionReads()
  sessionStorage.setItem('qarness-web:tab-user', projectB.id)
  await input.click(button)
  expect(await screen.findByText(loginLost)).toBeVisible()
  await waitFor(() => expect(reads.count).toBe(1))
  expect(state.changes).toEqual([])
})

test('탭의 계정이 바뀌었으면 읽음 표시를 보내지 않는다', async () => {
  const state = serve([item(1, { unread: true })])
  const { input } = show('/inbox')
  const first = await row('검사 1')
  const reads = countSessionReads()
  sessionStorage.setItem('qarness-web:tab-user', projectB.id)
  await input.click(first)
  await waitFor(() => expect(reads.count).toBe(1))
  expect(state.items[0]!.unread).toBe(true)
})

test('덮인 목록의 행이 초점을 받지 못하면 「더 보기」 뒤의 초점은 상세 제목이다', async () => {
  serve(Array.from({ length: 51 }, (_, n) => item(n + 1)))
  // jsdom은 배치를 하지 않아, 상세에 덮인 행이 초점을 받지 않는 것을 흉내 낸다.
  const covered = vi.spyOn(HTMLAnchorElement.prototype, 'focus').mockReturnValue()
  onTestFinished(() => covered.mockRestore())
  const { input } = show(`/inbox?item=${item(51).itemId}`)
  await input.click(await screen.findByRole('button', { name: '더 보기' }))
  await waitFor(async () => expect(await detailTitle('실행이 중단됐습니다')).toHaveFocus())
})

test.each(sessions)('받은 일 읽음 표시가 거절되면 세션을 확인한다 · %s', async (session) => {
  const entry = item(1, { unread: true })
  serve([entry])
  const { deny, check } = forbidWrite(server, user, session)
  server.use(http.patch(endpoint('/projects/' + project.id + '/inbox/' + entry.itemId), deny))
  const { input } = show('/inbox')
  await input.click(await row('검사 1'))
  await check('미루기')
  if (session !== '다른 계정' && session !== '암호 변경 전용')
    expect(await row('검사 1')).toHaveAccessibleName(/읽지 않음/)
})
