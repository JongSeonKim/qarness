import '@testing-library/jest-dom/vitest'

import { cleanup, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { toast } from 'sonner'
import { afterAll, afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest'

import type { DeviceHistory, EnvironmentView } from '@/api/schema.gen'
import { owner as user, signIn } from '@/test/account'
import { refusal } from '@/test/contract-error'
import { connectedEnvironment } from '@/test/environment'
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

let view = connected
let signedIn = true
const server = setupServer(
  http.get(endpoint('/me'), () => (signedIn ? HttpResponse.json(user) : refusal('SESSION_EXPIRED', 401))),
  http.get(endpoint('/me/daemon'), () => HttpResponse.json(view)),
  http.get(endpoint('/projects'), () => HttpResponse.json([])),
  http.post(endpoint('/login'), () => {
    signedIn = true
    return HttpResponse.json({ userId: user.id, mustChangePassword: false })
  }),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
beforeEach(() => {
  view = connected
  signedIn = true
})
afterEach(() => {
  cleanup()
  toast.dismiss()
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

test('해제하면 확인한 PC와 세대를 보내고 기기 기록의 결과 안내로 초점을 옮긴다', async () => {
  const sent = revokes(done)
  const { input, dialog } = await openDialog()

  await input.click(dialog.getByRole('button', { name: '연결 해제' }))
  const main = within(screen.getByRole('main'))
  await waitFor(() => expect(main.getByText('연결 해제 완료').closest('[role="status"]')).toHaveFocus())
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(main.queryByRole('button', { name: '연결 해제' })).not.toBeInTheDocument()
  expect(main.getByText(/모의 · dev · 연결 시각/)).toBeVisible()
  expect(main.getByText('이전 기기가 없습니다.')).toBeVisible()
  expect(sent).toEqual([expected])
})

test('해제하기 전에 연결된 PC가 바뀌었으면 최신 기기 기록을 보이고 다시 보내지 않는다', async () => {
  const sent = revokes(() => {
    view = replaced
    return refusal('STALE_GENERATION', 409)
  })
  const { input, dialog } = await openDialog()

  await input.click(dialog.getByRole('button', { name: '연결 해제' }))
  expect(await screen.findByText('연결 상태가 바뀌었습니다. 최신 기기 기록을 확인하세요.')).toBeVisible()
  const main = within(screen.getByRole('main'))
  expect(await main.findByText(/모의 · new · 연결 시각/)).toBeVisible()
  expect(within(main.getByRole('table', { name: '이전 기기' })).getByText('모의 · dev')).toBeVisible()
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
  expect(screen.queryByText('연결 해제 완료')).not.toBeInTheDocument()

  await input.click(confirm)
  expect(await screen.findByText('연결 해제 완료')).toBeVisible()
  expect(sent).toEqual([expected, expected])
})

test('세션이 끝났으면 로그인한 뒤 돌아와 연결 해제를 다시 누르게 하고 대신 해제하지 않는다', async () => {
  const sent = revokes(() => {
    signedIn = false
    return refusal('SESSION_EXPIRED', 401)
  })
  const { input, dialog, router } = await openDialog()

  await input.click(dialog.getByRole('button', { name: '연결 해제' }))
  await signIn(input)
  expect(await screen.findByText('로그인 확인됨')).toBeVisible()
  await waitFor(() => expect(screen.getByRole('button', { name: '연결 해제' })).toHaveFocus())
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(router.state.location.pathname).toBe('/environment')
  expect(sent).toHaveLength(1)
})
