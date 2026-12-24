import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, expect, test, vi } from 'vitest'

import type { ApprovalPrompt, ContractError, CurrentUser, DeviceCode, LoginResult, PairingRef } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { clickTwiceBeforeRender } from '@/test/click-twice-before-render'
import { environmentHandler } from '@/test/environment'
import { holdRequest } from '@/test/hold-response'

const endpoint = (path: string) => `*/api/v1/console${path}`
const codePath = endpoint('/daemon/device-code')
const pairingId = '00000000-0000-4000-8000-000000000012'
const user: CurrentUser = {
  id: '2bfb72c0-e61f-434a-b00a-afc512a1c1c9',
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}
const prompt: ApprovalPrompt = {
  phase: 'awaiting_approval',
  kind: 'initial',
  name: '모의 · default',
  os: 'macos',
  arch: 'arm64',
  checkedAt: '2026-12-24T13:55:00.000Z',
  createdAt: '2026-12-24T13:55:00.000Z',
  expiresAt: '2026-12-24T14:00:00.000Z',
  generation: 0,
  previousDevice: null,
  replaces: null,
  running: 0,
  waiting: 0,
  reviewing: 0,
  waitingReview: 0,
}
const notFound = '연결 요청을 찾을 수 없습니다. 코드를 확인하거나 PC에서 다시 시작하세요.'

const server = setupServer(
  environmentHandler,
  http.get(endpoint('/me'), () => HttpResponse.json(user)),
  http.get(endpoint(`/daemon/pairings/${pairingId}`), () => HttpResponse.json(prompt)),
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

function showEntry({ tabUserSeed = true }: { tabUserSeed?: boolean } = {}) {
  if (tabUserSeed) sessionStorage.setItem('qarness-web:tab-user', user.id)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: ['/daemon/connect'] }))
  const input = userEvent.setup()
  render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { client, input, router }
}

const codeInput = () => screen.findByRole('textbox', { name: '기기 코드' })
const nextButton = () => screen.getByRole('button', { name: '다음' })

function failure(code: string, status: number, headers?: Record<string, string>) {
  return HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status, headers })
}

test('소문자·공백·하이픈 없는 코드를 정리해 보내고 같은 탭에서 확인 화면을 열며 코드는 남기지 않는다', async () => {
  const bodies: DeviceCode[] = []
  server.use(
    http.post(codePath, async ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(user.id)
      bodies.push((await request.json()) as DeviceCode)
      return HttpResponse.json<PairingRef>({ pairingId })
    }),
  )
  const logs = (['log', 'info', 'warn', 'error', 'debug'] as const).map((method) => vi.spyOn(console, method))
  const { client, input, router } = showEntry()
  const field = await codeInput()
  await input.click(field)
  await input.paste('  mnpq rstv ')
  await input.keyboard('{Enter}')

  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
  expect(bodies).toEqual([{ userCode: 'MNPQ-RSTV' }])
  expect(router.state.location.pathname).toBe('/daemon/connect')
  expect(new URLSearchParams(router.state.location.searchStr).get('request')).toBe(pairingId)
  const kept = JSON.stringify([
    router.state.location,
    { ...sessionStorage },
    { ...localStorage },
    client
      .getQueryCache()
      .getAll()
      .map((query) => [query.queryKey, query.state.data]),
    client
      .getMutationCache()
      .getAll()
      .map((mutation) => mutation.state.variables),
    logs.flatMap((log) => log.mock.calls),
  ])
  expect(kept).not.toMatch(/mnpq|rstv/i)
  logs.forEach((log) => log.mockRestore())
})

test.each([
  { typed: '', shown: '', message: '기기 코드를 입력하세요.' },
  { typed: ' - ', shown: '', message: '기기 코드를 입력하세요.' },
  { typed: 'bcdf', shown: 'BCDF', message: notFound },
  { typed: 'aeiouaei', shown: 'AEIO-UAEI', message: notFound },
  { typed: 'BCDF-GHJK-extra', shown: 'BCDFGHJKEXTRA', message: notFound },
])('형식이 틀린 입력 「$typed」은 보내지 않고 자르지 않은 채 입력칸 오류로 알린다', async (item) => {
  const { input } = showEntry()
  const field = await codeInput()
  if (item.typed) await input.type(field, item.typed)
  await input.click(nextButton())
  expect(screen.getByRole('alert')).toHaveTextContent(item.message)
  expect(field).toHaveValue(item.shown)
  expect(field).toHaveAttribute('aria-invalid', 'true')
  expect(field).toHaveFocus()
})

test.each([
  { code: 'NOT_FOUND', status: 404, message: notFound, invalid: true },
  {
    code: 'WRONG_OWNER',
    status: 403,
    message: `다른 계정의 PC입니다. 지금 ${user.email} 계정입니다. 이 PC를 연결한 계정으로 로그인하세요.`,
    invalid: true,
  },
  {
    code: 'PAIRING_EXPIRED',
    status: 409,
    message: '연결 요청의 기한이 지났습니다. PC에서 연결을 다시 시작하세요.',
    invalid: true,
  },
  { code: 'UNAVAILABLE', status: 503, message: '서버 상태를 확인할 수 없습니다', invalid: false },
  { code: null, status: 0, message: '요청을 완료하지 못했습니다. 다시 시도하세요.', invalid: false },
])('코드 입력의 $status 응답은 코드를 둔 채 안내하고 고치면 안내를 지운다', async (item) => {
  server.use(http.post(codePath, () => (item.code ? failure(item.code, item.status) : HttpResponse.error())))
  const { input, router } = showEntry()
  const field = await codeInput()
  await input.type(field, 'bcdfghjk')
  await input.click(nextButton())
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(item.message))
  expect(field).toHaveValue('BCDF-GHJK')
  expect(field).toHaveFocus()
  expect(field.getAttribute('aria-invalid')).toBe(item.invalid ? 'true' : null)
  expect(router.state.location.searchStr).toBe('')
  await input.type(field, '{Backspace}')
  expect(screen.getByRole('alert')).toBeEmptyDOMElement()
  expect(field).not.toHaveAttribute('aria-invalid')
})

test('횟수를 넘으면 Retry-After 동안 다음을 끄고 남은 초만 화면에서 줄이며 낭독 문장은 처음 그대로다', async () => {
  let calls = 0
  server.use(
    http.post(codePath, () => {
      calls += 1
      return failure('RATE_LIMITED', 429, { 'Retry-After': '3' })
    }),
  )
  showEntry()
  const field = await codeInput()
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
  fireEvent.change(field, { target: { value: 'bcdfghjk' } })
  fireEvent.click(nextButton())

  const first = '입력 횟수를 넘었습니다. 3초 뒤 다시 입력하세요.'
  // vi.waitFor는 가짜 타이머를 조금씩 넘기며 응답을 기다린다.
  await vi.waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(first))
  const visible = () => document.querySelector('p[aria-hidden="true"]')
  expect(visible()).toHaveTextContent(first)
  expect(nextButton()).toBeDisabled()
  expect(field).toHaveValue('BCDF-GHJK')
  expect(field).not.toHaveAttribute('aria-invalid')
  expect(field).toHaveFocus()

  await act(() => vi.advanceTimersByTimeAsync(1000))
  expect(visible()).toHaveTextContent('입력 횟수를 넘었습니다. 2초 뒤 다시 입력하세요.')
  expect(screen.getByRole('alert')).toHaveTextContent(first)
  fireEvent.change(field, { target: { value: 'BCDF-GHJL' } })
  fireEvent.submit(field.closest('form')!)
  expect(screen.getByRole('alert')).toHaveTextContent(first)
  expect(calls).toBe(1)

  await act(() => vi.advanceTimersByTimeAsync(2000))
  expect(nextButton()).toBeEnabled()
  expect(visible()).toBeNull()
  expect(screen.getByRole('alert')).toBeEmptyDOMElement()
  expect(field).toHaveValue('BCDF-GHJL')
})

test('처리 중에 다시 눌러도 코드는 한 번만 보낸다', async () => {
  const held = holdRequest()
  let calls = 0
  server.use(
    http.post(codePath, async () => {
      calls += 1
      await held.waitForRelease()
      return HttpResponse.json<PairingRef>({ pairingId })
    }),
  )
  const { input } = showEntry()
  await input.type(await codeInput(), 'bcdfghjk')
  clickTwiceBeforeRender(nextButton())
  await held.started
  expect(nextButton()).toHaveAttribute('aria-disabled', 'true')
  held.release()
  expect(await screen.findByText('이 PC를 연결할까요?')).toBeVisible()
  expect(calls).toBe(1)
})

test('응답 전에 다른 화면으로 옮기면 늦게 온 성공이 확인 화면으로 끌어오지 않는다', async () => {
  const held = holdRequest()
  server.use(
    http.post(codePath, async () => {
      await held.waitForRelease()
      return HttpResponse.json<PairingRef>({ pairingId })
    }),
    http.get(endpoint('/public-help'), () => HttpResponse.error()),
  )
  const { input, router } = showEntry()
  await input.type(await codeInput(), 'bcdfghjk')
  await input.click(nextButton())
  await held.started
  await input.click(screen.getByRole('link', { name: '연결이 안 될 때' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/settings/help'))
  held.release()
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50))
  })
  expect(router.state.location.pathname).toBe('/settings/help')
})

test('로그인하지 않은 채 연 코드 입력은 로그인과 필수 암호 변경 뒤 같은 주소로 돌아온다', async () => {
  let state: 'anonymous' | 'restricted' | 'full' = 'anonymous'
  server.use(
    http.get(endpoint('/me'), () => {
      if (state === 'full') return HttpResponse.json(user)
      return state === 'anonymous' ? failure('SESSION_EXPIRED', 401) : failure('PASSWORD_CHANGE_REQUIRED', 403)
    }),
    http.post(endpoint('/login'), () => {
      state = 'restricted'
      return HttpResponse.json<LoginResult>({ userId: user.id, mustChangePassword: true })
    }),
    http.put(endpoint('/me/password'), () => {
      state = 'full'
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { input, router } = showEntry({ tabUserSeed: false })
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  await input.type(screen.getByLabelText('이메일'), user.email)
  await input.type(screen.getByLabelText('암호'), 'fixture-pass')
  await input.click(screen.getByRole('button', { name: '로그인' }))
  expect(await screen.findByRole('heading', { name: '암호 바꾸기' })).toBeVisible()
  await input.type(screen.getByLabelText('새 암호', { exact: true }), 'NewPass2026')
  await input.type(screen.getByLabelText('새 암호 확인'), 'NewPass2026')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await codeInput()).toBeVisible()
  expect(router.state.location.pathname).toBe('/daemon/connect')
})

test.each([
  { code: 'SESSION_EXPIRED', status: 401 },
  { code: 'FORBIDDEN', status: 403 },
])('코드를 보낼 때 $code면 세션을 다시 읽어 같은 주소의 로그인 화면으로 바꾼다', async ({ code, status }) => {
  let signedOut = false
  server.use(
    http.get(endpoint('/me'), () => {
      if (!signedOut) return HttpResponse.json(user)
      return code === 'SESSION_EXPIRED'
        ? failure(code, status)
        : HttpResponse.json({ ...user, id: '8cb48973-03fd-46ba-a072-37c76f67d5cb' })
    }),
    http.post(codePath, () => {
      signedOut = true
      return failure(code, status)
    }),
  )
  const { input, router } = showEntry()
  await input.type(await codeInput(), 'bcdfghjk')
  await input.click(nextButton())
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(router.state.location.pathname).toBe('/daemon/connect')
})

test('수학 기호 마이너스로 붙여 넣은 코드도 정리해 보낸다', async () => {
  const bodies: DeviceCode[] = []
  server.use(
    http.post(codePath, async ({ request }) => {
      bodies.push((await request.json()) as DeviceCode)
      return HttpResponse.json<PairingRef>({ pairingId })
    }),
  )
  const { input } = showEntry()
  await input.click(await codeInput())
  await input.paste('MNPQ\u2212RSTV')
  await input.keyboard('{Enter}')
  await waitFor(() => expect(bodies).toEqual([{ userCode: 'MNPQ-RSTV' }]))
})

test('조합 중인 Enter로는 보내지 않는다', async () => {
  const sent = vi.fn()
  server.use(
    http.post(codePath, () => {
      sent()
      return HttpResponse.json<PairingRef>({ pairingId })
    }),
  )
  const { input } = showEntry()
  const field = await codeInput()
  await input.type(field, 'bcdfghjk')
  fireEvent.compositionStart(field)
  expect(fireEvent.keyDown(field, { key: 'Enter', isComposing: true })).toBe(false)
  fireEvent.submit(field.closest('form')!)
  expect(screen.getByRole('alert')).toBeEmptyDOMElement()
  expect(sent).not.toHaveBeenCalled()
  fireEvent.compositionEnd(field)
  await input.click(nextButton())
  await waitFor(() => expect(sent).toHaveBeenCalledOnce())
})

test('남은 시간이 없는 횟수 초과는 초를 세지 않고 알리며 다시 보낼 수 있다', async () => {
  server.use(http.post(codePath, () => failure('RATE_LIMITED', 429)))
  const { input } = showEntry()
  await input.type(await codeInput(), 'bcdfghjk')
  await input.click(nextButton())
  await waitFor(() =>
    expect(screen.getByRole('alert')).toHaveTextContent('입력 횟수를 넘었습니다. 잠시 뒤 다시 입력하세요.'),
  )
  expect(nextButton()).toBeEnabled()
})

test('다른 계정의 PC면 로그아웃하고 같은 주소에서 다시 로그인해 코드 입력으로 돌아온다', async () => {
  let signedIn = true
  server.use(
    http.get(endpoint('/me'), () => (signedIn ? HttpResponse.json(user) : failure('SESSION_EXPIRED', 401))),
    http.post(codePath, () => failure('WRONG_OWNER', 403)),
    http.delete(endpoint('/session'), () => {
      signedIn = false
      return new HttpResponse(null, { status: 204 })
    }),
    http.post(endpoint('/login'), () => {
      signedIn = true
      return HttpResponse.json({ userId: user.id, mustChangePassword: false })
    }),
  )
  const { input, router } = showEntry()
  await input.type(await codeInput(), 'bcdfghjk')
  await input.click(nextButton())
  await input.click(await screen.findByRole('button', { name: '로그아웃하고 다른 계정으로 로그인' }))
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(router.state.location.pathname).toBe('/daemon/connect')

  await input.type(screen.getByLabelText('이메일'), user.email)
  await input.type(screen.getByLabelText('암호'), 'fixture-pass')
  await input.click(screen.getByRole('button', { name: '로그인' }))
  expect(await codeInput()).toHaveValue('')
})

test('계정 바꾸기를 연달아 눌러도 로그아웃은 한 번이고, 실패하면 알리고 다시 할 수 있다', async () => {
  let signOuts = 0
  let refused = true
  server.use(
    http.post(codePath, () => failure('WRONG_OWNER', 403)),
    http.delete(endpoint('/session'), () => {
      signOuts += 1
      return refused ? failure('UNAVAILABLE', 503) : new HttpResponse(null, { status: 204 })
    }),
  )
  const { input } = showEntry()
  await input.type(await codeInput(), 'bcdfghjk')
  await input.click(nextButton())

  const leave = await screen.findByRole('button', { name: '로그아웃하고 다른 계정으로 로그인' })
  clickTwiceBeforeRender(leave)
  expect(await screen.findByText('로그아웃하지 못했습니다. 다시 시도하세요.')).toBeVisible()
  expect(signOuts).toBe(1)

  refused = false
  await input.click(leave)
  await waitFor(() => expect(signOuts).toBe(2))
})
