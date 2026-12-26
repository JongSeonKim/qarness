import '@testing-library/jest-dom/vitest'

import { focusManager } from '@tanstack/react-query'
import { act, cleanup, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { toast } from 'sonner'
import { afterAll, afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest'

import type { CurrentUser, DeviceHistory, EnvironmentView } from '@/api/schema.gen'
import { owner as user, signIn } from '@/test/account'
import { refusal } from '@/test/contract-error'
import { connectedEnvironment, workloadHandler } from '@/test/environment'
import { forbidWrite, sessions } from '@/test/forbidden-write'
import { inboxHandler } from '@/test/inbox'
import { renderRoute } from '@/test/render-route'

const endpoint = (path: string) => `*/api/v1/console${path}`
const record: DeviceHistory = {
  deviceId: 'device',
  generation: 2,
  name: '모의 · dev',
  approvedAt: '2026-12-24T04:00:00Z',
  revokedAt: null,
  stoppedTc: 0,
  stoppedReview: 0,
  canDisconnect: true,
}
const connected: EnvironmentView = { ...connectedEnvironment, history: [record] }
const disconnected: EnvironmentView = {
  ...connectedEnvironment,
  connection: 'disconnected',
  isolation: undefined,
  tcExecution: { state: 'blocked', reason: 'disconnected' },
  history: [{ ...record, revokedAt: '2026-12-24T05:00:00Z', canDisconnect: false }],
}
// 창을 열어 둔 사이 다른 PC가 연결됐다.
const replaced: EnvironmentView = {
  ...connected,
  deviceId: 'device-new',
  deviceName: '모의 · new',
  generation: 3,
  history: [
    { ...record, deviceId: 'device-new', generation: 3, name: '모의 · new' },
    { ...record, revokedAt: '2026-12-24T05:00:00Z', canDisconnect: false },
  ],
}

const other: CurrentUser = { ...user, id: '7f0d9a52-3f4d-4b8e-9d51-0a6c1f2b9e77', email: 'other@example.org' }
const expired = () => refusal('SESSION_EXPIRED', 401)

let view = connected
// 지금 세션의 계정이다. 끝났으면 null이다.
let account: CurrentUser | null = user
const server = setupServer(
  inboxHandler,
  workloadHandler,
  http.get(endpoint('/me'), () => (account ? HttpResponse.json(account) : expired())),
  http.get(endpoint('/me/daemon'), () => (account ? HttpResponse.json(view) : expired())),
  http.get(endpoint('/projects'), () => (account ? HttpResponse.json([]) : expired())),
  http.post(endpoint('/login'), async ({ request }) => {
    const { email } = (await request.json()) as { email: string }
    account = email === other.email ? other : user
    return HttpResponse.json({ userId: account.id, mustChangePassword: false })
  }),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
beforeEach(() => {
  view = connected
  account = user
})
afterEach(() => {
  cleanup()
  toast.dismiss()
  focusManager.setFocused(undefined)
  sessionStorage.clear()
  localStorage.clear()
  server.resetHandlers()
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

/** 해제 요청을 모으고 차례로 답한다. */
function revokes(...answers: (() => Response)[]) {
  const sent: { user: string | null; body: unknown }[] = []
  server.use(
    http.post(endpoint('/me/daemon/revoke'), async ({ request }) => {
      sent.push({ user: request.headers.get('X-QA-User'), body: await request.json() })
      return answers[Math.min(sent.length, answers.length) - 1]!()
    }),
  )
  return sent
}

const done = () => {
  view = disconnected
  return new HttpResponse(null, { status: 204 })
}
const expected = { user: user.id, body: { deviceId: 'device', expectedGeneration: 2 } }

async function openDialog() {
  const rendered = renderRoute('/environment')
  const trigger = await screen.findByRole('button', { name: '연결 해제' })
  await rendered.input.click(trigger)
  const dialog = within(await screen.findByRole('dialog', { name: '모의 · dev의 연결을 해제할까요?' }))
  return { ...rendered, trigger, dialog }
}

test('확인 창은 취소에 초점을 두고, 취소하면 아무것도 보내지 않고 연결 해제 버튼으로 돌아온다', async () => {
  const sent = revokes(done)
  const { input, trigger, dialog } = await openDialog()
  expect(dialog.getByRole('button', { name: '취소' })).toHaveFocus()

  await input.keyboard('{Enter}')
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  await waitFor(() => expect(trigger).toHaveFocus())
  expect(sent).toHaveLength(0)
})

test('해제하면 확인한 PC와 세대를 보내고 PC 기록의 결과 안내로 초점을 옮긴다', async () => {
  const sent = revokes(done)
  const { input, dialog } = await openDialog()

  await input.click(dialog.getByRole('button', { name: '연결 해제' }))
  const main = within(await screen.findByRole('main'))
  await waitFor(() =>
    expect(main.getByText('모의 · dev의 연결을 해제했습니다.').closest('[role="status"]')).toHaveFocus(),
  )
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(main.queryByRole('button', { name: '연결 해제' })).not.toBeInTheDocument()
  expect(main.getByText(/모의 · dev · 연결 시각/)).toBeVisible()
  expect(main.queryByText(/슬롯을 차지합니다/)).not.toBeInTheDocument()
  expect(sent).toEqual([expected])
})

test('진행 중인 작업이 있으면 창과 결과에 슬롯을 차지한다고 알린다', async () => {
  view = { ...connected, activeJobs: 2 }
  revokes(() => {
    view = { ...disconnected, activeJobs: 2 }
    return new HttpResponse(null, { status: 204 })
  })
  const { input, dialog } = await openDialog()
  expect(dialog.getByText(/진행 중인 작업 2건은/)).toBeVisible()

  await input.click(dialog.getByRole('button', { name: '연결 해제' }))
  const main = within(await screen.findByRole('main'))
  expect(await main.findByText(/진행 중이던 작업은 .* 슬롯을 차지합니다/)).toBeVisible()
})

test('진행 중인 작업 수는 창을 열 때 다시 읽는다', async () => {
  const rendered = renderRoute('/environment')
  const trigger = await screen.findByRole('button', { name: '연결 해제' })
  view = { ...connected, activeJobs: 1 }
  await rendered.input.click(trigger)

  expect(await screen.findByText(/진행 중인 작업 1건은/)).toBeVisible()
})

test('해제하기 전에 연결된 PC가 바뀌었으면 최신 PC 기록을 보이고 다시 보내지 않는다', async () => {
  const sent = revokes(() => {
    view = replaced
    return refusal('STALE_GENERATION', 409)
  })
  const { input, dialog } = await openDialog()

  await input.click(dialog.getByRole('button', { name: '연결 해제' }))
  expect(await screen.findByText(/그사이 PC 연결이 바뀌어 해제하지 않았습니다/)).toBeVisible()
  const main = within(screen.getByRole('main'))
  expect(await main.findByText(/모의 · new · 연결 시각/)).toBeVisible()
  expect(within(main.getByRole('table', { name: '이전 PC' })).getByText('모의 · dev')).toBeVisible()
  await waitFor(() => expect(main.getByRole('button', { name: '연결 해제' })).toHaveFocus())
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(sent).toEqual([expected])
})

test('답을 받지 못하면 창에 알리고, 다시 누르면 같은 PC와 세대를 보내 마친다', async () => {
  const sent = revokes(() => HttpResponse.error(), done)
  const { input, dialog } = await openDialog()
  const confirm = dialog.getByRole('button', { name: '연결 해제' })

  await input.click(confirm)
  expect(await dialog.findByRole('alert')).toBeVisible()
  expect(screen.queryByText(/연결을 해제했습니다/)).not.toBeInTheDocument()

  await input.click(confirm)
  expect(await screen.findByText('모의 · dev의 연결을 해제했습니다.')).toBeVisible()
  expect(sent).toEqual([expected, expected])
})

const returned = () => screen.queryByText(/아직 연결을 해제하지 않았습니다/)

/** 창을 연 채 서버의 세션이 끝나고, 해제를 누르기 전에 화면의 조회가 먼저 그것을 안다. */
async function expireWhileOpen() {
  account = null
  act(() => focusManager.setFocused(false))
  act(() => focusManager.setFocused(true))
  expect(await screen.findByLabelText('이메일')).toBeVisible()
}

test.each(['해제 요청', '화면의 조회'])(
  '창을 연 채 세션이 끝난 것을 %s가 먼저 알면, 로그인하고 돌아와 다시 누르게 하고 대신 해제하지 않는다',
  async (noticedBy) => {
    const sent = revokes(() => {
      account = null
      return expired()
    })
    const { input, dialog, router } = await openDialog()

    if (noticedBy === '해제 요청') await input.click(dialog.getByRole('button', { name: '연결 해제' }))
    else await expireWhileOpen()
    await signIn(input)

    expect(await screen.findByText(/아직 연결을 해제하지 않았습니다/)).toBeVisible()
    await waitFor(() => expect(screen.getByRole('button', { name: '연결 해제' })).toHaveFocus())
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/environment')
    expect(sent).toHaveLength(noticedBy === '해제 요청' ? 1 : 0)

    // 안내는 한 번만 보인다.
    await act(() => router.navigate({ to: '/environment/providers' }))
    await act(() => router.navigate({ to: '/environment' }))
    expect(await screen.findByRole('button', { name: '연결 해제' })).toBeVisible()
    expect(returned()).not.toBeInTheDocument()
  },
)

test('세션이 끝나지 않고 창을 연 채 화면을 벗어났다 돌아오면 안내하지 않고 초점을 옮기지 않는다', async () => {
  const { router } = await openDialog()

  await act(() => router.navigate({ to: '/environment/providers' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: '연결 해제' })).not.toBeInTheDocument())
  act(() => router.history.back())

  expect(await screen.findByRole('button', { name: '연결 해제' })).not.toHaveFocus()
  expect(returned()).not.toBeInTheDocument()
})

test('다른 계정으로 로그인하면 안내하지 않고, 그 뒤 원래 계정으로 로그인해도 안내하지 않는다', async () => {
  const { input } = await openDialog()

  await expireWhileOpen()
  await signIn(input, other.email)
  expect(await screen.findByRole('button', { name: '연결 해제' })).toBeVisible()
  expect(returned()).not.toBeInTheDocument()

  await expireWhileOpen()
  await signIn(input)
  expect(await screen.findByRole('button', { name: '연결 해제' })).toBeVisible()
  expect(returned()).not.toBeInTheDocument()
})

test('해제 요청이 만료로 거절되고 세션도 다시 읽지 못하면 창에 다시 로그인하라고 알린다', async () => {
  revokes(() => {
    server.use(http.get(endpoint('/me'), () => HttpResponse.error()))
    return expired()
  })
  const { input, dialog } = await openDialog()

  await input.click(dialog.getByRole('button', { name: '연결 해제' }))
  expect(await dialog.findByRole('alert')).toHaveTextContent(/다시 로그인한 뒤/)
})

test.each(sessions)('PC 연결 해제가 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, user, session)
  server.use(http.post(endpoint('/me/daemon/revoke'), deny))
  const { input, dialog } = await openDialog()
  await input.click(dialog.getByRole('button', { name: '연결 해제' }))
  await check('연결을 해제하지 못했습니다. 다시 시도하세요.')
})
