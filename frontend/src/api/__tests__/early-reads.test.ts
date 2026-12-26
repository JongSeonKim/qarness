import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest'

import type { ProjectView } from '@/api/schema.gen'
import { owner } from '@/test/account'
import { refusal } from '@/test/contract-error'
import { holdRequest } from '@/test/hold-response'
import { runIndexScript } from '@/test/index-html'

import { consoleRequest, login, me, resetTabUserPage, tabUser } from '../accounts'

const endpoint = (path: string) => `*/api/v1/console${path}`
const other = { ...owner, id: '8cb48973-03fd-46ba-a072-37c76f67d5cb', email: 'other@example.org' }
const server = setupServer()
/** 받은 요청이다. 프로젝트는 함께 보낸 계정을 적는다. */
let sent: string[]
let session = owner

const readMe = () => me(new AbortController().signal)
const readProjects = () => consoleRequest<ProjectView[]>('/projects', 'GET')
/** 이미 로그인한 탭을 새로 고친 상태다. */
function signedIn() {
  sessionStorage.setItem('qarness-web:tab-user', owner.id)
  localStorage.setItem('qarness-web:session-user', owner.id)
}

beforeAll(() => server.listen({ onUnhandledFrame: 'error' }))
beforeEach(() => {
  sent = []
  session = owner
  resetTabUserPage()
  server.use(
    http.get(endpoint('/me'), () => {
      sent.push('/me')
      return HttpResponse.json(session)
    }),
    // 서버는 탭의 계정이 세션과 다른 조회를 거절한다.
    http.get(endpoint('/projects'), ({ request }) => {
      const user = request.headers.get('X-QA-User')
      sent.push(`/projects ${user}`)
      return user === session.id ? HttpResponse.json([]) : refusal('SESSION_EXPIRED', 401)
    }),
    http.post(endpoint('/login'), () => HttpResponse.json({ userId: session.id, mustChangePassword: false })),
  )
})
afterEach(() => {
  vi.restoreAllMocks()
  delete window.earlyReads
  sessionStorage.clear()
  localStorage.clear()
  server.resetHandlers()
  vi.useRealTimers()
  window.history.replaceState(null, '', '/')
})
afterAll(() => server.close())

test('먼저 보낸 세션과 프로젝트의 답을 첫 조회가 한 번만 쓰고 다음부터는 새로 읽는다', async () => {
  signedIn()
  runIndexScript()
  expect(await readMe()).toEqual(owner)
  expect(await readProjects()).toEqual([])
  expect(sent).toEqual(['/me', `/projects ${owner.id}`])

  await readMe()
  await readProjects()
  expect(sent).toEqual(['/me', `/projects ${owner.id}`, '/me', `/projects ${owner.id}`])
})

test('새 탭도 이 브라우저에서 확인한 계정으로 프로젝트를 먼저 읽는다', async () => {
  await readMe()
  sessionStorage.clear()
  resetTabUserPage()
  sent = []

  runIndexScript()
  await readMe()
  await readProjects()
  expect(sent).toEqual(['/me', `/projects ${owner.id}`])
})

test('다른 탭에서 계정을 바꿨으면 새 탭은 새 계정의 프로젝트를 다시 읽는다', async () => {
  await readMe()
  sessionStorage.clear()
  resetTabUserPage()
  sent = []
  session = other

  runIndexScript()
  await readMe()
  expect(tabUser()).toBe(other.id)
  expect(await readProjects()).toEqual([])
  expect(sent).toEqual(['/me', `/projects ${owner.id}`, `/projects ${other.id}`])
})

test.each([
  ['다른 계정', () => HttpResponse.json(other)],
  ['만료', () => refusal('SESSION_EXPIRED', 401)],
  ['암호 변경 필요', () => refusal('PASSWORD_CHANGE_REQUIRED', 403)],
  ['서버 오류', () => refusal('UNAVAILABLE', 503)],
])('세션 조회의 답이 %s이면 먼저 읽은 프로젝트를 쓰지 않는다', async (_, answer) => {
  signedIn()
  server.use(http.get(endpoint('/me'), answer, { once: true }))
  runIndexScript()
  await readMe().catch(() => undefined)

  await login({ email: owner.email, password: 'fixture-pass' })
  sent = []
  await readProjects()
  expect(sent).toEqual([`/projects ${owner.id}`])
})

test.each([
  ['앱이 읽기 전에', false],
  ['답을 기다리는 동안', true],
])('%s 다른 탭에서 계정을 바꿨으면 먼저 보낸 두 답을 버리고 세션부터 새로 읽는다', async (_, waiting) => {
  await readMe()
  const held = holdRequest()
  server.use(
    http.get(
      endpoint('/me'),
      async () => {
        if (waiting) await held.waitForRelease()
        return HttpResponse.json(owner)
      },
      { once: true },
    ),
  )
  runIndexScript()
  await vi.waitFor(() => expect(sent).toContain(`/projects ${owner.id}`))
  sent = []
  const change = () => {
    session = other
    localStorage.setItem('qarness-web:session-user', other.id)
  }
  if (!waiting) change()
  const reading = readMe()
  if (waiting) change()
  held.release()

  expect(await reading).toEqual(other)
  expect(localStorage.getItem('qarness-web:session-user')).toBe(other.id)
  await expect(readProjects()).rejects.toMatchObject({ code: 'SESSION_EXPIRED' })
  expect(sent).toEqual(['/me', `/projects ${owner.id}`])
})

test('로그인하면 세션을 읽기 전에도 다른 탭이 바뀐 계정을 알 수 있다', async () => {
  await readMe()
  session = other
  await login({ email: other.email, password: 'fixture-pass' })
  expect(localStorage.getItem('qarness-web:session-user')).toBe(other.id)
})

test('저장 공간이 없어 계정을 남기지 못해도 로그인을 마치고 다른 탭에 알리며, 이전 계정은 지운다', async () => {
  await readMe()
  session = other
  // eslint-disable-next-line @typescript-eslint/unbound-method -- 아래에서 원래 저장소를 `this`로 넘겨 부른다.
  const setItem = Storage.prototype.setItem
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
    if (this === localStorage) throw new DOMException('', 'QuotaExceededError')
    setItem.call(this, key, value)
  })
  const otherTab = new BroadcastChannel('qarness-web:login')
  const notified = new Promise((resolve) => (otherTab.onmessage = (event) => resolve(event.data)))
  try {
    expect(await login({ email: other.email, password: 'fixture-pass' })).toMatchObject({ userId: other.id })
    expect(await notified).toBe(other.id)
    expect(tabUser()).toBe(other.id)
    expect(localStorage.getItem('qarness-web:session-user')).toBeNull()
  } finally {
    otherTab.close()
  }
})

test('먼저 보낸 세션 조회가 서버에 닿지 않았으면 먼저 읽은 프로젝트도 버리고 둘 다 새로 읽는다', async () => {
  signedIn()
  server.use(http.get(endpoint('/me'), () => HttpResponse.error(), { once: true }))
  runIndexScript()
  await vi.waitFor(() => expect(sent).toEqual([`/projects ${owner.id}`]))
  expect(await readMe()).toEqual(owner)
  await readProjects()
  expect(sent).toEqual([`/projects ${owner.id}`, '/me', `/projects ${owner.id}`])
})

test('먼저 읽은 프로젝트가 거절됐으면 새로 읽은 답을 쓴다', async () => {
  signedIn()
  server.use(http.get(endpoint('/projects'), () => refusal('UNAVAILABLE', 503), { once: true }))
  runIndexScript()
  await readMe()
  expect(await readProjects()).toEqual([])
  expect(sent).toEqual(['/me', `/projects ${owner.id}`])
})

test('답을 기다리다 시간이 지나면 새로 보내지 않고 끝낸다', async () => {
  signedIn()
  const held = holdRequest()
  server.use(
    http.get(
      endpoint('/me'),
      async () => {
        await held.waitForRelease()
        return HttpResponse.json(owner)
      },
      { once: true },
    ),
  )
  runIndexScript()
  await held.started
  const deadline = new AbortController()
  const reading = me(deadline.signal)
  deadline.abort(new DOMException('', 'TimeoutError'))
  await expect(reading).rejects.toMatchObject({ name: 'TimeoutError' })
  held.release()
  expect(sent.filter((path) => path === '/me')).toEqual([])

  // 다시 시도하면 세션도 프로젝트도 새로 읽는다.
  sent = []
  await readMe()
  await readProjects()
  expect(sent).toEqual(['/me', `/projects ${owner.id}`])
})

test.each([
  ['이미 받은', false],
  ['아직 기다리는', true],
])('보낸 지 10초가 지나면 %s 답을 버리고 새로 읽는다', async (_, waiting) => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  signedIn()
  const held = holdRequest()
  if (waiting) {
    server.use(
      http.get(
        endpoint('/me'),
        async () => {
          await held.waitForRelease()
          return HttpResponse.json(other)
        },
        { once: true },
      ),
    )
  }
  runIndexScript()
  await vi.waitFor(() => expect(sent).toContain(`/projects ${owner.id}`))
  sent = []
  if (!waiting) await vi.advanceTimersByTimeAsync(10_000)
  const reading = readMe()
  if (waiting) await vi.advanceTimersByTimeAsync(10_000)
  held.release()
  expect(await reading).toEqual(owner)
  await readProjects()
  expect(sent).toEqual(['/me', `/projects ${owner.id}`])
})

test.each([
  ['계정을 모르는 브라우저', '/', false],
  ['PC 연결 화면', '/daemon/connect', true],
])('%s에서는 프로젝트를 먼저 읽지 않는다', async (_, path, known) => {
  window.history.replaceState(null, '', path)
  if (known) signedIn()
  runIndexScript()
  await readMe()
  expect(sent).toEqual(['/me'])
})
