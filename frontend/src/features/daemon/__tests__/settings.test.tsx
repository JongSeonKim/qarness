import '@testing-library/jest-dom/vitest'

import { act, cleanup, screen, waitFor, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { toast } from 'sonner'
import { afterAll, afterEach, beforeAll, beforeEach, expect, onTestFinished, test, vi } from 'vitest'

import type { CurrentUser, EnvironmentView, ProfileSaved, ProviderView, SavedProfile } from '@/api/schema.gen'
import { owner as user, signedInElsewhere } from '@/test/account'
import { refusal } from '@/test/contract-error'
import { connectedEnvironment, workloadHandler } from '@/test/environment'
import { environmentChanged } from '@/test/event-source'
import { forbidWrite, sessions, sessionsWithExpiry } from '@/test/forbidden-write'
import { holdRequest } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'
import { renderRoute as show } from '@/test/render-route'

const endpoint = (path: string) => `*/api/v1/console${path}`
const ids = {
  tc: '01010101-0101-4101-8101-010101010101',
  review: '02020202-0202-4202-8202-020202020202',
  custom: '03030303-0303-4303-8303-030303030303',
}

const codex: ProviderView = {
  installation: 'installed',
  cliVersion: '1.0.0',
  enabled: true,
  revision: 0,
  login: 'authenticated',
  quota: 'unknown',
  roles: { tc: 'ready', review: 'ready' },
  models: [{ id: 'mock-exec', roles: ['tc', 'review'], efforts: ['low', 'high'], defaultEffort: 'low' }],
  checkedAt: '2026-12-24T05:00:00Z',
}

const custom = (change: Partial<SavedProfile['value']> = {}, revision = 1): SavedProfile => ({
  profileId: ids.custom,
  kind: 'custom',
  revision,
  value: {
    name: '결제 재현',
    provider: 'codex',
    model: 'mock-exec',
    reasoningEffort: null,
    memo: '결제 오류',
    ...change,
  },
  tcExecution: { state: 'ready', reason: null },
  reviewReadiness: 'review_held',
})

const connected: EnvironmentView = {
  ...connectedEnvironment,
  tcExecution: { state: 'blocked', reason: 'tc_unset' },
  providers: { codex, claude: { ...codex, login: 'login_required', models: [] } },
  profiles: [
    { profileId: ids.tc, kind: 'tc_default', revision: 0, value: null },
    { profileId: ids.review, kind: 'review_default', revision: 0, value: null },
    custom(),
  ],
}

let view = connected
let reads = 0
const server = setupServer(
  inboxHandler,
  workloadHandler,
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint('/me/daemon'), () => {
    reads += 1
    return HttpResponse.json(view)
  }),
  http.get(endpoint('/projects'), () => HttpResponse.json([])),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
beforeEach(() => {
  view = connected
  reads = 0
})
afterEach(() => {
  cleanup()
  toast.dismiss()
  vi.useRealTimers()
  sessionStorage.clear()
  localStorage.clear()
  server.resetHandlers()
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

const sheet = async (name: string) => within(await screen.findByRole('dialog', { name }))

async function choose(
  input: UserEvent,
  panel: Awaited<ReturnType<typeof sheet>>,
  label: string,
  option: string | RegExp,
) {
  await input.click(panel.getByRole('combobox', { name: label }))
  await input.click(await screen.findByRole('option', { name: option }))
}

interface Sent {
  key: string | null
  body: unknown
}

/** 프로필 저장 요청을 모으고 차례로 답한다. */
function saves(...answers: (() => Response)[]) {
  const sent: Sent[] = []
  server.use(
    http.put(endpoint('/me/daemon/profiles/:id'), async ({ request }) => {
      sent.push({ key: request.headers.get('Idempotency-Key'), body: await request.json() })
      return answers[Math.min(sent.length, answers.length) - 1]!()
    }),
  )
  return sent
}

const saved = (revision: number) => () => HttpResponse.json<ProfileSaved>({ profileId: ids.custom, revision })

/** PC 상태가 바뀌었다는 신호다. */
const changed = () => environmentChanged(user.id)

test('기본 프로필의 첫 저장은 설정만 보내고 같은 조회를 다시 읽어 목록을 바꾼다', async () => {
  const sent: Sent[] = []
  server.use(
    http.put(endpoint('/me/daemon/profiles/:id'), async ({ request }) => {
      sent.push({ key: request.headers.get('Idempotency-Key'), body: await request.json() })
      view = {
        ...connected,
        profiles: [
          {
            profileId: ids.tc,
            kind: 'tc_default',
            revision: 1,
            value: { name: 'TC 실행 기본', provider: 'codex', model: 'mock-exec', reasoningEffort: null, memo: '' },
            tcExecution: { state: 'ready', reason: null },
          },
          ...connected.profiles.slice(1),
        ],
      }
      return HttpResponse.json<ProfileSaved>({ profileId: ids.tc, revision: 1 })
    }),
  )
  const { input } = show(`/environment/profiles?profile=${ids.tc}`)
  const panel = await sheet('TC 실행 기본 프로필 편집')
  await choose(input, panel, '프로바이더', 'Codex CLI')
  await choose(input, panel, '모델', 'mock-exec')
  await input.click(panel.getByRole('button', { name: '저장' }))

  expect(await panel.findByText(/^저장됨 · /)).toHaveFocus()
  expect(sent).toHaveLength(1)
  expect(sent[0]!.body).toEqual({
    deviceId: 'device',
    generation: 2,
    expectedRevision: 0,
    value: { provider: 'codex', model: 'mock-exec', reasoningEffort: null },
  })
  // 시트의 「저장됨」만 보이고 토스트는 띄우지 않는다.
  await act(() => new Promise((resolve) => setTimeout(resolve, 100)))
  expect(screen.queryByText('저장했습니다.')).not.toBeInTheDocument()
  await input.click(panel.getByRole('button', { name: '닫기' }))
  const row = await screen.findByRole('link', { name: 'TC 실행 기본 프로필 편집' })
  expect(row).toHaveFocus()
  expect(within(row.closest('tr')!).getByText('mock-exec')).toBeVisible()
})

test('답을 잃으면 같은 키로 다시 보내고 내용을 바꾸면 새 키를 쓴다', async () => {
  const sent = saves(
    () => HttpResponse.error(),
    () => HttpResponse.error(),
    saved(2),
  )
  const { input } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  const save = panel.getByRole('button', { name: '저장' })

  await input.click(save)
  expect(await panel.findByRole('alert')).toBeVisible()
  await input.click(save)
  await waitFor(() => expect(sent).toHaveLength(2))
  await input.type(panel.getByRole('textbox', { name: /사용 시점/ }), ' 재현')
  await input.click(save)
  await waitFor(() => expect(sent).toHaveLength(3))

  expect(sent[1]!.key).toBe(sent[0]!.key)
  expect(sent[2]!.key).not.toBe(sent[0]!.key)
})

test.each([
  { code: 'STALE_REVISION', generation: 2, told: [/먼저 저장/] },
  { code: 'STALE_GENERATION', generation: 3, told: [/PC가 바뀌었/, /먼저 저장/] },
])(
  '다른 곳에서 먼저 저장하면 입력을 두고 최신 값을 보인 뒤 다시 누를 때 그 리비전으로 저장한다: $code',
  async ({ code, generation, told }) => {
    const sent = saves(() => {
      const profiles = [...connected.profiles.slice(0, 2), custom({ name: '다른 탭 이름' }, 2)]
      view = { ...connected, generation, profiles }
      return refusal(code, 409)
    }, saved(3))
    const { input } = show(`/environment/profiles?profile=${ids.custom}`)
    const panel = await sheet('결제 재현 편집')
    const name = panel.getByRole('textbox', { name: '프로필 이름' })
    await input.clear(name)
    await input.type(name, '내 이름')
    await input.click(panel.getByRole('button', { name: '저장' }))

    expect(await panel.findByText(/^최신 저장값: 다른 탭 이름/)).toBeVisible()
    for (const reason of told) expect(panel.getByRole('alert')).toHaveTextContent(reason)
    expect(panel.getByRole('button', { name: '최신 프로필 불러오기' })).toBeVisible()
    expect(name).toHaveValue('내 이름')
    expect(sent).toHaveLength(1)

    await input.click(panel.getByRole('button', { name: '저장' }))
    await waitFor(() => expect(sent).toHaveLength(2))
    expect(sent[1]!.body).toMatchObject({ generation, expectedRevision: 2, value: { name: '내 이름' } })
  },
)

test('이름이 겹치면 이름 칸에 붙인다', async () => {
  saves(() => refusal('PROFILE_NAME_TAKEN', 409))
  const { input } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  await input.click(panel.getByRole('button', { name: '저장' }))

  const name = panel.getByRole('textbox', { name: '프로필 이름' })
  await waitFor(() => expect(name).toHaveAccessibleDescription('같은 이름의 프로필이 있습니다.'))
  expect(name).toHaveFocus()
})

test('편집 중 PC가 끊기면 입력과 초점을 두고 저장을 막으며 이유를 저장 버튼에 잇는다', async () => {
  const sent = saves(saved(2))
  const { input } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  const memo = panel.getByRole('textbox', { name: /사용 시점/ })
  await input.type(memo, ' 추가')

  const offline = { ...codex, installation: 'unknown' as const, cliVersion: null, login: 'unknown' as const }
  view = {
    ...connected,
    connection: 'offline',
    isolation: undefined,
    providers: { codex: { ...offline, models: [] }, claude: { ...offline, models: [] } },
  }
  const before = reads
  changed()
  await waitFor(() => expect(reads).toBeGreaterThan(before))

  const save = panel.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).toHaveAccessibleDescription('실행 환경이 연결되면 저장할 수 있습니다.'))
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(memo).toHaveValue('결제 오류 추가')
  expect(memo).toHaveFocus()
  // 마지막으로 받은 값은 「현재 사용 불가」로 바꾸지 않는다.
  expect(panel.getByRole('combobox', { name: '모델' })).toHaveTextContent(/^mock-exec$/)
  await input.click(save)
  expect(sent).toHaveLength(0)
})

test('모델은 프로바이더를, 추론 강도는 모델을 고른 뒤에 열리고 프로바이더를 바꾸면 다시 비운다', async () => {
  // 기본 강도가 없는 모델이라 강도까지 직접 고른다.
  const models = [{ ...codex.models[0]!, defaultEffort: null }]
  view = { ...connected, providers: { ...connected.providers, codex: { ...codex, models } } }
  const { input } = show(`/environment/profiles?profile=${ids.tc}`)
  const panel = await sheet('TC 실행 기본 프로필 편집')
  const provider = panel.getByRole('combobox', { name: '프로바이더' })
  const model = panel.getByRole('combobox', { name: '모델' })
  const effort = panel.getByRole('combobox', { name: '추론 강도' })
  const save = panel.getByRole('button', { name: '저장' })
  expect(save).toHaveAccessibleDescription('프로바이더를 먼저 고르세요.')

  for (const box of [model, effort]) {
    expect(box).toHaveAttribute('aria-disabled', 'true')
    await input.click(box)
    await input.keyboard('{Enter}{ArrowDown}')
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
  }

  // 잠긴 칸에서도 초점은 앞뒤로 옮길 수 있다.
  model.focus()
  await input.tab()
  expect(effort).toHaveFocus()
  await input.tab({ shift: true })
  expect(model).toHaveFocus()
  await input.tab({ shift: true })
  expect(provider).toHaveFocus()

  await choose(input, panel, '프로바이더', 'Codex CLI')
  expect(model).not.toHaveAttribute('aria-disabled')
  expect(effort).toHaveAttribute('aria-disabled', 'true')
  expect(save).toHaveAccessibleDescription('모델을 고르세요.')

  await choose(input, panel, '모델', 'mock-exec')
  expect(effort).not.toHaveAttribute('aria-disabled')
  expect(save).toHaveAccessibleDescription('추론 강도를 고르세요.')

  await choose(input, panel, '프로바이더', 'Claude Code')
  expect(provider).toHaveTextContent('Claude Code')
  expect(model).toHaveTextContent('모델 선택')
  expect(effort).toHaveTextContent('강도 선택')
  expect(effort).toHaveAttribute('aria-disabled', 'true')
})

test('목록을 연 채 잠긴 칸은 다시 풀려도 목록을 저절로 열지 않는다', async () => {
  const { input } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  const effort = panel.getByRole('combobox', { name: '추론 강도' })
  await input.click(effort)
  await screen.findByRole('listbox')

  view = { ...connected, providers: { ...connected.providers, codex: { ...codex, models: [] } } }
  changed()
  await waitFor(() => expect(effort).toHaveAttribute('aria-disabled', 'true'))
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()

  view = connected
  changed()
  await waitFor(() => expect(effort).not.toHaveAttribute('aria-disabled'))
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
})

test('저장한 모델이 후보에서 빠지면 값을 두고 저장을 막는다', async () => {
  view = { ...connected, profiles: [...connected.profiles.slice(0, 2), custom({ model: 'mock-gone' })] }
  const sent = saves(saved(2))
  const { input } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')

  expect(panel.getByRole('combobox', { name: '모델' })).toHaveTextContent('mock-gone · 현재 사용 불가')
  await input.click(panel.getByRole('button', { name: '저장' }))
  expect(sent).toHaveLength(0)
})

test('프로필 삭제 확인 중 떠나려 하면 떠나기만 묻고 머무르면 삭제 버튼으로 돌아온다', async () => {
  const { input, router } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  const memo = panel.getByRole('textbox', { name: /사용 시점/ })
  const opener = panel.getByRole('button', { name: '결제 재현 삭제' })
  await input.type(memo, ' 추가')
  await input.click(opener)
  const removal = await screen.findByRole('dialog', { name: '결제 재현 프로필을 삭제할까요?' })

  act(() => {
    void router.navigate({ to: '/environment/profiles', search: {} })
  })
  const stay = await screen.findByRole('button', { name: '머무르기' })
  expect(removal).not.toBeInTheDocument()
  await input.click(stay)
  await waitFor(() => expect(opener).toHaveFocus())
  expect(memo).toHaveValue('결제 오류 추가')
})

test.each([
  {
    label: '503',
    answer: () => refusal('UNAVAILABLE', 503),
    message: '서버가 지금 저장할 수 없습니다. 잠시 뒤 다시 시도하세요.',
  },
  {
    label: '응답 없음',
    answer: () => HttpResponse.error(),
    message: '저장 결과를 확인하지 못했습니다. 연결을 확인한 뒤 다시 시도하세요.',
  },
  {
    label: '버전 충돌',
    answer: () => {
      view = { ...connected, profiles: [...connected.profiles.slice(0, 2), custom({}, 2)] }
      return refusal('STALE_REVISION', 409)
    },
    message: '프로필 또는 실행 환경이 바뀌었습니다. 내용을 확인하고 다시 눌러 주세요.',
  },
  {
    label: '403',
    answer: () => refusal('FORBIDDEN', 403),
    message: '요청을 완료하지 못했습니다. 최신 상태를 확인한 뒤 다시 시도하세요.',
  },
])('삭제 요청 중 떠나기를 취소하면 $label 안내를 편집 시트에 표시한다', async ({ answer, message }) => {
  const removal = holdRequest()
  server.use(
    http.post(endpoint('/me/daemon/profiles/' + ids.custom + '/archive'), async () => {
      await removal.waitForRelease()
      return answer()
    }),
  )
  const { input, router } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  const memo = panel.getByRole('textbox', { name: /사용 시점/ })
  await input.type(memo, ' 추가')
  await input.click(panel.getByRole('button', { name: '결제 재현 삭제' }))
  const confirm = await sheet('결제 재현 프로필을 삭제할까요?')
  try {
    await input.click(confirm.getByRole('button', { name: '삭제' }))
    await removal.started
    act(() => {
      void router.navigate({ to: '/environment/profiles', search: {} })
    })
    await input.click(await screen.findByRole('button', { name: '머무르기' }))
  } finally {
    removal.release()
  }
  expect(await panel.findByRole('alert')).toHaveTextContent(message)
  expect(screen.getAllByRole('dialog')).toHaveLength(1)
  expect(memo).toHaveValue('결제 오류 추가')
})

test('저장하지 않은 편집이 있으면 닫기 전에 확인하고 머무르면 입력을 둔다', async () => {
  // 메모리 기록은 뒤로 가기를 막지 않으므로 주소로 바로 연 시트로 확인한다.
  const { input, router } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  await input.type(panel.getByRole('textbox', { name: /사용 시점/ }), ' 추가')

  await input.keyboard('{Escape}')
  await screen.findByRole('button', { name: '머무르기' })
  // 확인 창의 Esc는 「머무르기」와 같다. 뒤의 시트와 주소는 그대로다.
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('button', { name: '머무르기' })).not.toBeInTheDocument())
  expect(screen.getByRole('dialog', { name: '결제 재현 편집' })).toBeVisible()
  expect(router.state.location.search).toEqual({ profile: ids.custom })
  expect(panel.getByRole('textbox', { name: /사용 시점/ })).toHaveValue('결제 오류 추가')

  await input.click(panel.getByRole('button', { name: '취소' }))
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(router.state.location.search).toEqual({})
  await waitFor(() => expect(screen.getByRole('link', { name: '결제 재현 편집' })).toHaveFocus())
})

test('삭제하면 확인한 리비전을 보내고 시트를 닫아 검색 칸에 초점을 둔다', async () => {
  const sent: unknown[] = []
  server.use(
    http.post(endpoint('/me/daemon/profiles/:id/archive'), async ({ request }) => {
      sent.push(await request.json())
      view = { ...connected, profiles: connected.profiles.slice(0, 2) }
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  await input.click(panel.getByRole('button', { name: '결제 재현 삭제' }))
  await sheet('결제 재현 프로필을 삭제할까요?')
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.getAllByRole('dialog')).toHaveLength(1))
  expect(screen.getByRole('dialog', { name: '결제 재현 편집' })).toBeVisible()

  await input.click(panel.getByRole('button', { name: '결제 재현 삭제' }))
  const confirm = await sheet('결제 재현 프로필을 삭제할까요?')
  await input.click(confirm.getByRole('button', { name: '삭제' }))

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(sent).toEqual([{ deviceId: 'device', generation: 2, expectedRevision: 1 }])
  await waitFor(() => expect(screen.getByRole('searchbox', { name: '프로필 검색' })).toHaveFocus())
})

const usingCodex: EnvironmentView = {
  ...connected,
  profiles: [
    {
      profileId: ids.tc,
      kind: 'tc_default',
      revision: 1,
      value: { name: 'TC 실행 기본', provider: 'codex', model: 'mock-exec', reasoningEffort: null, memo: '' },
      tcExecution: { state: 'ready', reason: null },
    },
    connected.profiles[1]!,
  ],
}

test('기본 프로필이 쓰는 프로바이더는 확인한 뒤 끄고, 그사이 대상이 바뀌면 다시 확인한다', async () => {
  view = usingCodex
  const sent: unknown[] = []
  server.use(
    http.put(endpoint('/me/daemon/providers/codex'), async ({ request }) => {
      sent.push(await request.json())
      if (sent.length > 1) return new HttpResponse(null, { status: 204 })
      view = {
        ...usingCodex,
        profiles: [
          usingCodex.profiles[0]!,
          {
            profileId: ids.review,
            kind: 'review_default',
            revision: 1,
            value: { name: 'AI 검토 기본', provider: 'codex', model: 'mock-exec', reasoningEffort: null, memo: '' },
            reviewReadiness: 'review_held',
          },
        ],
      }
      return refusal('STALE_REVISION', 409)
    }),
  )
  const { input } = show('/environment/providers?provider=codex')
  const panel = await sheet('Codex CLI')
  await input.click(panel.getByRole('switch', { name: 'Codex CLI 사용' }))
  await sheet('Codex CLI 사용을 끌까요?')
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.getAllByRole('dialog')).toHaveLength(1))

  await input.click(panel.getByRole('switch', { name: 'Codex CLI 사용' }))
  const confirm = await sheet('Codex CLI 사용을 끌까요?')
  expect(sent).toHaveLength(0)
  await input.click(confirm.getByRole('button', { name: '사용 끄기' }))

  expect(await confirm.findByText(/AI 검토 기본 프로필/)).toBeVisible()
  expect(sent).toHaveLength(1)
  await input.click(confirm.getByRole('button', { name: '사용 끄기' }))
  await waitFor(() => expect(screen.getAllByRole('dialog')).toHaveLength(1))

  expect(sent).toEqual([
    { deviceId: 'device', generation: 2, expectedRevision: 0, enabled: false, acknowledgedDefaults: ['tc'] },
    { deviceId: 'device', generation: 2, expectedRevision: 0, enabled: false, acknowledgedDefaults: ['tc', 'review'] },
  ])
})

test('작업이 쓰는 프로바이더는 거절을 알리고 다시 누르지 못하게 한다', async () => {
  server.use(http.put(endpoint('/me/daemon/providers/codex'), () => refusal('PROVIDER_IN_USE', 409)))
  const { input } = show('/environment/providers')
  await input.click(await screen.findByRole('switch', { name: 'Codex CLI 사용' }))

  const dialog = await sheet('프로바이더 사용을 끌 수 없습니다')
  expect(dialog.getByRole('alert')).toBeVisible()
  expect(dialog.queryByRole('button', { name: '사용 끄기' })).not.toBeInTheDocument()
})

test('로그인이 필요한 프로바이더는 역할을 미지원으로 적지 않는다', async () => {
  show('/environment/providers?provider=claude')
  const panel = await sheet('Claude Code')
  expect(panel.getByText('로그인한 뒤 확인할 수 있습니다.')).toBeVisible()
  expect(panel.queryByText(/미지원/)).not.toBeInTheDocument()
  expect(panel.getByRole('link', { name: '로그인 방법' })).toHaveAttribute('href', '/settings/help#login-required')
})

test('다른 탭에서 계정이 바뀐 뒤 저장하면 로그인 화면을 보이고 그 계정의 환경을 섞지 않는다', async () => {
  const other = { ...user, id: '9d1f4f0a-1111-4111-8111-111111111111', email: 'second@example.org' }
  saves(() => {
    server.use(http.get(endpoint('/me'), () => HttpResponse.json<CurrentUser>(other)))
    view = { ...connected, profiles: [...connected.profiles.slice(0, 2), custom({ name: '남의 프로필' })] }
    return refusal('FORBIDDEN', 403)
  })
  const { input, client } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  await input.click(panel.getByRole('button', { name: '저장' }))

  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(screen.queryByText('남의 프로필')).not.toBeInTheDocument()
  expect(JSON.stringify(client.getQueryData(['daemon-environment', user.id]) ?? null)).not.toContain('남의 프로필')
})

test('저장한 뒤 다시 읽지 못해도 방금 저장한 값을 보이고 없는 프로필로 말하지 않는다', async () => {
  const made = '04040404-0404-4404-8404-040404040404'
  server.use(
    http.post(endpoint('/me/daemon/profiles'), () => {
      server.use(http.get(endpoint('/me/daemon'), () => HttpResponse.error()))
      return HttpResponse.json<ProfileSaved>({ profileId: made, revision: 1 })
    }),
  )
  const { input } = show('/environment/profiles?profile=new')
  const panel = await sheet('Agent 프로필 추가')
  await input.type(panel.getByRole('textbox', { name: '프로필 이름' }), '읽기 실패')
  await choose(input, panel, '프로바이더', 'Codex CLI')
  await choose(input, panel, '모델', 'mock-exec')
  await input.click(panel.getByRole('button', { name: '저장' }))

  const after = await sheet('읽기 실패 편집')
  expect(await after.findByText(/^저장됨 · /)).toBeVisible()
  expect(after.getByRole('combobox', { name: '모델' })).toHaveTextContent(/^mock-exec$/)
  expect(after.queryByText(/찾을 수 없습니다|삭제됐거나/)).not.toBeInTheDocument()
})

test('다른 곳에서 삭제된 프로필은 저장 버튼과 단축키가 요청을 보내지 않고 입력을 남긴다', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const sent = saves(saved(2))
  const { input } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  const memo = panel.getByRole('textbox', { name: /사용 시점/ })
  await input.type(memo, ' 추가')

  view = { ...connected, profiles: connected.profiles.slice(0, 2) }
  changed()

  const save = panel.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).toHaveAccessibleDescription(/삭제/))
  expect(save).toHaveAttribute('aria-disabled', 'true')
  await input.click(save)
  await input.click(memo)
  await input.keyboard('{Control>}{Enter}{/Control}{Meta>}{Enter}{/Meta}')
  await act(() => vi.advanceTimersByTimeAsync(1_000))
  expect(sent).toHaveLength(0)
  expect(memo).toHaveValue('결제 오류 추가')
})

test('강도를 보고하지 않은 모델은 고를 수 없고 모델 수에도 넣지 않는다', async () => {
  const silent = { id: 'mock-silent', roles: codex.models[0]!.roles, efforts: [], defaultEffort: null }
  view = { ...connected, providers: { ...connected.providers, codex: { ...codex, models: [...codex.models, silent] } } }
  const { input, router } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  await input.click(panel.getByRole('combobox', { name: '모델' }))

  expect(await screen.findByRole('option', { name: /mock-exec/ })).toBeVisible()
  expect(screen.queryByRole('option', { name: /mock-silent/ })).not.toBeInTheDocument()
  await input.keyboard('{Escape}')
  await act(() => router.navigate({ to: '/environment/providers' }))
  expect(await screen.findByText(/모델 1개/)).toBeVisible()
})

test('로그인 상태를 모르면 저장한 모델을 「현재 사용 불가」로 바꾸지 않는다', async () => {
  view = { ...connected, providers: { ...connected.providers, codex: { ...codex, login: 'unknown', models: [] } } }
  show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')

  expect(panel.getByRole('combobox', { name: '모델' })).toHaveTextContent(/^mock-exec$/)
})

test.each([
  {
    meanwhile: '더 저장한 것이면',
    profiles: [...connected.profiles.slice(0, 2), custom({ name: '다른 탭 이름' }, 3)],
    listed: ['다른 탭 이름'],
  },
  { meanwhile: '지운 것이면', profiles: connected.profiles.slice(0, 2), listed: [] },
  { meanwhile: '저장 전 것이면', profiles: connected.profiles, listed: ['내 이름'] },
])('저장의 답을 받기 전에 읽은 값이 $meanwhile 그 뒤에 다시 읽지 못해도 목록이 맞다', async ({ profiles, listed }) => {
  let answer: (() => void) | undefined
  server.use(
    http.put(endpoint('/me/daemon/profiles/:id'), async () => {
      await new Promise<void>((resolve) => (answer = resolve))
      server.use(http.get(endpoint('/me/daemon'), () => HttpResponse.error()))
      return HttpResponse.json<ProfileSaved>({ profileId: ids.custom, revision: 2 })
    }),
  )
  const { input } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  const name = panel.getByRole('textbox', { name: '프로필 이름' })
  await input.clear(name)
  await input.type(name, '내 이름')
  await input.click(panel.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(answer).toBeDefined())

  view = { ...connected, profiles }
  const before = reads
  changed()
  await waitFor(() => expect(reads).toBeGreaterThan(before))
  answer!()
  // 저장을 마치면 시트의 닫기가 풀린다.
  await waitFor(() =>
    expect(screen.getAllByRole('button', { name: '닫기' })[0]).toHaveAttribute('aria-disabled', 'false'),
  )

  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  const table = within(screen.getByRole('table', { name: '내 Agent 프로필' }))
  const names = ['결제 재현', '내 이름', '다른 탭 이름']
  expect(names.filter((item) => table.queryByRole('link', { name: `${item} 편집` }))).toEqual(listed)
})

test('삭제를 확인하는 사이 다른 곳에서 지워지고 서버가 끊기면 시트의 끊김 안내가 읽힌다', async () => {
  const { input } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  await input.type(panel.getByRole('textbox', { name: /사용 시점/ }), ' 추가')
  await input.click(panel.getByRole('button', { name: '결제 재현 삭제' }))
  await sheet('결제 재현 프로필을 삭제할까요?')

  view = { ...connected, profiles: connected.profiles.slice(0, 2) }
  changed()
  await waitFor(() => expect(screen.getAllByRole('dialog')).toHaveLength(1))
  server.use(http.get(endpoint('/me/daemon'), () => HttpResponse.error()))
  changed()

  const notice = await within(screen.getByRole('dialog')).findByText(/서버 연결 끊김/)
  expect(notice.closest('[role="status"]')).not.toBeNull()
})

test('저장이 거절된 뒤 세션 확인에 답이 없으면 시간을 정해 두고 그만 기다려 닫을 수 있게 한다', async () => {
  const timeout = AbortSignal.timeout.bind(AbortSignal)
  const short = vi.spyOn(AbortSignal, 'timeout').mockImplementation(() => timeout(50))
  onTestFinished(() => short.mockRestore())
  saves(() => {
    server.use(http.get(endpoint('/me'), () => delay('infinite')))
    return refusal('FORBIDDEN', 403)
  })
  const { input } = show(`/environment/profiles?profile=${ids.custom}`)
  const panel = await sheet('결제 재현 편집')
  const before = reads
  await input.click(panel.getByRole('button', { name: '저장' }))

  expect(await panel.findByRole('alert')).toHaveTextContent(/확인하지 못했습니다/)
  expect(panel.getByRole('button', { name: '닫기' })).toHaveAttribute('aria-disabled', 'false')
  // 어느 계정인지 모르므로 환경을 다시 읽지 않는다.
  expect(reads).toBe(before)
})

test.each(sessions.filter((session) => session !== '다른 계정'))(
  '실행 환경 저장이 거절되면 세션을 확인한다 · %s',
  async (session) => {
    const { deny, check } = forbidWrite(server, user, session)
    server.use(http.put(endpoint('/me/daemon/profiles/' + ids.custom), deny))
    const { input } = show('/environment/profiles?profile=' + ids.custom)
    const panel = await sheet('결제 재현 편집')
    await input.click(panel.getByRole('button', { name: '저장' }))
    await check(
      '요청을 완료하지 못했습니다. 최신 상태를 확인한 뒤 다시 시도하세요.',
      '저장 결과를 확인하지 못했습니다. 연결을 확인한 뒤 다시 시도하세요.',
    )
  },
)

test.each(sessionsWithExpiry)('프로바이더 변경이 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, user, session)
  server.use(http.put(endpoint('/me/daemon/providers/codex'), deny))
  const { input } = show('/environment/providers')
  await input.click(await screen.findByRole('switch', { name: 'Codex CLI 사용' }))
  await check(
    '요청을 완료하지 못했습니다. 최신 상태를 확인한 뒤 다시 시도하세요.',
    '저장 결과를 확인하지 못했습니다. 연결을 확인한 뒤 다시 시도하세요.',
  )
})

test.each(sessionsWithExpiry)('프로필 삭제가 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, user, session)
  server.use(http.post(endpoint('/me/daemon/profiles/:id/archive'), deny))
  const { input } = show('/environment/profiles?profile=' + ids.custom)
  const panel = await sheet('결제 재현 편집')
  await input.click(panel.getByRole('button', { name: '결제 재현 삭제' }))
  const confirm = await sheet('결제 재현 프로필을 삭제할까요?')
  await input.click(confirm.getByRole('button', { name: '삭제' }))
  await check(
    '요청을 완료하지 못했습니다. 최신 상태를 확인한 뒤 다시 시도하세요.',
    '저장 결과를 확인하지 못했습니다. 연결을 확인한 뒤 다시 시도하세요.',
  )
})

test('프로필을 닫으려다 만료되면 로그인한 뒤 다시 닫을 수 있다', async () => {
  const { input, client } = show('/environment/profiles?profile=' + ids.custom)
  const panel = await sheet('결제 재현 편집')
  const memo = panel.getByRole('textbox', { name: /사용 시점/ })
  await input.type(memo, ' 추가')
  await input.keyboard('{Escape}')
  await screen.findByRole('button', { name: '머무르기' })

  server.use(http.get(endpoint('/me'), () => refusal('SESSION_EXPIRED', 401), { once: true }))
  await act(() => client.refetchQueries({ queryKey: ['console-session'] }))
  const cover = await sheet('로그인 세션이 만료되었습니다')
  expect(cover.getByLabelText('암호')).toHaveFocus()
  signedInElsewhere(user.id)
  await waitFor(() => expect(screen.queryByText('로그인 세션이 만료되었습니다')).not.toBeInTheDocument())
  expect(memo).toHaveValue('결제 오류 추가')
  await input.click(panel.getByRole('button', { name: '취소' }))
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
})

test('편집 중 프로필 삭제가 만료로 거절되면 다시 로그인한 뒤 삭제 확인 창과 입력을 유지한다', async () => {
  let expired = false
  let writes = 0
  server.use(
    http.get(endpoint('/me'), () => (expired ? refusal('SESSION_EXPIRED', 401) : HttpResponse.json(user))),
    http.post(endpoint('/me/daemon/profiles/' + ids.custom + '/archive'), ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      writes += 1
      expired = true
      return refusal('SESSION_EXPIRED', 401)
    }),
  )
  const { input } = show('/environment/profiles?profile=' + ids.custom)
  const panel = await sheet('결제 재현 편집')
  const memo = panel.getByRole('textbox', { name: /사용 시점/ })
  await input.type(memo, ' 추가')
  await input.click(panel.getByRole('button', { name: '결제 재현 삭제' }))
  const title = '결제 재현 프로필을 삭제할까요?'
  const confirm = await sheet(title)
  await input.click(confirm.getByRole('button', { name: '삭제' }))
  await sheet('로그인 세션이 만료되었습니다')
  expired = false
  signedInElsewhere(user.id)
  await waitFor(() => expect(screen.queryByText('로그인 세션이 만료되었습니다')).not.toBeInTheDocument())
  expect(screen.getByRole('dialog', { name: title })).toBeVisible()
  expect(memo).toHaveValue('결제 오류 추가')
  expect(writes).toBe(1)
})

test('입력을 바꾸지 않고 프로필 저장 중 세션이 만료되면 로그인 화면을 연다', async () => {
  saves(() => {
    server.use(http.get(endpoint('/me'), () => refusal('SESSION_EXPIRED', 401)))
    return refusal('SESSION_EXPIRED', 401)
  })
  const { input } = show('/environment/profiles?profile=' + ids.custom)
  const panel = await sheet('결제 재현 편집')
  await input.click(panel.getByRole('button', { name: '저장' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
})
