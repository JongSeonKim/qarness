import '@testing-library/jest-dom/vitest'

import { onlineManager } from '@tanstack/react-query'
import { act, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { toast } from 'sonner'
import { afterEach, beforeEach, expect, onTestFinished, test, vi } from 'vitest'

import type {
  Batch,
  BatchResult,
  CurrentUser,
  EnvironmentView,
  ExecutionView,
  LoginResult,
  RoundCreated,
  RoundOptions,
  RoundView,
  SavedProfile,
} from '@/api/schema.gen'
import { endpoint, project, setupCatalogServer, show, user } from '@/test/catalog-page'
import { clickTwiceBeforeRender } from '@/test/click-twice-before-render'
import { refusal } from '@/test/contract-error'
import { connectedEnvironment } from '@/test/environment'
import { returnToTab, roundChanged, streamPosition, streams } from '@/test/event-source'
import { forbidWrite, sessions } from '@/test/forbidden-write'
import { holdRequest } from '@/test/hold-response'
import { builtinProfile, chooseTableView, runAttempt as attempt, runDetail, runRound, runTc } from '@/test/runs'

const server = setupCatalogServer()
beforeEach(chooseTableView)
const path = endpoint('/projects/' + project.id)
const runs = endpoint(`/rounds/${project.id}/runs`)
const myProfile = endpoint(`/rounds/${project.id}/my-profiles/tc`)

afterEach(() => {
  toast.dismiss()
  act(() => onlineManager.setOnline(true))
})

const custom: SavedProfile = {
  profileId: 'aaaaaaaa-0000-4000-8000-000000000002',
  kind: 'custom',
  revision: 3,
  value: { name: '빠른 확인', provider: 'codex', model: 'gpt-mini', reasoningEffort: 'low', memo: '' },
  tcExecution: { state: 'ready', reason: null },
}
// 화면이 저장된 이름 대신 「TC 실행 기본」으로 고정해 보이는지 구분하려고 다른 이름을 둔다.
const builtin: SavedProfile = { ...builtinProfile, value: { ...builtinProfile.value, name: '기본' } }
const environment = (profiles: SavedProfile[] = [builtin, custom]): EnvironmentView => ({
  ...connectedEnvironment,
  profiles,
})

const first = { ...runTc, attempts: [] }
const second = { tcId: 'cccccccc-0000-4000-8000-000000000002', tcKey: 'QA-002', name: '로그아웃', attempts: [] }
const round: RoundView = runRound({
  tcCount: 2,
  cases: [first, second],
})

/** 서버가 지금 답하는 회차와 실행 환경이다. 시험이 바꿔 가며 쓴다. */
function serve(state: { row?: RoundView; view?: EnvironmentView; canWrite?: boolean } = {}) {
  const current = { row: round, view: environment(), canWrite: true, ...state }
  server.use(
    http.get('*/api/v1/console/me/daemon', () => HttpResponse.json(current.view)),
    http.get(path + '/execution-view', ({ request }) =>
      HttpResponse.json<ExecutionView>({
        ...streamPosition,
        canWriteRounds: current.canWrite,
        screen: new URL(request.url).searchParams.get('screen') === 'S6' ? 'S6' : 'S4',
        rounds: [current.row],
      }),
    ),
  )
  return current
}

function accept(body: Batch): BatchResult {
  return {
    items: body.items.map((entry) => ({
      tcId: entry.tcId,
      itemKey: entry.itemKey,
      state: 'accepted',
      runId: entry.itemKey,
      attemptNo: entry.expectedAttemptNo + 1,
    })),
  }
}

/** 보낸 접수 요청을 모은다. `answer`가 없으면 모두 받는다. */
function receive(answer: (body: Batch, index: number) => Response | Promise<Response> = (body) => json(accept(body))) {
  const sent: { key: string | null; body: Batch }[] = []
  server.use(
    http.post(runs, async ({ request }) => {
      const body = (await request.json()) as Batch
      sent.push({ key: request.headers.get('Idempotency-Key'), body })
      return answer(body, sent.length - 1)
    }),
  )
  return sent
}
const json = (result: BatchResult) => HttpResponse.json(result)

async function openRound() {
  const page = show('/rounds/12?project=QA')
  await screen.findByRole('checkbox', { name: 'QA-001 로그인 검사' })
  return page
}

async function openRunDialog(page: ReturnType<typeof show>, ...names: string[]) {
  for (const name of names) await page.input.click(screen.getByRole('checkbox', { name }))
  const button = screen.getByRole('button', { name: '실행' })
  await waitFor(() => expect(button).toBeEnabled())
  await page.input.click(button)
  const dialog = await screen.findByRole('dialog', { name: '선택한 TC 실행' })
  await within(dialog).findByRole('table')
  return dialog
}

const profileField = () => screen.getByRole('combobox', { name: '내 회차 프로필' })

async function choose(page: ReturnType<typeof show>, name: RegExp) {
  await waitFor(() => expect(profileField()).toBeEnabled())
  await page.input.click(profileField())
  await page.input.click(await screen.findByRole('option', { name }))
}

test('프로필을 고르면 저장하는 동안 고른 값을 두고, 실패하면 이전 값으로 되돌린다', async () => {
  const hold = holdRequest()
  serve()
  server.use(
    http.put(myProfile, async () => {
      await hold.waitForRelease()
      return refusal('PROFILE_UNAVAILABLE', 409)
    }),
  )
  const page = await openRound()
  await choose(page, /빠른 확인/)
  await hold.started
  expect(profileField()).toHaveTextContent('빠른 확인')
  expect(profileField()).toBeDisabled()
  hold.release()
  expect(await screen.findByText(/저장하지 못해 이전 프로필로 되돌렸습니다/)).toBeVisible()
  expect(profileField()).toHaveTextContent('TC 실행 기본')
  expect(profileField()).toHaveFocus()
})

test('저장하는 동안 옮긴 초점은 저장이 끝나도 가져오지 않는다', async () => {
  const hold = holdRequest()
  const state = serve()
  server.use(
    http.put(myProfile, async () => {
      await hold.waitForRelease()
      state.row = { ...round, myProfiles: { tc: custom.profileId, review: null } }
      return HttpResponse.json({ roundId: project.id, role: 'tc', profileId: custom.profileId })
    }),
  )
  const page = await openRound()
  await choose(page, /빠른 확인/)
  await hold.started
  const box = screen.getByRole('checkbox', { name: 'QA-002 로그아웃' })
  await page.input.click(box)
  hold.release()
  expect(await screen.findByText('저장했습니다. 다음 실행부터 적용됩니다.')).toBeVisible()
  expect(box).toHaveFocus()
  expect(profileField()).toHaveTextContent('빠른 확인')
})

test.each([
  ['회차가 확정되면', { row: { ...round, phase: 'finalized' as const } }],
  ['쓰기 권한이 없어지면', { canWrite: false }],
])('열어 둔 화면에서 %s 프로필 칸이 사라진다', async (_, change) => {
  const state = serve()
  await openRound()
  expect(profileField()).toBeVisible()
  Object.assign(state, change)
  roundChanged(project.id, round.roundId)
  await waitFor(() => expect(screen.queryByRole('combobox', { name: '내 회차 프로필' })).not.toBeInTheDocument())
})

test('확인 창에서 본 프로필이 바뀌었으면 새 값을 보이고 다시 눌러야 새 키로 보낸다', async () => {
  const state = serve()
  const sent = receive((body, index) => {
    if (index) return json(accept(body))
    state.view = environment([{ ...builtin, revision: 2, value: { ...builtin.value, model: 'sonnet' } }])
    return refusal('PROFILE_CHANGED', 409)
  })
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사')
  expect(within(dialog).queryByText(/^프로필 · /)).not.toBeInTheDocument()
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  expect(await within(dialog).findByText(/아직 실행하지 않았습니다/)).toBeVisible()
  expect(within(dialog).getByText(/프로필 · .*sonnet/)).toBeVisible()
  expect(sent).toHaveLength(1)
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(sent.map((request) => request.body.expectedProfiles.tc?.revision)).toEqual([1, 2])
  expect(sent[1]!.key).not.toBe(sent[0]!.key)
})

test('접수 결과를 모르면 같은 키와 본문으로만 다시 확인한다', async () => {
  serve()
  const sent = receive((body, index) => (index ? json(accept(body)) : HttpResponse.error()))
  server.use(http.get(endpoint('/me/requests/:key'), () => refusal('NOT_FOUND', 404)))
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사')
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  expect(await screen.findByText('요청 결과를 확인하는 중입니다.')).toBeVisible()
  expect(screen.getByRole('button', { name: '실행' })).toBeDisabled()
  await page.input.click(screen.getByRole('button', { name: '결과 다시 확인' }))
  expect(await screen.findByText('실행 1건을 대기열에 추가했습니다.')).toBeVisible()
  expect(sent).toHaveLength(2)
  expect(sent[1]).toEqual(sent[0])
})

test('접수 결과를 모르는 동안 서버 연결이 끊기면 「결과 다시 확인」은 보내지 않고 끊김 안내로 초점을 옮긴다', async () => {
  serve()
  const sent = receive(() => HttpResponse.error())
  server.use(http.get(endpoint('/me/requests/:key'), () => refusal('NOT_FOUND', 404)))
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사')
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  const recheck = await screen.findByRole('button', { name: '결과 다시 확인' })

  act(() => onlineManager.setOnline(false))
  await waitFor(() => expect(recheck).toHaveAttribute('aria-disabled', 'true'))
  expect(recheck).toHaveAccessibleDescription(/^서버 연결 끊김/)
  await page.input.click(recheck)
  expect(screen.getByText(/^서버 연결 끊김/)).toHaveFocus()
  expect(sent).toHaveLength(1)
})

test('일부만 접수하면 추가하지 못한 TC만 선택해 두고 사유를 남긴다', async () => {
  const state = serve()
  receive((body) => {
    const [taken, left] = accept(body).items
    // 거절한 TC에는 다른 곳에서 만든 시도가 있다.
    const other = attempt({ runId: project.id, requesterId: project.id, requesterName: 'other@example.org' })
    state.row = { ...round, cases: round.cases!.map((tc) => ({ ...tc, attempts: [other] })) }
    return json({
      items: [
        taken!,
        {
          tcId: left!.tcId,
          itemKey: left!.itemKey,
          state: 'rejected',
          error: { code: 'ATTEMPT_CHANGED', reason: 'ATTEMPT_CHANGED', retryable: false },
        },
      ],
    })
  })
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사', 'QA-002 로그아웃')
  await page.input.click(within(dialog).getByRole('button', { name: '2개 실행' }))
  expect(await screen.findByText('실행 1건을 대기열에 추가했습니다. 1건은 추가하지 못했습니다.')).toBeVisible()
  expect(screen.getByRole('checkbox', { name: 'QA-001 로그인 검사' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'QA-002 로그아웃' })).toBeChecked()
  await waitFor(() => expect(screen.getByRole('button', { name: '실행' })).toBeDisabled())
  // 초점은 새로 대기열에 들어간 TC의 이름으로 간다.
  await waitFor(() => expect(screen.getByRole('link', { name: 'QA-001 로그인 검사' })).toHaveFocus())
})

test('고른 프로필을 쓸 수 있으면 기본 프로필이 막혀 있어도 실행한다', async () => {
  serve({
    row: { ...round, myProfiles: { tc: custom.profileId, review: null } },
    view: {
      ...environment([{ ...builtin, tcExecution: { state: 'blocked', reason: 'login_required' } }, custom]),
      tcExecution: { state: 'blocked', reason: 'login_required' },
    },
  })
  const sent = receive()
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사')
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]!.body.expectedProfiles.tc).toEqual({ profileId: custom.profileId, revision: 3 })
})

const options: RoundOptions = {
  categories: [],
  canWriteRounds: true,
  accountTargets: [],
  assigneeCandidates: round.assignees,
  cases: [{ tcId: first.tcId, tcKey: first.tcKey, name: first.name, categoryIds: [] }],
  defaultsRevision: 1,
  sutUrls: { web: 'https://example.org' },
}
const created: RoundCreated = {
  roundNo: 12,
  roundId: project.id,
  assignees: round.assignees,
  assigneeVersion: 1,
  myProfiles: { tc: null, review: null },
}

test('회차를 만들고 실행하는 창에서 떠나기를 취소하면 초안을 유지하고 실행 버튼에 초점을 둔다', async () => {
  serve()
  server.use(http.get(path + '/round-options', () => HttpResponse.json(options)))
  const { input, router } = show('/rounds/new?project=QA')
  const version = await screen.findByRole('textbox', { name: 'SUT 버전' })
  await input.type(version, 'v1')
  const tc = screen.getByRole('checkbox', { name: /QA-001/ })
  await input.click(tc)
  const run = screen.getByRole('button', { name: '만들고 실행 (1)' })
  await waitFor(() => expect(run).toHaveAttribute('aria-disabled', 'false'))
  await input.click(run)
  const confirm = await screen.findByRole('dialog', { name: '회차를 만들고 실행할까요?' })

  act(() => {
    void router.navigate({ to: '/rounds' })
  })
  const stay = await screen.findByRole('button', { name: '머무르기' })
  expect(confirm).not.toBeInTheDocument()
  await input.click(stay)
  await waitFor(() => expect(run).toHaveFocus())
  expect(version).toHaveValue('v1')
  expect(tc).toBeChecked()
})

test.each(['접수가 거절되면', '탭 복귀 중에 회차가 만들어지면'])(
  '만들고 실행에서 %s 회차를 다시 만들지 않고 상세에서 알린다',
  async (when) => {
    const returning = when === '탭 복귀 중에 회차가 만들어지면'
    const creating = holdRequest()
    let creations = 0
    serve()
    server.use(
      http.get(path + '/round-options', () => HttpResponse.json(options)),
      http.post(path + '/rounds', async () => {
        await creating.waitForRelease()
        creations += 1
        return HttpResponse.json(created, { status: 201 })
      }),
    )
    const sent = receive(() => refusal('PROFILE_CHANGED', 409))
    const page = show('/rounds/new?project=QA')
    await page.input.type(await screen.findByRole('textbox', { name: 'SUT 버전' }), 'v1')
    await page.input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
    const run = screen.getByRole('button', { name: '만들고 실행 (1)' })
    await waitFor(() => expect(run).toHaveAttribute('aria-disabled', 'false'))
    await page.input.click(run)
    const dialog = await screen.findByRole('dialog', { name: '회차를 만들고 실행할까요?' })
    await within(dialog).findByRole('table')
    expect(within(dialog).queryByText(/^프로필 · /)).not.toBeInTheDocument()
    await page.input.click(within(dialog).getByRole('button', { name: '만들고 실행' }))
    await creating.started
    if (returning) {
      streams.autoOpen = false
      returnToTab()
    }
    creating.release()
    const message = returning
      ? '실행하지 못했습니다. 다시 시도하세요.'
      : '그사이 프로필이나 모델이 바뀌었습니다. 확인하고 다시 실행하세요.'
    expect(await screen.findByText(message)).toBeVisible()
    expect(page.router.state.location.pathname).toBe('/rounds/12')
    expect(screen.getByRole('checkbox', { name: 'QA-001 로그인 검사' })).toBeChecked()
    expect(creations).toBe(1)
    expect(sent).toHaveLength(returning ? 0 : 1)
  },
)

test.each(['덮은 동안', '권한을 확인하는 동안'])(
  '만들고 실행하다 만료되고 %s 회차가 만들어지면 실행을 보내지 않고 상세에서 알린다',
  async (when) => {
    let signedIn = true
    const creating = holdRequest()
    const access = holdRequest()
    serve()
    server.use(
      http.get(path + '/round-options', () => HttpResponse.json(options)),
      http.post(path + '/rounds', async () => {
        await creating.waitForRelease()
        return HttpResponse.json(created, { status: 201 })
      }),
      http.get(endpoint('/me'), () => (signedIn ? undefined : refusal('SESSION_EXPIRED', 401))),
      http.get(endpoint('/projects'), () => (signedIn ? undefined : refusal('SESSION_EXPIRED', 401))),
      http.post(endpoint('/login'), () => {
        signedIn = true
        return HttpResponse.json<LoginResult>({ userId: user.id, mustChangePassword: false })
      }),
    )
    const sent = receive()
    const page = show('/rounds/new?project=QA')
    await page.input.type(await screen.findByRole('textbox', { name: 'SUT 버전' }), 'v1')
    await page.input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
    const run = screen.getByRole('button', { name: '만들고 실행 (1)' })
    await waitFor(() => expect(run).toHaveAttribute('aria-disabled', 'false'))
    await page.input.click(run)
    const dialog = await screen.findByRole('dialog', { name: '회차를 만들고 실행할까요?' })
    await within(dialog).findByRole('table')
    await page.input.click(within(dialog).getByRole('button', { name: '만들고 실행' }))
    await creating.started
    signedIn = false
    act(() => void page.queryClient.refetchQueries({ queryKey: ['projects'] }))
    const relogin = await screen.findByRole('dialog', { name: '로그인 세션이 만료되었습니다' })
    const finish = () =>
      act(async () => {
        creating.release()
        await new Promise((resolve) => setTimeout(resolve, 30))
      })
    if (when === '덮은 동안') await finish()
    server.use(
      http.get(endpoint('/projects'), async () => {
        await access.waitForRelease()
        return undefined
      }),
    )
    await page.input.type(within(relogin).getByLabelText('암호'), 'right-password')
    await page.input.click(within(relogin).getByRole('button', { name: '로그인' }))
    await access.started
    if (when === '권한을 확인하는 동안') await finish()
    expect(relogin).toBeVisible()
    access.release()
    await waitFor(() => expect(relogin).not.toBeInTheDocument())
    expect(await screen.findByText('실행하지 못했습니다. 다시 시도하세요.')).toBeVisible()
    expect(page.router.state.location.pathname).toBe('/rounds/12')
    expect(screen.getByRole('checkbox', { name: 'QA-001 로그인 검사' })).toBeChecked()
    expect(sent).toHaveLength(0)
  },
)

test('만들고 실행에서 다시 읽기에 실패한 뒤 바뀐 프로필을 읽으면 알리고 다시 눌러야 만든다', async () => {
  let creations = 0
  const state = serve()
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(options)),
    http.post(path + '/rounds', () => {
      creations += 1
      return HttpResponse.json(created, { status: 201 })
    }),
  )
  receive()
  const page = show('/rounds/new?project=QA')
  await page.input.type(await screen.findByRole('textbox', { name: 'SUT 버전' }), 'v1')
  await page.input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
  const run = screen.getByRole('button', { name: '만들고 실행 (1)' })
  await waitFor(() => expect(run).toHaveAttribute('aria-disabled', 'false'))
  await page.input.click(run)
  const dialog = await screen.findByRole('dialog', { name: '회차를 만들고 실행할까요?' })
  await within(dialog).findByRole('table')
  state.view = environment([{ ...builtin, revision: 2, value: { ...builtin.value, model: 'sonnet' } }])
  server.use(http.get('*/api/v1/console/me/daemon', () => refusal('INTERNAL', 500), { once: true }))
  const confirm = within(dialog).getByRole('button', { name: '만들고 실행' })
  await page.input.click(confirm)
  const failure = await within(dialog).findByText(/최신 정보를 불러오지 못했습니다/)
  await page.input.click(within(failure).getByRole('button', { name: '다시 시도' }))
  expect(await within(dialog).findByText(/아직 회차를 만들지 않았습니다/)).toBeVisible()
  expect(within(dialog).getByText(/프로필 · .*sonnet/)).toBeVisible()
  expect(creations).toBe(0)
  await page.input.click(confirm)
  await waitFor(() => expect(creations).toBe(1))
})

test('PC 상태 때문에 하나도 받지 않으면 창에 남기고 사유를 한 번만 적는다', async () => {
  const state = serve()
  receive((body) => {
    state.view = { ...environment(), connection: 'offline' }
    return json({
      items: body.items.map(({ tcId, itemKey }) => ({
        tcId,
        itemKey,
        state: 'rejected',
        error: { code: 'NOT_CONNECTED', reason: 'NOT_CONNECTED', retryable: false },
      })),
    })
  })
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사')
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  expect(await within(dialog).findByText('실행 1건을 대기열에 추가하지 못했습니다.')).toBeVisible()
  await waitFor(() => expect(within(dialog).getAllByText(/PC가 오프라인이라/)).toHaveLength(1))
  expect(within(dialog).getByRole('button', { name: '1개 실행' })).toHaveAttribute('aria-disabled', 'true')
})

test('만들고 실행의 생성 결과를 모르면 새 요청으로는 만들지 않는다', async () => {
  const creations: (string | null)[] = []
  serve()
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(options)),
    http.post(path + '/rounds', ({ request }) => {
      creations.push(request.headers.get('Idempotency-Key'))
      return creations.length > 1 ? HttpResponse.json(created, { status: 201 }) : HttpResponse.error()
    }),
  )
  const sent = receive()
  const page = show('/rounds/new?project=QA')
  await page.input.type(await screen.findByRole('textbox', { name: 'SUT 버전' }), 'v1')
  await page.input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
  const run = screen.getByRole('button', { name: '만들고 실행 (1)' })
  await waitFor(() => expect(run).toHaveAttribute('aria-disabled', 'false'))
  await page.input.click(run)
  const dialog = await screen.findByRole('dialog', { name: '회차를 만들고 실행할까요?' })
  await within(dialog).findByRole('table')
  await page.input.click(within(dialog).getByRole('button', { name: '만들고 실행' }))
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  expect(run).toHaveAttribute('aria-disabled', 'true')
  await page.input.click(run)
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  await page.input.click(retry)
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(creations).toHaveLength(2)
  expect(creations[1]).toBe(creations[0])
})

test('프로필이 바뀌었다는 거절 뒤 다시 읽지 못하면 옛 프로필로 실행할 수 없다', async () => {
  const state = serve()
  receive(() => {
    state.view = environment([{ ...builtin, revision: 2, value: { ...builtin.value, model: 'sonnet' } }])
    server.use(http.get(path + '/execution-view', () => refusal('INTERNAL', 500), { once: true }))
    return refusal('PROFILE_CHANGED', 409)
  })
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사')
  const run = within(dialog).getByRole('button', { name: '1개 실행' })
  await page.input.click(run)
  const failure = await within(dialog).findByText(/최신 정보를 불러오지 못했습니다/)
  expect(run).toHaveAttribute('aria-disabled', 'true')
  expect(within(dialog).queryByText(/위 프로필로 실행하려면/)).not.toBeInTheDocument()
  await page.input.click(within(failure).getByRole('button', { name: '다시 시도' }))
  expect(await within(dialog).findByText(/위 프로필로 실행하려면/)).toBeVisible()
  expect(within(dialog).getByText(/프로필 · .*sonnet/)).toBeVisible()
  expect(run).toHaveAttribute('aria-disabled', 'false')
})

test.each([
  ['다른 계정의 세션이면', 403, 'FORBIDDEN'],
  ['로그인이 끝났으면', 401, 'SESSION_EXPIRED'],
])('프로필을 저장할 때 %s 저장 중에 머물지 않고 로그인 화면을 보인다', async (_, status, code) => {
  const other = { ...user, id: '9d1f4f0a-1111-4111-8111-111111111111', email: 'second@example.org' }
  serve()
  server.use(
    http.put(myProfile, () => {
      server.use(
        code === 'FORBIDDEN'
          ? http.get(endpoint('/me'), () => HttpResponse.json<CurrentUser>(other))
          : http.get(endpoint('/me'), () => refusal(code, status)),
      )
      return refusal(code, status)
    }),
  )
  const page = await openRound()
  await choose(page, /빠른 확인/)
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
})

const sameAccount = () => HttpResponse.json<CurrentUser>(user)
const unreadable = () => HttpResponse.error()

test.each([
  ['계정이 그대로면', sameAccount, '회차를 변경할 권한이 없습니다.'],
  ['세션을 다시 읽지 못하면', unreadable, '다시 시도하세요.'],
])('실행 확인 창의 요청이 FORBIDDEN이고 %s 그에 맞게 안내한다', async (_, me, message) => {
  serve()
  receive(() => {
    server.use(http.get(endpoint('/me'), me))
    return refusal('FORBIDDEN', 403)
  })
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사')
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  expect(await screen.findByText(message)).toBeVisible()
})

test.each([
  ['계정이 그대로면', sameAccount, '실행하지 않았습니다. 회차를 변경할 권한이 없습니다.'],
  ['세션을 다시 읽지 못하면', unreadable, '실행하지 못했습니다. 다시 시도하세요.'],
])('회차를 만들며 보낸 실행 요청이 FORBIDDEN이고 %s 그에 맞게 안내한다', async (_, me, message) => {
  serve()
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(options)),
    http.post(path + '/rounds', () => HttpResponse.json(created, { status: 201 })),
  )
  receive(() => {
    server.use(http.get(endpoint('/me'), me))
    return refusal('FORBIDDEN', 403)
  })
  const page = show('/rounds/new?project=QA')
  await page.input.type(await screen.findByRole('textbox', { name: 'SUT 버전' }), 'v1')
  await page.input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
  const run = screen.getByRole('button', { name: '만들고 실행 (1)' })
  await waitFor(() => expect(run).toHaveAttribute('aria-disabled', 'false'))
  await page.input.click(run)
  const dialog = await screen.findByRole('dialog', { name: '회차를 만들고 실행할까요?' })
  await within(dialog).findByRole('table')
  await page.input.click(within(dialog).getByRole('button', { name: '만들고 실행' }))
  expect(await screen.findByText(message)).toBeVisible()
})

/**
 * 지금부터 실행 요청이 하는 회차 다시 읽기와 실행 상태 쓰기를 모은다.
 * 화면이 내려가기 전에 열린 조회가 스스로 다시 읽으므로 보낸 요청으로는 가리지 않는다.
 */
function watchRunWork(client: ReturnType<typeof show>['queryClient']) {
  const done: string[] = []
  const invalidate = client.invalidateQueries.bind(client)
  const spy = vi.spyOn(client, 'invalidateQueries').mockImplementation((filters, options) => {
    if (String(filters?.queryKey).startsWith('rounds,')) done.push('회차 다시 읽기')
    return invalidate(filters, options)
  })
  const stop = client.getQueryCache().subscribe((event) => {
    if (event.type !== 'updated' || event.action.type !== 'success') return
    if (String(event.query.queryKey).startsWith('run-request,')) done.push('실행 상태 쓰기')
  })
  onTestFinished(() => {
    spy.mockRestore()
    stop()
  })
  return done
}

/** 다음 실행 요청을 FORBIDDEN으로 거절하고, 그 뒤 `/me`는 `me`로 답한다. */
function forbid(me: () => Response) {
  server.use(http.get(endpoint('/me'), me))
  return refusal('FORBIDDEN', 403)
}
const otherAccount = () => HttpResponse.json<CurrentUser>({ ...user, id: second.tcId })

/** 처음 요청의 답을 잃어 결과를 모르는 상태에서 「결과 다시 확인」이 FORBIDDEN을 받게 한다. */
async function resendForbidden(me: () => Response) {
  serve()
  let done: string[] = []
  receive((_, index) => {
    if (!index) return HttpResponse.error()
    done = watchRunWork(page.queryClient)
    return forbid(me)
  })
  let asked = 0
  server.use(
    http.get(endpoint('/me/requests/:key'), () => {
      asked += 1
      return refusal('NOT_FOUND', 404)
    }),
  )
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사')
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  await page.input.click(await screen.findByRole('button', { name: '결과 다시 확인' }))
  return { page, done: () => done, asked: () => asked }
}

test.each([
  ['계정이 그대로면', sameAccount],
  ['세션을 다시 읽지 못하면', unreadable],
])('결과 다시 확인이 FORBIDDEN이고 %s 처음 요청의 결과를 모르는 채로 둔다', async (_, me) => {
  const { asked } = await resendForbidden(me)
  await waitFor(() => expect(asked()).toBe(2))
  expect(await screen.findByRole('button', { name: '결과 다시 확인' })).toBeVisible()
  expect(screen.getByText('요청 결과를 확인하는 중입니다.')).toBeVisible()
  expect(screen.queryByText(/회차를 변경할 권한이 없습니다/)).not.toBeInTheDocument()
})

/** 로그인 화면으로 바뀌고, 그 뒤 실행 요청이 읽거나 적은 것이 없는지 본다. */
async function expectLeft(page: ReturnType<typeof show>, done: () => string[]) {
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  await act(() => new Promise((resolve) => setTimeout(resolve, 100)))
  expect(done()).toEqual([])
  expect(page.queryClient.getQueriesData({ queryKey: ['run-request'] })).toEqual([])
}

test('결과 다시 확인이 FORBIDDEN이고 계정이 바뀌었으면 잇지 않고, 다시 로그인하면 실행할 수 있다', async () => {
  const { page, done, asked } = await resendForbidden(otherAccount)
  await expectLeft(page, done)
  expect(asked()).toBe(1)

  server.use(
    http.post(endpoint('/login'), () => {
      server.use(http.get(endpoint('/me'), sameAccount))
      return HttpResponse.json<LoginResult>({ userId: user.id, mustChangePassword: false })
    }),
  )
  await page.input.type(screen.getByLabelText('이메일'), user.email)
  await page.input.type(screen.getByLabelText('암호', { exact: true }), 'fixture-password')
  await page.input.click(screen.getByRole('button', { name: '로그인' }))
  await page.input.click(await screen.findByRole('checkbox', { name: 'QA-001 로그인 검사' }))
  await waitFor(() => expect(screen.getByRole('button', { name: '실행' })).toBeEnabled())
  expect(screen.queryByText('요청 결과를 확인하는 중입니다.')).not.toBeInTheDocument()
})

test('실행 확인 창의 요청이 FORBIDDEN이고 계정이 바뀌었으면 잇지 않는다', async () => {
  serve()
  let done: string[] = []
  receive(() => {
    done = watchRunWork(page.queryClient)
    return forbid(otherAccount)
  })
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사')
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  await expectLeft(page, () => done)
})

test('회차를 만들며 보낸 실행 요청이 FORBIDDEN이고 계정이 바뀌었으면 잇지 않는다', async () => {
  serve()
  server.use(
    http.get(path + '/round-options', () => HttpResponse.json(options)),
    http.post(path + '/rounds', () => HttpResponse.json(created, { status: 201 })),
  )
  let done: string[] = []
  receive(() => {
    done = watchRunWork(page.queryClient)
    return forbid(otherAccount)
  })
  const page = show('/rounds/new?project=QA')
  await page.input.type(await screen.findByRole('textbox', { name: 'SUT 버전' }), 'v1')
  await page.input.click(screen.getByRole('checkbox', { name: /QA-001/ }))
  const run = screen.getByRole('button', { name: '만들고 실행 (1)' })
  await waitFor(() => expect(run).toHaveAttribute('aria-disabled', 'false'))
  await page.input.click(run)
  const dialog = await screen.findByRole('dialog', { name: '회차를 만들고 실행할까요?' })
  await within(dialog).findByRole('table')
  await page.input.click(within(dialog).getByRole('button', { name: '만들고 실행' }))
  await expectLeft(page, () => done)
})

test('결과 다시 확인을 연달아 눌러도 한 번만 보낸다', async () => {
  const hold = holdRequest()
  serve()
  const sent = receive(async (body, index) => {
    if (!index) return HttpResponse.error()
    await hold.waitForRelease()
    return json(accept(body))
  })
  server.use(http.get(endpoint('/me/requests/:key'), () => refusal('NOT_FOUND', 404)))
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사')
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  clickTwiceBeforeRender(await screen.findByRole('button', { name: '결과 다시 확인' }))
  await hold.started
  hold.release()
  expect(await screen.findByText('실행 1건을 대기열에 추가했습니다.')).toBeVisible()
  expect(sent).toHaveLength(2)
})

test('TC를 고른 채 회차가 확정되면 초점을 목록 제목에 둔다', async () => {
  const state = serve()
  const page = await openRound()
  const box = screen.getByRole('checkbox', { name: 'QA-001 로그인 검사' })
  await page.input.click(box)
  expect(box).toHaveFocus()
  state.row = { ...round, phase: 'finalized' }
  roundChanged(project.id, round.roundId)
  await waitFor(() => expect(screen.getByRole('heading', { name: 'TC 목록' })).toHaveFocus())
})

const busyRound: RoundView = { ...round, cases: [{ ...first, attempts: [attempt()] }, second] }
const selectAll = () => screen.getByRole('checkbox', { name: 'TC 모두 선택' })

test('전체 선택은 실행 중인 TC까지 고르고 풀며, 실행 요청에서는 그 TC를 뺀다', async () => {
  serve({ row: busyRound })
  const sent = receive()
  const page = await openRound()
  const busy = screen.getByRole('checkbox', { name: 'QA-001 로그인 검사' })
  const ready = screen.getByRole('checkbox', { name: 'QA-002 로그아웃' })
  await page.input.click(ready)
  expect(selectAll()).toBePartiallyChecked()
  await page.input.click(selectAll())
  expect(selectAll()).toBeChecked()
  expect(busy).toBeChecked()
  expect(ready).toBeChecked()
  await page.input.click(selectAll())
  expect(screen.queryByText(/개 선택$/)).toBeNull()

  await page.input.click(selectAll())
  const dialog = await openRunDialog(page)
  expect(within(dialog).getByText('제외 · 대기 또는 실행 중')).toBeVisible()
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]!.body.items.map((item) => item.tcId)).toEqual([second.tcId])
})

const third = { tcId: 'cccccccc-0000-4000-8000-000000000003', tcKey: 'QA-003', name: '결제', attempts: [] }
const threeRound: RoundView = runRound({ tcCount: 3, cases: [first, second, third] })
const boxes = () =>
  ['QA-001 로그인 검사', 'QA-002 로그아웃', 'QA-003 결제'].map((name) => screen.getByRole('checkbox', { name }))
const checked = () => boxes().map((box) => box.getAttribute('aria-checked') === 'true')

async function shiftClick(page: ReturnType<typeof show>, box: HTMLElement) {
  await page.input.keyboard('{Shift>}')
  await page.input.click(box)
  await page.input.keyboard('{/Shift}')
}

test('Shift로 누르면 마지막에 누른 TC부터 같은 상태로 바꾸고 초점이 옮겨 간다', async () => {
  serve({ row: threeRound })
  const page = await openRound()
  const [one, , three] = boxes()
  await page.input.click(one!)
  await shiftClick(page, three!)
  expect(checked()).toEqual([true, true, true])
  expect(three).toHaveFocus()
  // 이어서 누른 Space는 방금 누른 TC만 바꾼다.
  await page.input.keyboard(' ')
  expect(checked()).toEqual([true, true, false])
  one!.focus()
  await page.input.keyboard('{Shift>} {/Shift}')
  expect(checked()).toEqual([false, false, false])

  // 표에서 누른 기준은 격자에서도 남는다.
  await page.input.click(screen.getByRole('button', { name: '격자 보기' }))
  const cell = screen.getByRole('button', { name: 'QA-003 결제 · 미실행' })
  cell.focus()
  await page.input.keyboard('{Shift>} {/Shift}')
  expect(checked()).toEqual([true, true, true])
})

test.each([
  ['전체 선택', async (page: ReturnType<typeof show>) => page.input.dblClick(selectAll())],
  [
    '「선택 해제」',
    async (page: ReturnType<typeof show>) => {
      const clear = screen.getByRole('button', { name: '선택 해제' })
      clear.focus()
      await page.input.keyboard('{Enter}')
      expect(screen.getByRole('heading', { level: 1 })).toHaveFocus()
    },
  ],
  [
    '실행 접수',
    async (page: ReturnType<typeof show>) => {
      const dialog = await openRunDialog(page)
      await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
      await waitFor(() => expect(screen.queryByText(/개 선택$/)).toBeNull())
    },
  ],
])('%s 뒤에는 Shift로 눌러도 하나만 바꾼다', async (_, act) => {
  serve({ row: threeRound })
  receive()
  const page = await openRound()
  await page.input.click(boxes()[0]!)
  await act(page)
  await shiftClick(page, boxes()[2]!)
  expect(checked()[1]).toBe(false)
  expect(checked()[2]).toBe(true)
})

test('다시 읽어 TC 순서가 바뀌면 이전 기준으로 범위를 잡지 않는다', async () => {
  const state = serve({ row: threeRound })
  const page = await openRound()
  await page.input.click(boxes()[0]!)
  state.row = { ...threeRound, cases: [second, first, third] }
  roundChanged(project.id, round.roundId)
  await waitFor(() => expect(screen.getAllByRole('checkbox')[1]).toHaveAccessibleName('QA-002 로그아웃'))
  await shiftClick(page, boxes()[2]!)
  expect(checked()).toEqual([true, false, true])
})

test.each([
  ['고른 TC가 모두 대기 중', { row: busyRound }],
  [
    '프로필을 쓸 수 없음',
    {
      view: {
        ...environment([{ ...builtin, tcExecution: { state: 'blocked' as const, reason: 'login_required' as const } }]),
        tcExecution: { state: 'blocked' as const, reason: 'login_required' as const },
      },
    },
  ],
])('%s이면 서버 연결이 끊겨도 「실행」은 그 사유로 막혀 있다', async (_, state) => {
  serve(state)
  const page = await openRound()
  await page.input.click(screen.getByRole('checkbox', { name: 'QA-001 로그인 검사' }))
  const button = screen.getByRole('button', { name: '실행' })
  await waitFor(() => expect(button).toHaveAccessibleDescription(/.+/))
  const reason = document.getElementById(button.getAttribute('aria-describedby')!)!.textContent

  act(() => onlineManager.setOnline(false))
  expect(await screen.findByText(/^서버 연결 끊김/)).toBeVisible()
  expect(button).toBeDisabled()
  expect(button).not.toHaveAttribute('aria-disabled')
  expect(button).toHaveAccessibleDescription(reason)
})

test('접수 안내가 막힘 사유를 말하는 동안 서버 연결이 끊겨도 「실행」은 그 안내를 가리킨 채 막혀 있다', async () => {
  const state = serve()
  receive((body) => {
    const [taken, left] = accept(body).items
    state.view = { ...environment(), connection: 'offline', slots: null }
    const error = { code: 'NOT_CONNECTED', reason: 'NOT_CONNECTED', retryable: false } as const
    return json({ items: [taken!, { tcId: left!.tcId, itemKey: left!.itemKey, state: 'rejected', error }] })
  })
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-001 로그인 검사', 'QA-002 로그아웃')
  await page.input.click(within(dialog).getByRole('button', { name: '2개 실행' }))
  const button = screen.getByRole('button', { name: '실행' })
  await waitFor(() => expect(button).toHaveAttribute('aria-describedby', 'run-notice'))

  act(() => onlineManager.setOnline(false))
  expect(await screen.findByText(/^서버 연결 끊김/)).toBeVisible()
  expect(button).toBeDisabled()
  expect(button).not.toHaveAttribute('aria-disabled')
  expect(button).toHaveAttribute('aria-describedby', 'run-notice')
})

test('「실행」에 초점을 둔 채 서버 연결이 끊기면 초점은 그 버튼에 남는다', async () => {
  serve()
  const page = await openRound()
  await page.input.click(screen.getByRole('checkbox', { name: 'QA-001 로그인 검사' }))
  const button = screen.getByRole('button', { name: '실행' })
  await waitFor(() => expect(button).toBeEnabled())
  act(() => button.focus())

  act(() => onlineManager.setOnline(false))
  await waitFor(() => expect(button).toHaveAttribute('aria-disabled', 'true'))
  expect(button).toHaveFocus()
})

const recordedAs = (verdict: 'PASS' | 'FAIL') => [attempt({ status: 'recorded', verdict })]
/** 회차 순서로 PASS, 대기 중, FAIL, 미실행이다. */
const mixedRound = runRound({
  tcCount: 4,
  cases: [
    { ...first, attempts: recordedAs('PASS') },
    { ...second, attempts: [attempt()] },
    { tcId: 'cccccccc-0000-4000-8000-000000000003', tcKey: 'QA-003', name: '결제', attempts: recordedAs('FAIL') },
    { tcId: 'cccccccc-0000-4000-8000-000000000004', tcKey: 'QA-004', name: '검색', attempts: [] },
  ],
})
const listed = (dialog: HTMLElement) =>
  within(dialog)
    .getAllByRole('row')
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    )

test('「FAIL인 TC만」을 켜면 순서를 둔 채 나머지를 빼고, 접수되면 빠진 TC까지 선택을 모두 푼다', async () => {
  serve({ row: mixedRound })
  const sent = receive()
  const page = await openRound()
  const dialog = await openRunDialog(page, 'TC 모두 선택')
  const all = [
    ['QA-003 결제', '새 시도 #2'],
    ['QA-001 로그인 검사', '새 시도 #2'],
    ['QA-004 검색', '첫 시도 #1'],
    ['QA-002 로그아웃', '제외 · 대기 또는 실행 중'],
  ]
  expect(listed(dialog)).toEqual(all)
  const only = within(dialog).getByRole('switch', { name: 'FAIL인 TC만' })
  expect(only).not.toBeChecked()

  await page.input.click(only)
  expect(listed(dialog)).toEqual([
    all[0],
    ['QA-001 로그인 검사', '제외 · FAIL이 아님'],
    ['QA-004 검색', '제외 · FAIL이 아님'],
    all[3],
  ])
  expect(within(dialog).getByRole('status')).toHaveTextContent('새 시도 1건 · 제외 3건')
  await page.input.click(only)
  expect(listed(dialog)).toEqual(all)

  await page.input.click(only)
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(sent[0]!.body.items.map((item) => item.tcId)).toEqual([mixedRound.cases![2]!.tcId])
  expect(screen.queryByText(/개 선택$/)).toBeNull()
})

test('실행할 수 있는 TC에 FAIL과 아닌 것이 섞이지 않으면 「FAIL인 TC만」이 없다', async () => {
  serve({ row: mixedRound })
  const page = await openRound()
  const dialog = await openRunDialog(page, 'QA-002 로그아웃', 'QA-003 결제')
  expect(within(dialog).queryByRole('switch')).not.toBeInTheDocument()
})

test('창을 다시 읽어도 대상과 시도는 연 때의 값이고, 넣지 못한 TC만 선택해 둔다', async () => {
  const state = serve({ row: mixedRound })
  const sent = receive((body, index) => {
    if (!index) {
      // 그사이 FAIL이던 TC에 새 시도가 생기고 프로필이 바뀌었다.
      state.row = {
        ...mixedRound,
        cases: mixedRound.cases!.map((tc) =>
          tc.tcKey === 'QA-003' ? { ...tc, attempts: [...tc.attempts, attempt({ attemptNo: 2 })] } : tc,
        ),
      }
      state.view = environment([{ ...builtin, revision: 2 }])
      return refusal('PROFILE_CHANGED', 409)
    }
    const [item] = body.items
    const error = { code: 'ATTEMPT_CHANGED', reason: 'ATTEMPT_CHANGED', retryable: false } as const
    return json({ items: [{ tcId: item!.tcId, itemKey: item!.itemKey, state: 'rejected', error }] })
  })
  const page = await openRound()
  const dialog = await openRunDialog(page, 'TC 모두 선택')
  await page.input.click(within(dialog).getByRole('switch', { name: 'FAIL인 TC만' }))
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  await within(dialog).findByText(/아직 실행하지 않았습니다/)
  expect(listed(dialog)[0]).toEqual(['QA-003 결제', '새 시도 #2'])
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))

  expect(await screen.findByText('실행 1건을 대기열에 추가하지 못했습니다.')).toBeVisible()
  expect(sent[1]!.body.items.map((item) => item.expectedAttemptNo)).toEqual([1])
  expect(screen.getByRole('checkbox', { name: 'QA-003 결제' })).toBeChecked()
  expect(screen.getByText('1개 선택')).toBeVisible()
})

test('모두 거절되어 선택이 풀려도 이전 기준으로 범위를 잡지 않는다', async () => {
  serve({ row: mixedRound })
  receive((body) => {
    const [item] = body.items
    const error = { code: 'ATTEMPT_CHANGED', reason: 'ATTEMPT_CHANGED', retryable: false } as const
    return json({ items: [{ tcId: item!.tcId, itemKey: item!.itemKey, state: 'rejected', error }] })
  })
  const page = await openRound()
  const box = (name: string) => screen.getByRole('checkbox', { name })
  const shiftClick = async (name: string) => {
    await page.input.keyboard('{Shift>}')
    await page.input.click(box(name))
    await page.input.keyboard('{/Shift}')
  }
  await page.input.click(box('QA-001 로그인 검사'))
  await shiftClick('QA-004 검색')
  const dialog = await openRunDialog(page)
  await page.input.click(within(dialog).getByRole('switch', { name: 'FAIL인 TC만' }))
  await page.input.click(within(dialog).getByRole('button', { name: '1개 실행' }))
  expect(await screen.findByText('실행 1건을 대기열에 추가하지 못했습니다.')).toBeVisible()

  await shiftClick('QA-002 로그아웃')
  expect(box('QA-002 로그아웃')).toBeChecked()
  expect(box('QA-004 검색')).not.toBeChecked()
})

test('「이 TC 실행」은 다른 TC의 선택을 바꾸지 않는다', async () => {
  serve({ row: mixedRound })
  server.use(
    // 상세는 시도의 기록을 읽어야 「이 TC 실행」을 보인다.
    http.get(path + '/execution-view', ({ request }) => {
      const screenName = new URL(request.url).searchParams.get('screen') as 'S4' | 'S6' | 'S7'
      const view: ExecutionView = {
        ...streamPosition,
        canWriteRounds: true,
        screen: screenName,
        rounds: [mixedRound],
      }
      return HttpResponse.json(
        screenName === 'S7' ? { ...view, detail: runDetail({ attempt: mixedRound.cases![2]!.attempts[0]! }) } : view,
      )
    }),
  )
  const sent = receive()
  const page = await openRound()
  await page.input.click(screen.getByRole('checkbox', { name: 'QA-001 로그인 검사' }))
  await page.input.click(screen.getByRole('link', { name: 'QA-003 결제' }))
  const execute = await screen.findByRole('button', { name: '이 TC 실행' })
  await waitFor(() => expect(execute).toBeEnabled())
  await page.input.click(execute)
  const dialog = await screen.findByRole('dialog', { name: '선택한 TC 실행' })
  await page.input.click(await within(dialog).findByRole('button', { name: '1개 실행' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(sent).toHaveLength(1)
  expect(screen.getByRole('checkbox', { name: 'QA-001 로그인 검사' })).toBeChecked()
})

test.each(sessions.filter((session) => session !== '다른 계정'))(
  '회차 프로필 저장이 거절되면 세션을 확인한다 · %s',
  async (session) => {
    serve()
    const { deny, check } = forbidWrite(server, user, session)
    server.use(http.put(myProfile, deny))
    const page = await openRound()
    await choose(page, /빠른 확인/)
    await check(/저장하지 못해 이전 프로필로 되돌렸습니다/)
  },
)
