/// <reference types="node" />

import '@testing-library/jest-dom/vitest'

import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, describe, expect, test, vi } from 'vitest'

import type { ContractError, CurrentUser } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { holdResponse } from '@/test/hold-response'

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
const server = setupServer()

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

test('세션 조회 실패에서 다시 시도하면 한 번만 조회하고 성공하면 로그인으로 간다', async () => {
  let requests = 0
  let succeed = false
  const response = holdResponse()
  server.use(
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
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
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

    await click(local)
    expect(writeText).toHaveBeenCalledExactlyOnceWith(
      'docker compose -f deploy/compose.local.yml exec controller qarness users create --role admin --email owner@example.org',
    )
    expect(screen.getByRole('button', { name: '복사됨, 로컬 Compose' })).toBeVisible()
    expect(screen.getByRole('button', { name: '명령 복사, Fly.io' })).toBeVisible()
    expect(screen.getByRole('status')).toHaveTextContent('명령을 복사했습니다.')

    vi.advanceTimersByTime(1500)
    expect(screen.getByRole('button', { name: '명령 복사, 로컬 Compose' })).toBeVisible()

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
})
