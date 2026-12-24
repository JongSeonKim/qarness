import '@testing-library/jest-dom/vitest'

import { QueryClient } from '@tanstack/react-query'
import { act, cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { toast } from 'sonner'
import { afterAll, afterEach, beforeAll, expect, onTestFinished, test, vi } from 'vitest'

import { tabUser } from '@/api/accounts'
import { pairingQuery } from '@/api/daemon'
import type {
  ApprovalCancelled,
  ApprovalConflict,
  ApprovalPrompt,
  ApprovalUnavailable,
  CurrentUser,
  EnvironmentView,
  LoginResult,
} from '@/api/schema.gen'
import { owner as user, signIn } from '@/test/account'
import { clickTwiceBeforeRender } from '@/test/click-twice-before-render'
import { refusal } from '@/test/contract-error'
import { connectedEnvironment, environmentHandler } from '@/test/environment'
import { holdRequest, holdResponse } from '@/test/hold-response'
import { approvalProgress as progress, approvalPrompt as prompt } from '@/test/pairing'
import { renderRoute } from '@/test/render-route'

const endpoint = (path: string) => `*/api/v1/console${path}`
const requestId = '00000000-0000-4000-8000-000000000012'
const pairingPath = endpoint(`/daemon/pairings/${requestId}`)
const callbackAction = 'http://127.0.0.1:49152/callback'
function previousDevice(
  name: string,
  connection: NonNullable<ApprovalPrompt['previousDevice']>['connection'] = 'connected',
) {
  return { deviceId: 'device-old', name, os: 'macos', arch: 'arm64' as const, connection }
}

function cancelled(overrides: Partial<ApprovalCancelled> = {}): ApprovalCancelled {
  return { phase: 'cancelled', name: '모의 · default', ...overrides }
}

const server = setupServer(
  environmentHandler,
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  sessionStorage.clear()
  localStorage.clear()
  server.resetHandlers()
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

function showRoute(path: string, { tabUserSeed = user.id }: { tabUserSeed?: string | false } = {}) {
  if (tabUserSeed !== false) sessionStorage.setItem('qarness-web:tab-user', tabUserSeed)
  return renderRoute(path, new QueryClient({ defaultOptions: { queries: { retry: false } } }))
}

/** 콜백 폼 전송을 모은다. 시험이 끝나면 되돌린다. */
function captureForms() {
  const forms: { action: string; method: string; target: string; fields: Record<string, string> }[] = []
  const submit = vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(function (this: HTMLFormElement) {
    const fields: Record<string, string> = {}
    for (const [name, value] of new FormData(this)) {
      if (typeof value === 'string') fields[name] = value
    }
    forms.push({ action: this.action, method: this.method, target: this.target, fields })
  })
  onTestFinished(() => submit.mockRestore())
  return forms
}

const conflict: ApprovalConflict = {
  phase: 'registration_conflict',
  name: '모의 · second',
  os: 'macos',
  arch: 'arm64',
  expiresAt: '2026-12-24T14:00:00.000Z',
  currentDevice: previousDevice('QA-Desktop'),
}

function unavailable(reason: ApprovalUnavailable['reason']): ApprovalUnavailable {
  return { phase: 'resume_unavailable', reason, name: '모의 · default', expiresAt: '2026-12-24T14:00:00.000Z' }
}

function visibilityRefetch() {
  act(() => {
    window.dispatchEvent(new Event('visibilitychange'))
  })
}

test('로그인않은 요청은 로그인과 필수 암호 변경 뒤 같은 연결 요청으로 돌아오고 외부 복귀 주소는 쓰지 않는다', async () => {
  let state: 'anonymous' | 'restricted' | 'full' = 'anonymous'
  server.use(
    http.get(endpoint('/me'), () => {
      if (state === 'full') return HttpResponse.json(user)
      const code = state === 'anonymous' ? 'SESSION_EXPIRED' : 'PASSWORD_CHANGE_REQUIRED'
      return refusal(code, state === 'anonymous' ? 401 : 403)
    }),
    http.post(endpoint('/login'), async ({ request }) => {
      expect(await request.json()).toEqual({ email: user.email, password: 'fixture-pass' })
      state = 'restricted'
      return HttpResponse.json<LoginResult>({ userId: user.id, mustChangePassword: true })
    }),
    http.put(endpoint('/me/password'), async ({ request }) => {
      expect(await request.json()).toEqual({ newPassword: 'NewPass2026' })
      state = 'full'
      return new HttpResponse(null, { status: 204 })
    }),
    http.get(pairingPath, () => HttpResponse.json(prompt())),
  )
  const next = encodeURIComponent('https://elsewhere.example/return')
  const { input, router } = showRoute(`/daemon/connect?request=${requestId}&next=${next}`)
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  await signIn(input)
  expect(await screen.findByRole('heading', { name: '암호 바꾸기' })).toBeVisible()
  await input.type(screen.getByLabelText('새 암호', { exact: true }), 'NewPass2026')
  await input.type(screen.getByLabelText('새 암호 확인'), 'NewPass2026')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
  expect(screen.getByText(user.email)).toBeVisible()
  expect(screen.queryByRole('navigation', { name: '사이드바' })).not.toBeInTheDocument()
  expect(router.state.location.pathname).toBe('/daemon/connect')
  const search = new URLSearchParams(router.state.location.searchStr)
  expect(search.get('request')).toBe(requestId)
  expect(search.get('next')).toBe('https://elsewhere.example/return')
})

test.each(['approve', 'cancel'] as const)('탭 ID가 없는 새 탭에서 %s 요청을 보낼 수 있다', async (kind) => {
  const forms = captureForms()
  const sent: (string | null)[] = []
  server.use(
    http.get(pairingPath, () => HttpResponse.json(prompt())),
    http.post(`${pairingPath}/${kind}`, ({ request }) => {
      sent.push(request.headers.get('X-QA-User'))
      if (request.headers.get('X-QA-User') !== user.id) {
        return refusal('FORBIDDEN', 403)
      }
      return HttpResponse.json(
        kind === 'approve'
          ? {
              phase: 'approved',
              callback: { action: callbackAction, fields: { state: 'new-tab', code: 'new-code' } },
            }
          : {
              phase: 'cancelled',
              callback: { action: callbackAction, fields: { state: 'new-tab', error: 'access_denied' } },
            },
      )
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`, { tabUserSeed: false })
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
  expect(tabUser()).toBe(user.id)
  fireEvent.click(screen.getByRole('button', { name: kind === 'approve' ? '연결' : '취소' }))
  await waitFor(() => expect(forms).toHaveLength(1))
  expect(sent).toEqual([user.id])
})

test('다른 계정의 ID가 있는 탭에서는 연결 화면에 같은 주소로 로그인을 보이고 다시 로그인하면 이어간다', async () => {
  let reads = 0
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return HttpResponse.json(prompt())
    }),
    http.post(endpoint('/login'), async ({ request }) => {
      expect(await request.json()).toEqual({ email: user.email, password: 'fixture-pass' })
      return HttpResponse.json<LoginResult>({ userId: user.id, mustChangePassword: false })
    }),
  )
  const { input, router } = showRoute(`/daemon/connect?request=${requestId}`, {
    tabUserSeed: '8cb48973-03fd-46ba-a072-37c76f67d5cb',
  })
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(reads).toBe(0)
  expect(router.state.location.pathname).toBe('/daemon/connect')
  expect(new URLSearchParams(router.state.location.searchStr).get('request')).toBe(requestId)
  await signIn(input)
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
  expect(tabUser()).toBe(user.id)
  expect(reads).toBe(1)
})

test('연결 화면의 로그인 화면을 둔 채 다른 탭에서 로그인하면 돌아왔을 때 다시 로그인하지 않고 확인 화면을 보인다', async () => {
  let signedIn = false
  let meCalls = 0
  server.use(
    http.get(endpoint('/me'), () => {
      meCalls += 1
      if (!signedIn) {
        return refusal('SESSION_EXPIRED', 401)
      }
      return HttpResponse.json(user)
    }),
    http.get(pairingPath, () => HttpResponse.json(prompt())),
  )
  showRoute(`/daemon/connect?request=${requestId}`, { tabUserSeed: false })
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(tabUser()).toBeNull()
  signedIn = true
  visibilityRefetch()
  await waitFor(() => expect(meCalls).toBe(2))
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
  expect(tabUser()).toBe(user.id)
})

test.each([
  {
    label: '처음 연결',
    view: prompt(),
    question: '이 PC를 연결할까요?',
    approve: '연결',
    impact: null,
  },
  {
    label: '같은 PC의 다시 등록',
    view: prompt({
      kind: 'replacement',
      replaces: 'same_device',
      previousDevice: previousDevice('모의 · default'),
      generation: 1,
      running: 1,
      reviewing: 2,
      waiting: 3,
      waitingReview: 4,
    }),
    question: '이 PC를 다시 등록할까요?',
    approve: '다시 등록',
    impact: ['등록된 PC', '이 PC는 이미 등록돼 있습니다. 연결하면 다시 등록합니다.'],
  },
  {
    label: '이전 연결이 끝난 뒤의 연결',
    view: prompt({
      kind: 'replacement',
      replaces: 'disconnected',
      previousDevice: previousDevice('QA-MacBook', 'disconnected'),
      generation: 2,
      running: 1,
      reviewing: 2,
      waiting: 3,
      waitingReview: 4,
    }),
    question: '이 PC를 연결할까요?',
    approve: '연결',
    impact: ['이전 PC QA-MacBook', '이전 연결은 이미 끝났습니다.'],
  },
])('$label 확인 화면은 응답의 kind와 replaces에 맞는 문구를 보이고 방문만으로 승인하지 않는다', async (item) => {
  let writes = 0
  server.use(
    http.get(pairingPath, () => HttpResponse.json(item.view)),
    http.post(`${pairingPath}/approve`, () => {
      writes += 1
      return HttpResponse.json({ phase: 'approved', callback: null })
    }),
    http.post(`${pairingPath}/cancel`, () => {
      writes += 1
      return HttpResponse.json({ phase: 'cancelled', callback: null })
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText(item.question)).toBeVisible()
  const approve = screen.getByRole('button', { name: item.approve })
  const cancel = screen.getByRole('button', { name: '취소' })
  expect(approve).toBeVisible()
  expect(cancel).toBeVisible()
  expect(screen.getByText('모의 · default')).toBeVisible()
  expect(screen.getByText('macOS · arm64')).toBeVisible()
  expect(screen.getByText('로그인한 계정')).toBeVisible()
  expect(screen.getByText(user.email)).toBeVisible()
  expect(screen.getByText(/까지 승인할 수 있습니다/)).toBeVisible()
  const deadline = document.querySelector('time')
  expect(deadline).toHaveAttribute('dateTime', item.view.expiresAt)
  for (const check of [
    '연결을 시작한 PC의 이름이 맞는지 확인하세요.',
    '연결하면 이 PC가 내 TC를 실행합니다.',
    '직접 시작하지 않았거나 다른 사람이 보낸 코드라면 취소하세요.',
  ]) {
    expect(screen.getByText(check)).toBeVisible()
  }
  if (item.impact) {
    for (const text of item.impact) {
      expect(screen.getByText(text)).toBeVisible()
    }
    expect(
      screen.getByText(
        '진행 중인 작업 3건은 회차에서 「기기 교체」 사유의 중단으로 기록됩니다. PC에서는 계속 돌 수 있습니다.',
      ),
    ).toBeVisible()
    expect(screen.getByText('시작 전 작업 7건은 새 연결이 이어받습니다.')).toBeVisible()
    expect(screen.getByText('등록된 증거는 남습니다.')).toBeVisible()
    expect(screen.queryByText(/끄세요/)).not.toBeInTheDocument()
  } else {
    expect(screen.queryByText('등록된 증거는 남습니다.')).not.toBeInTheDocument()
  }
  await act(async () => {
    await Promise.resolve()
  })
  expect(writes).toBe(0)
})

test('승인은 한 번만 요청하고 콜백을 최상위 창 폼 POST로 보내며 코드와 상태값을 남기지 않는다', async () => {
  const forms = captureForms()
  const queryLog: string[] = []
  let approvals = 0
  let body: unknown = null
  server.use(
    http.get(pairingPath, () => HttpResponse.json(prompt({ generation: 3 }))),
    http.post(`${pairingPath}/approve`, async ({ request }) => {
      approvals += 1
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      body = await request.json()
      queryLog.push(request.url)
      return HttpResponse.json({
        phase: 'approved',
        callback: { action: callbackAction, fields: { state: 'state-secret', code: 'code-secret' } },
      })
    }),
  )
  const { client } = showRoute(`/daemon/connect?request=${requestId}`)
  const approve = await screen.findByRole('button', { name: '연결' })
  clickTwiceBeforeRender(approve)
  await waitFor(() => expect(approvals).toBe(1))
  expect(body).toEqual({ expectedGeneration: 3 })
  await waitFor(() => expect(forms).toHaveLength(1))
  expect(forms.at(0)).toEqual({
    action: callbackAction,
    method: 'post',
    target: '_top',
    fields: { state: 'state-secret', code: 'code-secret' },
  })
  expect(document.body.textContent).not.toContain('code-secret')
  expect(document.body.textContent).not.toContain('state-secret')
  expect(JSON.stringify(client.getQueryCache().getAll())).not.toContain('code-secret')
  expect(JSON.stringify(client.getQueryCache().getAll())).not.toContain('state-secret')
  expect(JSON.stringify({ ...localStorage })).not.toContain('secret')
  expect(JSON.stringify({ ...sessionStorage })).not.toContain('secret')
  expect(window.location.search).not.toContain('secret')
})

test('취소는 콜백의 상태값과 거절을 한 번만 폼 POST로 보낸다', async () => {
  const forms = captureForms()
  let cancels = 0
  let approvals = 0
  server.use(
    http.get(pairingPath, () => HttpResponse.json(prompt())),
    http.post(`${pairingPath}/approve`, () => {
      approvals += 1
      return HttpResponse.json({ phase: 'approved', callback: null })
    }),
    http.post(`${pairingPath}/cancel`, () => {
      cancels += 1
      return HttpResponse.json({
        phase: 'cancelled',
        callback: { action: callbackAction, fields: { state: 'cancel-state', error: 'access_denied' } },
      })
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  const cancel = await screen.findByRole('button', { name: '취소' })
  clickTwiceBeforeRender(cancel)
  await waitFor(() => expect(cancels).toBe(1))
  expect(approvals).toBe(0)
  await waitFor(() => expect(forms).toHaveLength(1))
  expect(forms.at(0)).toEqual({
    action: callbackAction,
    method: 'post',
    target: '_top',
    fields: { state: 'cancel-state', error: 'access_denied' },
  })
  expect(document.body.textContent).not.toContain('cancel-state')
})

test('처리 중 버튼은 disabled 대신 aria-disabled로 막고 초점을 유지한다', async () => {
  const forms = captureForms()
  const gate = holdResponse()
  let approvals = 0
  server.use(
    http.get(pairingPath, () => HttpResponse.json(prompt())),
    http.post(`${pairingPath}/approve`, async () => {
      approvals += 1
      await gate.pending
      return HttpResponse.json({
        phase: 'approved',
        callback: { action: callbackAction, fields: { state: 'pending-state', code: 'pending-code' } },
      })
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  const approve = await screen.findByRole('button', { name: '연결' })
  const cancel = screen.getByRole('button', { name: '취소' })
  approve.focus()
  fireEvent.click(approve)
  await waitFor(() => expect(approvals).toBe(1))
  expect(approve).not.toHaveAttribute('disabled')
  expect(cancel).not.toHaveAttribute('disabled')
  expect(approve).toHaveAttribute('aria-disabled', 'true')
  expect(cancel).toHaveAttribute('aria-disabled', 'true')
  expect(approve).toHaveFocus()

  await act(async () => {
    gate.release()
    await Promise.resolve()
  })
  await waitFor(() => expect(forms).toHaveLength(1))
  await waitFor(() => expect(screen.getByRole('button', { name: '연결' })).toHaveAttribute('aria-disabled', 'false'))
  expect(screen.getByRole('button', { name: '연결' })).toBeEnabled()
})

test('승인 직전 PC가 바뀌면 다시 읽은 확인 화면 위에 안내를 보이고 사용자가 다시 눌러야 승인한다', async () => {
  const forms = captureForms()
  let reads = 0
  const approvals: unknown[] = []
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return HttpResponse.json(
        prompt(
          reads === 1
            ? { generation: 3 }
            : {
                generation: 4,
                name: '모의 · replaced',
                kind: 'replacement',
                replaces: 'same_device',
                previousDevice: previousDevice('모의 · replaced'),
              },
        ),
      )
    }),
    http.post(`${pairingPath}/approve`, async ({ request }) => {
      const current = await request.json()
      approvals.push(current)
      if (approvals.length === 1) {
        return refusal('STALE_GENERATION', 409)
      }
      return HttpResponse.json({
        phase: 'approved',
        callback: { action: callbackAction, fields: { state: 'after-reload', code: 'new-code' } },
      })
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  await screen.findByRole('button', { name: '연결' })
  fireEvent.click(screen.getByRole('button', { name: '연결' }))
  expect(await screen.findByText('연결된 PC가 바뀌었습니다. 내용을 확인하고 다시 눌러 주세요.')).toBeVisible()
  expect(await screen.findByText('모의 · replaced')).toBeVisible()
  expect(screen.queryByText('PC가 연결을 마무리하고 있습니다')).not.toBeInTheDocument()
  expect(approvals).toEqual([{ expectedGeneration: 3 }])
  expect(reads).toBe(2)
  expect(forms).toHaveLength(0)
  expect(screen.getByRole('heading', { name: 'PC 연결' })).toHaveFocus()
  const approveAgain = screen.getByRole('button', { name: '다시 등록' })
  expect(approveAgain).toBeEnabled()
  fireEvent.click(approveAgain)
  await waitFor(() => expect(approvals).toHaveLength(2))
  expect(approvals[1]).toEqual({ expectedGeneration: 4 })
  await waitFor(() => expect(forms).toHaveLength(1))
  expect(forms.at(0)?.fields).toEqual({ state: 'after-reload', code: 'new-code' })
})

test('승인 직전 PC가 바뀌었는데 다시 읽지 못하면 바뀌었다고 알리지 않고 오류를 보인다', async () => {
  let reads = 0
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return reads === 1 ? HttpResponse.json(prompt({ generation: 3 })) : HttpResponse.error()
    }),
    http.post(`${pairingPath}/approve`, () => refusal('STALE_GENERATION', 409)),
  )
  const { input } = showRoute(`/daemon/connect?request=${requestId}`)

  await input.click(await screen.findByRole('button', { name: '연결' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다')
  expect(screen.queryByText(/연결된 PC가 바뀌었습니다/)).not.toBeInTheDocument()
})

test('이미 처리한 요청을 승인하면 실패로 보이지 않고 다시 읽은 결과를 보인다', async () => {
  const reread = holdRequest()
  let reads = 0
  let approvals = 0
  server.use(
    http.get(pairingPath, async () => {
      reads += 1
      if (reads === 1) return HttpResponse.json(prompt())
      await reread.waitForRelease()
      return HttpResponse.json(cancelled())
    }),
    http.post(`${pairingPath}/approve`, () => {
      approvals += 1
      return refusal('PAIRING_USED', 409)
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  fireEvent.click(await screen.findByRole('button', { name: '연결' }))
  // 다시 읽는 동안에는 확인 화면이 남는다. 실패로 처리하면 그 위에 오류 안내가 뜬다.
  await reread.started
  await act(() => new Promise((resolve) => setTimeout(resolve, 0)))
  expect(screen.getByRole('button', { name: '연결' })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  reread.release()
  expect(await screen.findByText('연결을 취소했습니다')).toBeVisible()
  expect(screen.getByText('기존 연결과 작업은 그대로입니다.')).toBeVisible()
  await waitFor(() => expect(screen.getByRole('heading', { name: 'PC 연결' })).toHaveFocus())
  expect(approvals).toBe(1)
  expect(reads).toBe(2)
})

test('연결 요청 조회 중 세션이 만료되면 로그인으로 돌아가고 다시 로그인한 뒤 같은 요청을 이어간다', async () => {
  let loggedIn = true
  let pairingCalls = 0
  server.use(
    http.get(endpoint('/me'), () => (loggedIn ? HttpResponse.json(user) : refusal('SESSION_EXPIRED', 401))),
    http.post(endpoint('/login'), async ({ request }) => {
      expect(await request.json()).toEqual({ email: user.email, password: 'fixture-pass' })
      loggedIn = true
      return HttpResponse.json<LoginResult>({ userId: user.id, mustChangePassword: false })
    }),
    http.get(pairingPath, () => {
      pairingCalls += 1
      if (pairingCalls === 1) {
        loggedIn = false
        return refusal('SESSION_EXPIRED', 401)
      }
      return HttpResponse.json(prompt())
    }),
  )
  const { input, router } = showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(router.state.location.pathname).toBe('/daemon/connect')
  await signIn(input)
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
  expect(pairingCalls).toBe(2)
  expect(new URLSearchParams(router.state.location.searchStr).get('request')).toBe(requestId)
})

test.each(['approve', 'cancel'] as const)(
  '%s이 FORBIDDEN이고 계정이 바뀌었으면 같은 주소의 로그인 화면으로 바꾼다',
  async (kind) => {
    const otherUser: CurrentUser = {
      ...user,
      id: '8cb48973-03fd-46ba-a072-37c76f67d5cb',
      email: 'other@example.org',
      role: 'user',
      isAdmin: false,
      allProjectsAccess: false,
      adminCounts: null,
    }
    let sessionUser = user
    let meCalls = 0
    let pairingCalls = 0
    server.use(
      http.get(endpoint('/me'), () => {
        meCalls += 1
        return HttpResponse.json(sessionUser)
      }),
      http.get(pairingPath, () => {
        pairingCalls += 1
        return HttpResponse.json(prompt())
      }),
      http.post(`${pairingPath}/${kind}`, () => refusal('FORBIDDEN', 403)),
    )
    const { router } = showRoute(`/daemon/connect?request=${requestId}`)
    const button = await screen.findByRole('button', { name: kind === 'approve' ? '연결' : '취소' })
    sessionUser = otherUser
    fireEvent.click(button)
    expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
    expect(meCalls).toBeGreaterThan(1)
    expect(pairingCalls).toBe(1)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/daemon/connect')
    expect(new URLSearchParams(router.state.location.searchStr).get('request')).toBe(requestId)
  },
)

test.each(['approve', 'cancel'] as const)(
  '%s이 FORBIDDEN이어도 세션 계정이 그대로면 다시 읽은 연결 화면에 실패 안내를 보인다',
  async (kind) => {
    let meCalls = 0
    let pairingCalls = 0
    server.use(
      http.get(endpoint('/me'), () => {
        meCalls += 1
        return HttpResponse.json(user)
      }),
      http.get(pairingPath, () => {
        pairingCalls += 1
        return HttpResponse.json(prompt())
      }),
      http.post(`${pairingPath}/${kind}`, () => refusal('FORBIDDEN', 403)),
    )
    showRoute(`/daemon/connect?request=${requestId}`)
    fireEvent.click(await screen.findByRole('button', { name: kind === 'approve' ? '연결' : '취소' }))
    await waitFor(() => expect(pairingCalls).toBe(2))
    expect(meCalls).toBeGreaterThan(1)
    expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
    expect(screen.getByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  },
)

test('승인이 다른 PC 등록 충돌로 거절되면 실패로 보이지 않고 다시 읽은 다른 PC 안내를 보인다', async () => {
  let reads = 0
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return HttpResponse.json(reads === 1 ? prompt() : conflict)
    }),
    http.post(`${pairingPath}/approve`, () => refusal('REGISTRATION_CONFLICT', 409)),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  const approve = await screen.findByRole('button', { name: '연결' })
  fireEvent.click(approve)
  expect(await screen.findByText('다른 PC가 이미 등록돼 있습니다')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(reads).toBe(2)
})

test('콜백 주소가 루프백이 아니면 폼으로 보내지 않고 다시 시도 안내를 보인다', async () => {
  const forms = captureForms()
  let reads = 0
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return HttpResponse.json(prompt())
    }),
    http.post(`${pairingPath}/approve`, () =>
      HttpResponse.json({
        phase: 'approved',
        callback: {
          action: 'https://elsewhere.example/callback',
          fields: { state: 'unsafe-state', code: 'unsafe-code' },
        },
      }),
    ),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  fireEvent.click(await screen.findByRole('button', { name: '연결' }))
  expect(await screen.findByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(screen.getByRole('button', { name: '연결' })).toBeEnabled()
  expect(reads).toBe(2)
  expect(forms).toHaveLength(0)
  expect(document.body.textContent).not.toContain('unsafe-code')
  expect(document.body.textContent).not.toContain('unsafe-state')
})

test('승인 응답을 받지 못하면 성공으로 보이지 않고 요청을 다시 읽는다', async () => {
  const forms = captureForms()
  let reads = 0
  const approved = progress()
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return HttpResponse.json(reads === 1 ? prompt() : approved)
    }),
    http.post(`${pairingPath}/approve`, () => refusal('UNAVAILABLE', 503)),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  fireEvent.click(await screen.findByRole('button', { name: '연결' }))
  expect(await screen.findByText('PC가 연결을 마무리하고 있습니다')).toBeVisible()
  expect(reads).toBe(2)
  expect(forms).toHaveLength(0)
})

test('승인 응답을 받지 못하고 다시 읽어도 승인 전이면 성공 화면 없이 다시 시도할 수 있다', async () => {
  const forms = captureForms()
  let reads = 0
  let approvals = 0
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return HttpResponse.json(prompt())
    }),
    http.post(`${pairingPath}/approve`, () => {
      approvals += 1
      return refusal('UNAVAILABLE', 503)
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  fireEvent.click(await screen.findByRole('button', { name: '연결' }))
  expect(await screen.findByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(screen.getByRole('button', { name: '연결' })).toBeEnabled()
  expect(reads).toBe(2)
  expect(approvals).toBe(1)
  expect(forms).toHaveLength(0)
  expect(screen.queryByText('PC가 연결을 마무리하고 있습니다')).not.toBeInTheDocument()
})

test.each([
  {
    kind: 'approve' as const,
    button: '연결',
    result: {
      phase: 'approved',
      callback: { action: callbackAction, fields: { state: 'late-state', code: 'late-code' } },
    },
    finalView: progress(),
    finalTitle: 'PC가 연결을 마무리하고 있습니다',
  },
  {
    kind: 'cancel' as const,
    button: '취소',
    result: {
      phase: 'cancelled',
      callback: { action: callbackAction, fields: { state: 'late-state', error: 'access_denied' } },
    },
    finalView: cancelled(),
    finalTitle: '연결을 취소했습니다',
  },
])('콜백 폼을 보낸 $kind 뒤 즉시 조회가 취소·실패해도 2초마다 다시 읽어 서버 상태를 보인다', async (scenario) => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  const forms = captureForms()
  let reads = 0
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      if (reads === 1) return HttpResponse.json(prompt())
      if (reads === 2) return HttpResponse.error()
      return HttpResponse.json(scenario.finalView)
    }),
    http.post(`${pairingPath}/${scenario.kind}`, () => HttpResponse.json(scenario.result)),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: scenario.button }))
  await waitFor(() => expect(forms).toHaveLength(1))
  await waitFor(() => expect(reads).toBe(2))
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
  await act(() => vi.advanceTimersByTimeAsync(1999))
  expect(reads).toBe(2)
  await act(() => vi.advanceTimersByTimeAsync(1))
  await waitFor(() => expect(reads).toBe(3))
  expect(await screen.findByText(scenario.finalTitle)).toBeVisible()
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
})

test('콜백 폼을 보내지 않은 확인 화면은 승인 대기에서 주기적으로 다시 읽지 않는다', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  let reads = 0
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return HttpResponse.json(prompt())
    }),
    http.post(`${pairingPath}/approve`, () =>
      HttpResponse.json({
        phase: 'approved',
        callback: { action: 'https://elsewhere.example/callback', fields: { state: 'bad', code: 'bad' } },
      }),
    ),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '연결' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  await waitFor(() => expect(reads).toBe(2))
  await act(() => vi.advanceTimersByTimeAsync(6000))
  expect(reads).toBe(2)
})

test('승인한 뒤의 조회가 일시적으로 실패해도 마지막 상태를 두고 2초마다 읽으며 끝난 상태에서는 멈춘다', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  const answers = [
    () => HttpResponse.json(progress()),
    () => refusal('INTERNAL', 500),
    () => HttpResponse.error(),
    () => HttpResponse.json(progress({ phase: 'failed', expiresAt: null, reason: 'expired' })),
  ]
  let reads = 0
  server.use(
    http.get(pairingPath, () => {
      const answer = answers[Math.min(reads, answers.length - 1)]!
      reads += 1
      return answer()
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  const waiting = 'PC가 연결을 마무리하고 있습니다'
  expect(await screen.findByText(waiting)).toBeVisible()
  await act(() => vi.advanceTimersByTimeAsync(1999))
  expect(reads).toBe(1)

  await act(() => vi.advanceTimersByTimeAsync(1))
  await waitFor(() => expect(reads).toBe(2))
  expect(screen.getByText(waiting)).toBeVisible()
  expect(screen.queryByText('연결 요청을 불러오지 못했습니다.')).not.toBeInTheDocument()

  await act(() => vi.advanceTimersByTimeAsync(2000))
  await waitFor(() => expect(reads).toBe(3))
  await act(() => vi.advanceTimersByTimeAsync(2000))
  await waitFor(() => expect(reads).toBe(4))
  expect(await screen.findByText('연결하지 못했습니다')).toBeVisible()
  await act(() => vi.advanceTimersByTimeAsync(20_000))
  expect(reads).toBe(4)
})

test('404 요청과 기한 경과와 다른 PC 등록은 상태별 안내와 동작을 보인다', async () => {
  server.use(http.get(pairingPath, () => refusal('NOT_FOUND', 404)))
  const first = showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('연결 요청을 찾을 수 없습니다')).toBeVisible()
  expect(screen.getByText('코드를 확인하거나 PC에서 다시 시작하세요.')).toBeVisible()
  await first.input.click(screen.getByRole('link', { name: '코드 입력' }))
  expect(await screen.findByRole('textbox', { name: '기기 코드' })).toHaveValue('')
  expect(first.router.state.location.pathname).toBe('/daemon/connect')
  expect(first.router.state.location.searchStr).toBe('')
  first.view.unmount()

  server.use(http.get(pairingPath, () => refusal('PAIRING_EXPIRED', 409)))
  const second = showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('연결 요청의 기한이 지났습니다')).toBeVisible()
  expect(screen.getByText('PC에서 연결을 다시 시작하세요.')).toBeVisible()
  expect(screen.getByRole('link', { name: '실행 환경 보기' })).toBeVisible()
  second.view.unmount()

  const forms = captureForms()
  server.use(
    http.get(pairingPath, () => HttpResponse.json(conflict)),
    http.post(`${pairingPath}/cancel`, () =>
      HttpResponse.json({
        phase: 'cancelled',
        callback: { action: callbackAction, fields: { state: 'conflict-state', error: 'access_denied' } },
      }),
    ),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('다른 PC가 이미 등록돼 있습니다')).toBeVisible()
  expect(
    screen.getByText('QA-Desktop이 등록돼 있습니다. 이 PC로 바꾸려면 PC에서 「PC 바꾸기」로 다시 시작하세요.'),
  ).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '취소' }))
  await waitFor(() => expect(forms).toHaveLength(1))
  expect(forms.at(0)?.fields).toEqual({ state: 'conflict-state', error: 'access_denied' })
})

test('조회 실패와 서버 연결 끊김은 안내와 다시 시도를 보이고 다시 읽을 수 있다', async () => {
  let mode: 'fail' | 'offline' | 'ok' = 'fail'
  server.use(
    http.get(pairingPath, () => {
      if (mode === 'offline') return HttpResponse.error()
      if (mode === 'fail') {
        return refusal('INTERNAL', 500)
      }
      return HttpResponse.json(prompt())
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('연결 요청을 불러오지 못했습니다.')).toBeVisible()
  mode = 'offline'
  fireEvent.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByText('연결 요청을 불러오지 못했습니다.')).toBeVisible()
  mode = 'ok'
  fireEvent.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
})

test('서버 진입 검사 503은 서버 상태 안내와 다시 시도만 보인다', async () => {
  let fail = true
  server.use(http.get(pairingPath, () => (fail ? refusal('UNAVAILABLE', 503) : HttpResponse.json(prompt()))))
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('서버 상태를 확인할 수 없습니다')).toBeVisible()
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(screen.queryByText('연결 요청을 불러오지 못했습니다.')).not.toBeInTheDocument()
  fail = false
  fireEvent.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
})

test('다른 계정의 PC를 다시 로그인시키려는 요청은 계정 안내를 보인다', async () => {
  server.use(http.get(pairingPath, () => refusal('WRONG_OWNER', 403)))
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('다른 계정의 PC입니다')).toBeVisible()
  expect(screen.getByText(/지금 owner@example\.org 계정으로 로그인했습니다/)).toBeVisible()
})

test.each([
  { replaces: 'other_device' as const, approve: '바꾸기', turnOff: true, connection: 'connected' as const },
  { replaces: 'same_device' as const, approve: '다시 등록', turnOff: false, connection: 'connected' as const },
  { replaces: 'disconnected' as const, approve: '연결', turnOff: false, connection: 'disconnected' as const },
])(
  '교체($replaces)는 종료·인계할 작업 수를 보이고 이전 PC를 끄라는 안내는 다른 PC에만 둔다',
  async ({ replaces, approve, turnOff, connection }) => {
    const approvals: unknown[] = []
    server.use(
      http.get(pairingPath, () =>
        HttpResponse.json(
          prompt({
            kind: 'replacement',
            replaces,
            generation: 4,
            previousDevice: previousDevice('QA-MacBook', connection),
            running: 2,
            reviewing: 1,
            waiting: 3,
            waitingReview: 1,
          }),
        ),
      ),
      http.post(`${pairingPath}/approve`, async ({ request }) => {
        approvals.push(await request.json())
        return HttpResponse.json({ phase: 'approved', callback: null })
      }),
    )
    const { input } = showRoute(`/daemon/connect?request=${requestId}`)
    const button = await screen.findByRole('button', { name: approve })
    expect(screen.getByText(/진행 중인 작업 3건/)).toHaveTextContent(/계속 돌 수/)
    expect(screen.getByText(/시작 전 작업 4건/)).toBeVisible()
    expect(screen.queryAllByText(/이전 PC를 끄세요/).length > 0).toBe(turnOff)
    expect(screen.queryAllByText(/끊깁니다/).length > 0).toBe(turnOff)

    await input.click(button)
    await waitFor(() => expect(approvals).toEqual([{ expectedGeneration: 4 }]))
  },
)

test('다른 PC로 바꿀 때 작업이 없으면 작업 줄은 숨기고 이전 PC를 끄라고 알린다', async () => {
  server.use(
    http.get(pairingPath, () =>
      HttpResponse.json(
        prompt({
          kind: 'replacement',
          replaces: 'other_device',
          generation: 1,
          previousDevice: previousDevice('QA-MacBook'),
        }),
      ),
    ),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByRole('heading', { name: '이전 PC QA-MacBook' })).toBeVisible()
  expect(screen.queryByText(/작업 \d+건/)).not.toBeInTheDocument()
  expect(screen.getByText(/이전 PC를 끄세요/)).toBeVisible()
})

test('다시 로그인 확인 화면은 읽은 세대로 승인하고 콜백이 없으면 폼 없이 바로 상태를 다시 읽는다', async () => {
  const forms = captureForms()
  let approved = false
  let reads = 0
  const bodies: unknown[] = []
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return HttpResponse.json(approved ? progress({ kind: 'resume' }) : prompt({ kind: 'resume', generation: 3 }))
    }),
    http.post(`${pairingPath}/approve`, async ({ request }) => {
      bodies.push(await request.json())
      approved = true
      return HttpResponse.json({ phase: 'approved', callback: null })
    }),
  )
  const { input } = showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('이 PC에 다시 로그인할까요?')).toBeVisible()
  expect(screen.getByText('같은 PC의 로그인을 새로 합니다. 진행 중인 작업과 기록은 그대로입니다.')).toBeVisible()
  expect(screen.getByRole('button', { name: '취소' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '다시 로그인' }))
  expect(await screen.findByText('PC가 연결을 마무리하고 있습니다')).toBeVisible()
  expect(bodies).toEqual([{ expectedGeneration: 3 }])
  expect(reads).toBe(2)
  expect(forms).toHaveLength(0)
})

test.each([
  { view: prompt(), button: '취소' },
  { view: unavailable('revoked'), button: '닫기' },
])('콜백이 없는 $button 응답은 폼 없이 취소 결과를 다시 읽는다', async ({ view, button }) => {
  const forms = captureForms()
  let closed = false
  server.use(
    http.get(pairingPath, () => HttpResponse.json(closed ? cancelled() : view)),
    http.post(`${pairingPath}/cancel`, () => {
      closed = true
      return HttpResponse.json({ phase: 'cancelled', callback: null })
    }),
  )
  const { input } = showRoute(`/daemon/connect?request=${requestId}`)
  await input.click(await screen.findByRole('button', { name: button }))
  expect(await screen.findByText('연결을 취소했습니다')).toBeVisible()
  expect(forms).toHaveLength(0)
})

test.each([
  { screenName: '다른 PC 등록', view: conflict, action: '취소' },
  { screenName: '다시 로그인 불가', view: unavailable('not_registered'), action: '닫기' },
])('$screenName 화면에서 취소가 실패하면 확인 화면과 같은 오류 안내를 보인다', async ({ view, action }) => {
  let cancels = 0
  server.use(
    http.get(pairingPath, () => HttpResponse.json(view)),
    http.post(`${pairingPath}/cancel`, () => {
      cancels += 1
      return refusal('INTERNAL', 500)
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  const button = await screen.findByRole('button', { name: action })
  fireEvent.click(button)
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  await waitFor(() => expect(button).toHaveAttribute('aria-disabled', 'false'))
  expect(cancels).toBe(1)
})

test.each([
  {
    label: '승인만 저장됨',
    phase: 'approved' as const,
    view: progress(),
    title: 'PC가 연결을 마무리하고 있습니다',
    body: '모의 · default · 따로 할 일은 없습니다.',
    links: [],
  },
  {
    label: '연결 끝남',
    phase: 'disconnected' as const,
    view: progress({ phase: 'disconnected', expiresAt: null, generation: 1 }),
    title: '이 PC의 연결은 끝났습니다',
    body: '모의 · default을 다시 쓰려면 PC에서 새로 연결하세요.',
    links: ['실행 환경 보기', '연결이 안 될 때'],
  },
  {
    label: '마무리 기한 지남',
    phase: 'failed' as const,
    view: progress({ phase: 'failed', expiresAt: null, reason: 'expired' }),
    title: '연결하지 못했습니다',
    body: 'PC가 기한 안에 연결을 마치지 못했습니다. 이 요청으로 바뀐 것은 없습니다. PC에서 다시 시작하세요.',
    links: ['실행 환경 보기', '연결이 안 될 때'],
  },
])('$label 상태는 같은 카드에서 제목과 본문만 바꾸고 링크를 보인다', async (item) => {
  server.use(http.get(pairingPath, () => HttpResponse.json(item.view)))
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText(item.title)).toBeVisible()
  expect(screen.getByText(item.body)).toBeVisible()
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
  for (const link of item.links) {
    expect(screen.getByRole('link', { name: link })).toBeVisible()
  }
  if (item.phase === 'approved') {
    const deadline = document.querySelector('time')
    expect(deadline).toHaveAttribute('dateTime', item.view.expiresAt)
    expect(screen.getByText(/까지 마치지 못하면 PC에서 다시 시작해야 합니다/)).toBeVisible()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  } else {
    expect(document.querySelector('time')).toBeNull()
  }
})

test('취소된 요청은 취소 결과와 실행 환경 링크만 보인다', async () => {
  server.use(http.get(pairingPath, () => HttpResponse.json(cancelled())))
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('연결을 취소했습니다')).toBeVisible()
  expect(screen.getByText('기존 연결과 작업은 그대로입니다.')).toBeVisible()
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
  expect(screen.getByRole('link', { name: '실행 환경 보기' })).toBeVisible()
})

test.each([
  { reason: 'not_registered' as const, title: '다시 로그인할 연결이 없습니다' },
  { reason: 'revoked' as const, title: '이 PC의 연결은 끝났습니다' },
])('다시 로그인할 수 없는 요청($reason)은 닫기로 거절 콜백을 보낸다', async ({ reason, title }) => {
  const forms = captureForms()
  server.use(
    http.get(pairingPath, () => HttpResponse.json(unavailable(reason))),
    http.post(`${pairingPath}/cancel`, () =>
      HttpResponse.json({
        phase: 'cancelled',
        callback: { action: callbackAction, fields: { state: 'close-state', error: 'access_denied' } },
      }),
    ),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText(title)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '닫기' }))
  await waitFor(() => expect(forms).toHaveLength(1))
  expect(forms.at(0)?.fields).toEqual({ state: 'close-state', error: 'access_denied' })
})

test('끝난 상태에서도 화면으로 돌아오면 요청을 다시 읽는다', async () => {
  let reads = 0
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return HttpResponse.json(
        reads === 1 ? cancelled() : progress({ phase: 'disconnected', expiresAt: null, generation: 1 }),
      )
    }),
  )
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('연결을 취소했습니다')).toBeVisible()
  expect(reads).toBe(1)
  act(() => {
    window.dispatchEvent(new Event('pageshow'))
  })
  await waitFor(() => expect(reads).toBe(2))
  expect(await screen.findByText('이 PC의 연결은 끝났습니다')).toBeVisible()
  visibilityRefetch()
  await waitFor(() => expect(reads).toBe(3))
})

test('다른 계정의 PC인 요청에서 계정을 바꾸면 같은 요청 주소로 로그인해 돌아온다', async () => {
  let signedIn = true
  let owner = false
  server.use(
    http.get(endpoint('/me'), () => (signedIn ? HttpResponse.json(user) : refusal('SESSION_EXPIRED', 401))),
    http.get(pairingPath, () => (owner ? HttpResponse.json(prompt()) : refusal('WRONG_OWNER', 403))),
    http.delete(endpoint('/session'), () => {
      signedIn = false
      return new HttpResponse(null, { status: 204 })
    }),
    http.post(endpoint('/login'), () => {
      signedIn = true
      owner = true
      return HttpResponse.json<LoginResult>({ userId: user.id, mustChangePassword: false })
    }),
  )
  const { input, router } = showRoute(`/daemon/connect?request=${requestId}`)
  await input.click(await screen.findByRole('button', { name: '로그아웃하고 다른 계정으로 로그인' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(new URLSearchParams(router.state.location.searchStr).get('request')).toBe(requestId)

  await signIn(input)
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
})

/** 확인을 건너뛸 수 있는 다시 로그인 요청이다. */
const unasked = prompt({ kind: 'resume', generation: 3, autoApprove: true })
const signingIn = '모의 · default에서 다시 로그인하는 중입니다'
const approvedResult = { phase: 'approved', callback: { action: callbackAction, fields: { state: 's', code: 'c' } } }

/** 승인 요청의 본문을 모으고 `answer`로 답한다. */
function approvals(answer: () => Response | Promise<Response>) {
  const bodies: unknown[] = []
  server.use(
    http.post(`${pairingPath}/approve`, async ({ request }) => {
      bodies.push(await request.json())
      return answer()
    }),
  )
  return bodies
}

test('확인을 건너뛰는 다시 로그인은 버튼 없이 한 번 자동으로 승인하고 콜백을 한 번 보낸다', async () => {
  const forms = captureForms()
  server.use(http.get(pairingPath, () => HttpResponse.json(unasked)))
  const bodies = approvals(() => HttpResponse.json(approvedResult))
  showRoute(`/daemon/connect?request=${requestId}`)

  await waitFor(() => expect(forms).toHaveLength(1))
  expect(screen.getByText(signingIn)).toBeVisible()
  expect(screen.queryByRole('button')).not.toBeInTheDocument()
  expect(screen.queryByText('이 PC에 다시 로그인할까요?')).not.toBeInTheDocument()
  visibilityRefetch()
  await act(() => new Promise((resolve) => setTimeout(resolve, 0)))
  expect(bodies).toEqual([{ expectedGeneration: 3, automatic: true }])
  expect(forms).toHaveLength(1)
})

test.each([
  ['거절되면', () => refusal('REGISTRATION_CONFLICT', 409)],
  ['응답을 잃으면', () => HttpResponse.error()],
  ['서버가 처리하지 못하면', () => refusal('INTERNAL', 500)],
])('자동 승인이 %s 다시 읽어 오류 문장 없이 확인 화면을 보이고 사람이 눌러야 다시 보낸다', async (_, answer) => {
  const forms = captureForms()
  let reads = 0
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return HttpResponse.json(unasked)
    }),
  )
  const bodies = approvals(answer)
  const { input } = showRoute(`/daemon/connect?request=${requestId}`)

  expect(await screen.findByText('이 PC에 다시 로그인할까요?')).toBeVisible()
  expect(reads).toBe(2)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  visibilityRefetch()
  await waitFor(() => expect(reads).toBe(3))
  expect(bodies).toHaveLength(1)
  expect(forms).toHaveLength(0)

  server.use(
    http.post(`${pairingPath}/approve`, async ({ request }) => {
      bodies.push(await request.json())
      return HttpResponse.json(approvedResult)
    }),
  )
  await input.click(screen.getByRole('button', { name: '다시 로그인' }))
  await waitFor(() => expect(forms).toHaveLength(1))
  expect(bodies[1]).toEqual({ expectedGeneration: 3 })
})

test('다른 탭이 먼저 승인했으면 실패로 보이지 않고 다시 읽은 상태를 보인다', async () => {
  const forms = captureForms()
  let taken = false
  server.use(http.get(pairingPath, () => HttpResponse.json(taken ? progress({ kind: 'resume' }) : unasked)))
  const bodies = approvals(() => {
    taken = true
    return refusal('PAIRING_USED', 409)
  })
  showRoute(`/daemon/connect?request=${requestId}`)

  expect(await screen.findByText('PC가 연결을 마무리하고 있습니다')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(bodies).toHaveLength(1)
  expect(forms).toHaveLength(0)
})

test('자동 승인에 실패하고 다시 읽지도 못하면 확인 화면 대신 다시 시도를 보인다', async () => {
  let reads = 0
  server.use(
    http.get(pairingPath, () => {
      reads += 1
      return reads === 1 ? HttpResponse.json(unasked) : HttpResponse.error()
    }),
  )
  const bodies = approvals(() => HttpResponse.error())
  showRoute(`/daemon/connect?request=${requestId}`)

  expect(await screen.findByText('연결 요청을 불러오지 못했습니다.')).toBeVisible()
  expect(screen.queryByRole('button', { name: '다시 로그인' })).not.toBeInTheDocument()
  expect(bodies).toHaveLength(1)
})

test.each([
  ['connecting', '/'],
  ['activated', '/'],
  ['reconnect_required', '/environment'],
  ['update_required', '/environment'],
] as const)('PC가 로그인을 마친 %s 상태는 %s로 주소를 대체해 간다', async (phase, path) => {
  server.use(
    http.get(pairingPath, () => HttpResponse.json(progress({ phase, expiresAt: null, generation: 1 }))),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
  )
  const { router } = showRoute(`/daemon/connect?request=${requestId}`)

  await waitFor(() => expect(router.state.location.pathname).toBe(path))
  expect(router.history.length).toBe(1)
})

const turnOff = '연결은 끊겼지만 실행하던 작업이 계속 돌 수 있습니다.'

test('다른 PC로 바꾼 뒤의 안내는 홈과 실행 환경에 닫을 때까지 남고 닫으면 제목으로 초점을 옮긴다', async () => {
  server.use(
    http.get(pairingPath, () =>
      HttpResponse.json(
        progress({
          phase: 'connecting',
          kind: 'replacement',
          replaces: 'other_device',
          previousName: 'QA-MacBook',
          expiresAt: null,
          generation: 2,
        }),
      ),
    ),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
  )
  const first = showRoute(`/daemon/connect?request=${requestId}`)
  const notice = await screen.findByRole('alert')
  expect(notice).toHaveTextContent(`이전 PC(QA-MacBook)를 끄세요. ${turnOff}`)
  first.view.unmount()

  const second = showRoute('/environment')
  expect(await screen.findByRole('alert')).toHaveTextContent('이전 PC(QA-MacBook)를 끄세요.')
  await second.input.click(screen.getByRole('button', { name: '이전 PC 안내 닫기' }))
  expect(screen.queryByText(turnOff, { exact: false })).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { level: 1, name: '실행 환경' })).toHaveFocus()
  second.view.unmount()

  showRoute('/')
  expect(await screen.findByRole('heading', { name: '시작 체크리스트' })).toBeVisible()
  expect(screen.queryByText(turnOff, { exact: false })).not.toBeInTheDocument()
})

test.each([
  ['activated', '/', '홈'],
  ['reconnect_required', '/environment', '실행 환경'],
] as const)(
  '처리한 적 없는 브라우저에서 끝난 교체 요청(%s)을 열면 이전 PC 안내를 남기지 않는다',
  async (phase, path, title) => {
    server.use(
      http.get(pairingPath, () =>
        HttpResponse.json(
          progress({
            phase,
            kind: 'replacement',
            replaces: 'other_device',
            previousName: 'QA-MacBook',
            expiresAt: null,
            generation: 2,
          }),
        ),
      ),
      http.get(endpoint('/projects'), () => HttpResponse.json([])),
    )
    const { router } = showRoute(`/daemon/connect?request=${requestId}`)

    await waitFor(() => expect(router.state.location.pathname).toBe(path))
    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeVisible()
    expect(screen.queryByRole('button', { name: '이전 PC 안내 닫기' })).not.toBeInTheDocument()
  },
)

test('승인한 탭은 실행 환경으로 떠날 때도 이전 PC 안내를 남긴다', async () => {
  let approved = false
  server.use(
    http.get(pairingPath, () =>
      HttpResponse.json(
        approved
          ? progress({
              phase: 'reconnect_required',
              kind: 'replacement',
              replaces: 'other_device',
              previousName: 'QA-MacBook',
              expiresAt: null,
              generation: 2,
            })
          : prompt({ kind: 'replacement', replaces: 'other_device', previousDevice: previousDevice('QA-MacBook') }),
      ),
    ),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
  )
  approvals(() => {
    approved = true
    return HttpResponse.json(approvedResult)
  })
  const { input, router } = showRoute(`/daemon/connect?request=${requestId}`)
  await input.click(await screen.findByRole('button', { name: '바꾸기' }))

  await waitFor(() => expect(router.state.location.pathname).toBe('/environment'))
  expect(await screen.findByRole('button', { name: '이전 PC 안내 닫기' })).toBeVisible()
})

test.each([
  ['확인하고 연결한', prompt(), '연결', 'PC가 연결됐습니다.'],
  ['묻지 않고 다시 로그인한', unasked, null, '모의 · default에 다시 연결했습니다.'],
] as const)('%s PC는 연결을 기다리다 연결되면 한 번만 알린다', async (_, view, button, message) => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  captureForms()
  onTestFinished(() => {
    toast.dismiss()
  })
  let approved = false
  let connected = false
  server.use(
    http.get(pairingPath, () =>
      HttpResponse.json(approved ? progress({ phase: 'connecting', expiresAt: null, generation: 1 }) : view),
    ),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
    http.get(endpoint('/me/daemon'), () =>
      HttpResponse.json<EnvironmentView>(
        connected
          ? connectedEnvironment
          : {
              ...connectedEnvironment,
              connection: 'unconfirmed',
              pendingPairing: { kind: 'initial', phase: 'connecting' },
              tcExecution: { state: 'blocked', reason: 'pairing_pending' },
            },
      ),
    ),
  )
  approvals(() => {
    approved = true
    return HttpResponse.json(approvedResult)
  })
  const first = showRoute(`/daemon/connect?request=${requestId}`)
  if (button) await first.input.click(await screen.findByRole('button', { name: button }))
  await waitFor(() => expect(first.router.state.location.pathname).toBe('/'))
  expect(await screen.findByRole('button', { name: '실행 환경 · 연결 중' })).toBeVisible()
  expect(screen.queryByText(message)).not.toBeInTheDocument()

  connected = true
  await act(() => vi.advanceTimersByTimeAsync(2000))
  expect(await screen.findByText(message)).toBeVisible()
  first.view.unmount()
  act(() => {
    toast.dismiss()
  })

  showRoute('/')
  expect(await screen.findByRole('heading', { name: '시작 체크리스트' })).toBeVisible()
  await act(() => new Promise((resolve) => setTimeout(resolve, 0)))
  expect(screen.queryByText(message)).not.toBeInTheDocument()
})

test('자동 승인의 응답을 잃은 뒤 새로 고침해도 다시 자동으로 보내지 않고 확인 화면을 보인다', async () => {
  server.use(http.get(pairingPath, () => HttpResponse.json(unasked)))
  const bodies = approvals(() => HttpResponse.error())
  const first = showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('이 PC에 다시 로그인할까요?')).toBeVisible()
  first.view.unmount()

  // 새 문서다. 탭의 저장소만 남는다.
  showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('이 PC에 다시 로그인할까요?')).toBeVisible()
  await act(() => new Promise((resolve) => setTimeout(resolve, 50)))
  expect(bodies).toHaveLength(1)
})

test('캐시에 남은 상태로는 떠나지 않고 다시 읽은 끝난 연결은 연결 화면에 남는다', async () => {
  const gone = holdResponse()
  server.use(
    http.get(pairingPath, async () => {
      await gone.pending
      return HttpResponse.json(progress({ phase: 'disconnected', expiresAt: null, generation: 1 }))
    }),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(
    pairingQuery(user.id, requestId).queryKey,
    progress({ phase: 'activated', expiresAt: null, generation: 1 }),
  )
  sessionStorage.setItem('qarness-web:tab-user', user.id)
  const { router } = renderRoute(`/daemon/connect?request=${requestId}`, client)

  expect(await screen.findByText('연결 요청을 확인하는 중')).toBeVisible()
  gone.release()
  expect(await screen.findByText('이 PC의 연결은 끝났습니다')).toBeVisible()
  expect(router.state.location.pathname).toBe('/daemon/connect')
})

test('끝난 요청의 주소를 다시 열면 화면만 옮기고 연결 알림과 닫은 안내를 되살리지 않는다', async () => {
  captureForms()
  onTestFinished(() => {
    toast.dismiss()
  })
  let finished = false
  server.use(
    http.get(pairingPath, () =>
      HttpResponse.json(
        finished
          ? progress({
              phase: 'activated',
              kind: 'replacement',
              replaces: 'other_device',
              previousName: 'QA-MacBook',
              expiresAt: null,
              generation: 2,
            })
          : prompt({
              kind: 'replacement',
              replaces: 'other_device',
              previousDevice: previousDevice('QA-MacBook'),
              generation: 1,
            }),
      ),
    ),
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
    http.get(endpoint('/me/daemon'), () => HttpResponse.json(connectedEnvironment)),
  )
  const forms = approvals(() => HttpResponse.json(approvedResult))
  const approving = showRoute(`/daemon/connect?request=${requestId}`)
  await approving.input.click(await screen.findByRole('button', { name: '바꾸기' }))
  await waitFor(() => expect(forms).toHaveLength(1))
  approving.view.unmount()

  // 콜백에서 돌아온 새 문서가 곧바로 연결 완료를 읽는다.
  finished = true
  const returned = showRoute(`/daemon/connect?request=${requestId}`)
  expect(await screen.findByText('PC가 연결됐습니다.')).toBeVisible()
  await returned.input.click(screen.getByRole('button', { name: '이전 PC 안내 닫기' }))
  returned.view.unmount()
  act(() => {
    toast.dismiss()
  })

  // 같은 탭에서 다시 열고, 저장소가 빈 새 탭처럼 한 번 더 연다.
  for (const newTab of [false, true]) {
    if (newTab) sessionStorage.clear()
    const again = showRoute(`/daemon/connect?request=${requestId}`)
    await waitFor(() => expect(again.router.state.location.pathname).toBe('/'))
    expect(await screen.findByRole('button', { name: '실행 환경 · 슬롯 미확인' })).toBeVisible()
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)))
    expect(screen.queryByText('PC가 연결됐습니다.')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '이전 PC 안내 닫기' })).not.toBeInTheDocument()
    again.view.unmount()
  }
})
