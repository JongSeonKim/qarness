/// <reference types="node" />

import '@testing-library/jest-dom/vitest'

import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, describe, expect, test, vi } from 'vitest'

import { tabUser } from '@/api/accounts'
import type { ContractError, CurrentUser } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { holdResponse } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'
import { renderRoute } from '@/test/render-route'

const endpoint = (path: string) => `*/api/v1/console${path}`
const admin: CurrentUser = {
  id: '2bfb72c0-e61f-434a-b00a-afc512a1c1c9',
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}
const server = setupServer(inboxHandler, workloadHandler, environmentHandler)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  sessionStorage.clear()
  localStorage.clear()
  server.resetHandlers()
  Reflect.deleteProperty(navigator, 'clipboard')
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

test('첫 세션 조회와 다시 시도에 답이 없으면 기다림을 끝내고 다시 시도할 수 있다', async ({ onTestFinished }) => {
  let deadline = new AbortController()
  const timeout = vi.spyOn(AbortSignal, 'timeout').mockImplementation(() => deadline.signal)
  onTestFinished(() => timeout.mockRestore())
  server.use(http.get(endpoint('/me'), () => delay('infinite')))
  const { input } = renderRoute('/login')

  await screen.findByText('세션 확인 중')
  deadline.abort(new DOMException('', 'TimeoutError'))
  expect(await screen.findByRole('heading', { name: '서버 상태를 확인할 수 없습니다' })).toBeVisible()
  const retry = screen.getByRole('button', { name: '다시 시도' })
  deadline = new AbortController()
  await input.click(retry)
  await screen.findByText('세션 확인 중')
  deadline.abort(new DOMException('', 'TimeoutError'))
  await screen.findByText('서버 연결을 확인하세요.')
  expect(retry).toBeEnabled()
})

test('이미 확인한 세션을 다시 읽다 시간이 지나면 마지막 화면을 유지한다', async ({ onTestFinished }) => {
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
    http.get(endpoint('/me'), () => HttpResponse.json(admin)),
  )
  const { client } = renderRoute('/login')
  const home = await screen.findByRole('heading', { name: '홈' })
  const deadline = new AbortController()
  const timeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(deadline.signal)
  onTestFinished(() => timeout.mockRestore())
  server.use(http.get(endpoint('/me'), () => delay('infinite')))
  await act(async () => {
    const pending = client.refetchQueries({ queryKey: ['console-session'] })
    deadline.abort(new DOMException('', 'TimeoutError'))
    await pending
  })
  expect(home).toBeVisible()
})

test('세션 조회 실패에서 다시 시도하면 한 번만 조회하고 성공하면 홈으로 간다', async () => {
  let requests = 0
  let succeed = false
  const response = holdResponse()
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
    http.get(endpoint('/me'), async () => {
      requests += 1
      if (!succeed) {
        return HttpResponse.json<ContractError>(
          { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
          { status: 503 },
        )
      }
      await response.pending
      return HttpResponse.json(admin)
    }),
  )
  const router = makeRouter(createMemoryHistory({ initialEntries: ['/login'] }))
  const input = userEvent.setup()
  render(
    <StrictMode>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )

  expect(await screen.findByRole('heading', { name: '서버 상태를 확인할 수 없습니다' })).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('서버 연결을 확인하세요.')
  const retry = screen.getByRole('button', { name: '다시 시도' })
  const before = requests
  succeed = true
  await input.click(retry)
  await waitFor(() => expect(requests).toBe(before + 1))
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('세션 확인 중'))
  expect(retry).toBeEnabled()
  expect(retry).toHaveFocus()

  await input.click(retry)
  expect(requests).toBe(before + 1)
  response.release()
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  expect(tabUser()).toBe(admin.id)
})

test('세션을 성공한 뒤 재조회가 실패하면 다시 시도를 두 번 눌러도 요청은 한 번만 늘어난다', async () => {
  let requests = 0
  let phase: 'success' | 'fail' | 'pending' = 'success'
  const response = holdResponse()
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
    http.get(endpoint('/me'), async () => {
      requests += 1
      if (phase === 'fail') {
        return HttpResponse.json<ContractError>(
          { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
          { status: 503 },
        )
      }
      if (phase === 'pending') await response.pending
      return HttpResponse.json(admin)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: ['/login'] }))
  const input = userEvent.setup()
  render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  phase = 'fail'
  await act(async () => {
    await client.refetchQueries()
  })
  expect(await screen.findByRole('heading', { name: '서버 상태를 확인할 수 없습니다' })).toBeVisible()
  const retry = screen.getByRole('button', { name: '다시 시도' })
  const before = requests
  phase = 'pending'
  await input.click(retry)
  await waitFor(() => expect(requests).toBe(before + 1))
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('세션 확인 중'))
  await input.click(retry)
  expect(requests).toBe(before + 1)
  response.release()
  expect(await screen.findByRole('heading', { name: '홈' })).toBeVisible()
  expect(tabUser()).toBe(admin.id)
})

function loadStaticPage(file: string) {
  const html = readFileSync(join(process.cwd(), 'public', file), 'utf8')
  const page = new DOMParser().parseFromString(html, 'text/html')
  document.title = page.title
  document.head.innerHTML = page.head.innerHTML
  document.body.className = page.body.className
  document.body.innerHTML = page.body.innerHTML
  for (const script of Array.from(document.body.querySelectorAll('script'))) {
    const executable = document.createElement('script')
    for (const { name, value } of Array.from(script.attributes)) executable.setAttribute(name, value)
    executable.textContent = script.textContent
    script.replaceWith(executable)
  }
}

function setClipboard(value: unknown) {
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value })
}

async function click(button: HTMLElement) {
  fireEvent.click(button)
  await Promise.resolve()
  await Promise.resolve()
}

describe('관리자 안내 정적 페이지', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  test('두 버튼이 각자의 명령을 복사하고 1.5초 뒤 돌아오며 성공 알림을 보여 준다', async () => {
    vi.useFakeTimers()
    const writeText = vi.fn().mockResolvedValue(undefined)
    setClipboard({ writeText })
    loadStaticPage('admin-required.html')
    const local = screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })
    expect(screen.getByRole('button', { name: '명령 복사, Fly.io' })).toBeVisible()
    expect(screen.getByRole('status')).toHaveTextContent('')

    const copyIcon = local.querySelector('[data-icon="copy"]')
    const checkIcon = local.querySelector('[data-icon="check"]')
    expect(copyIcon).toBeVisible()
    expect(checkIcon).not.toBeVisible()
    await click(local)
    expect(writeText).toHaveBeenCalledExactlyOnceWith(
      'docker compose -f deploy/compose.local.yml exec controller qarness users create --role admin --email owner@example.org',
    )
    expect(screen.getByRole('button', { name: '복사됨, 로컬 Compose' })).toBeVisible()
    expect(within(local).getByText('복사됨')).toBeVisible()
    expect(within(local).queryByText('명령 복사')).toBeNull()
    expect(copyIcon).not.toBeVisible()
    expect(checkIcon).toBeVisible()
    expect(screen.getByRole('button', { name: '명령 복사, Fly.io' })).toBeVisible()
    expect(screen.getByRole('status')).toHaveTextContent('명령을 복사했습니다.')

    vi.advanceTimersByTime(1499)
    expect(screen.getByRole('button', { name: '복사됨, 로컬 Compose' })).toBeVisible()
    expect(within(local).getByText('복사됨')).toBeVisible()
    expect(copyIcon).not.toBeVisible()
    expect(checkIcon).toBeVisible()
    vi.advanceTimersByTime(1)
    expect(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })).toBeVisible()
    expect(within(local).getByText('명령 복사')).toBeVisible()
    expect(copyIcon).toBeVisible()
    expect(checkIcon).not.toBeVisible()

    await click(screen.getByRole('button', { name: '명령 복사, Fly.io' }))
    expect(writeText).toHaveBeenLastCalledWith(
      'fly ssh console -a <앱> --pty -C "qarness users create --role admin --email owner@example.org"',
    )
    expect(screen.getByRole('button', { name: '복사됨, Fly.io' })).toBeVisible()
    expect(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })).toBeVisible()
    expect(screen.getByRole('status')).toHaveTextContent('명령을 복사했습니다.')
  })

  test('복사가 거절되면 직접 복사 안내를 남기고 버튼을 바꾸지 않는다', async () => {
    vi.useFakeTimers()
    const writeText = vi.fn().mockRejectedValue(new Error('denied'))
    setClipboard({ writeText })
    loadStaticPage('admin-required.html')

    await click(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' }))
    expect(writeText).toHaveBeenCalledOnce()
    expect(screen.getByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
    expect(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })).toBeVisible()
    expect(screen.getByRole('button', { name: '명령 복사, Fly.io' })).toBeVisible()
    vi.advanceTimersByTime(10000)
    expect(screen.getByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
  })

  test('navigator.clipboard가 없는 HTTP 연결에서도 직접 복사 안내를 보여 준다', async () => {
    setClipboard(undefined)
    loadStaticPage('admin-required.html')

    await click(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' }))
    expect(screen.getByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
    expect(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })).toBeVisible()
    expect(screen.getByRole('button', { name: '명령 복사, Fly.io' })).toBeVisible()
  })

  test('연달아 복사해도 앞선 타이머가 뒤의 표시를 지우지 않는다', async () => {
    vi.useFakeTimers()
    const writeText = vi.fn().mockResolvedValue(undefined)
    setClipboard({ writeText })
    loadStaticPage('admin-required.html')
    const local = screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })

    await click(local)
    vi.advanceTimersByTime(1000)
    await click(local)

    vi.advanceTimersByTime(500)
    expect(screen.getByRole('button', { name: '복사됨, 로컬 Compose' })).toBeVisible()
    expect(screen.getByRole('status')).toHaveTextContent('명령을 복사했습니다.')

    vi.advanceTimersByTime(2500)
    expect(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })).toBeVisible()
    expect(screen.getByRole('status')).toHaveTextContent('명령을 복사했습니다.')

    vi.advanceTimersByTime(999)
    expect(screen.getByRole('status')).toHaveTextContent('명령을 복사했습니다.')
    vi.advanceTimersByTime(1)
    expect(screen.getByRole('status')).toHaveTextContent('')
  })

  test('늦게 끝난 첫 복사는 두 번째 복사의 실패 안내를 덮어쓰지 않는다', async () => {
    vi.useFakeTimers()
    let resolveFirst!: () => void
    const first = new Promise<void>((resolve) => {
      resolveFirst = resolve
    })
    const writeText = vi.fn().mockReturnValueOnce(first).mockRejectedValueOnce(new Error('denied'))
    setClipboard({ writeText })
    loadStaticPage('admin-required.html')
    const local = screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })
    const fly = screen.getByRole('button', { name: '명령 복사, Fly.io' })

    await click(local)
    await click(fly)
    expect(screen.getByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
    expect(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })).toBeVisible()
    expect(screen.getByRole('button', { name: '명령 복사, Fly.io' })).toBeVisible()

    resolveFirst()
    await Promise.resolve()
    await Promise.resolve()
    expect(screen.getByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
    expect(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })).toBeVisible()
    expect(screen.getByRole('button', { name: '명령 복사, Fly.io' })).toBeVisible()
  })

  test('성공 직후 같은 버튼이 실패하면 버튼이 명령 복사로 돌아와 있다', async () => {
    vi.useFakeTimers()
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('denied'))
    setClipboard({ writeText })
    loadStaticPage('admin-required.html')
    const local = screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })
    const copyIcon = local.querySelector('[data-icon="copy"]')
    const checkIcon = local.querySelector('[data-icon="check"]')

    await click(local)
    expect(screen.getByRole('button', { name: '복사됨, 로컬 Compose' })).toBeVisible()
    expect(within(local).getByText('복사됨')).toBeVisible()
    await click(local)
    expect(screen.getByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
    expect(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })).toBeVisible()
    expect(within(local).getByText('명령 복사')).toBeVisible()
    expect(copyIcon).toBeVisible()
    expect(checkIcon).not.toBeVisible()
    vi.advanceTimersByTime(1500)
    expect(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })).toBeVisible()
    expect(screen.getByRole('status')).toHaveTextContent('명령을 선택해 직접 복사하세요.')
  })
})
