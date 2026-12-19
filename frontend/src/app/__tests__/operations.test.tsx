import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, assert, beforeAll, expect, test, vi } from 'vitest'

import type { AuditItem, AuditPage, ContractError, CurrentUser, SystemInfo } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'

const endpoint = (path: string) => `*/api/v1/console${path}`
const admin: CurrentUser = {
  id: '2bfb72c0-e61f-434a-b00a-afc512a1c1c9',
  email: 'operator@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}
const requestId = '6a0b97b4-8d73-4372-9149-ad82844a170f'
const asOf = '2026-12-17T00:00:00Z'
const audit: AuditItem = {
  id: '7e954c52-1c90-49de-8d20-63c3b25d0100',
  at: asOf,
  event: 'first_admin_created',
  source: 'server_cli',
  actorId: null,
  subjectType: 'user',
  subjectId: admin.id,
  projectId: null,
  requestId,
  outcome: 'success',
  reasonCode: null,
}
const info: SystemInfo = {
  asOf,
  state: 'ready',
  channel: 'test',
  evidenceStorage: {
    status: 'connected',
    checkedAt: asOf,
    errorCode: null,
    usedBytes: null,
    freeBytes: null,
    lastWriteAt: null,
  },
  database: {
    status: 'connected',
    checkedAt: asOf,
    errorCode: null,
    engine: 'PostgreSQL',
    engineVersion: '18.1',
    schemaRevision: '0001',
    expectedRevision: '0001',
    lastBackupAt: null,
  },
}

const server = setupServer(http.get(endpoint('/me'), () => HttpResponse.json(admin)))

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
afterEach(() => {
  cleanup()
  server.resetHandlers()
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

function showRoute(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  const input = userEvent.setup()
  render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return input
}

async function chooseOption(input: ReturnType<typeof userEvent.setup>, label: string, option: string) {
  await input.click(screen.getByRole('combobox', { name: label }))
  const listbox = await screen.findByRole('listbox', { name: label })
  await input.click(within(listbox).getByRole('option', { name: option }))
}

test('감사의 기본 기간을 유지하면서 다음 페이지를 열고 요청 ID로 전체 기간을 조회한다', async () => {
  const queries: URLSearchParams[] = []
  server.use(
    http.get(endpoint('/audit-events'), ({ request }) => {
      const query = new URL(request.url).searchParams
      queries.push(query)
      if (query.get('cursor')) {
        return HttpResponse.json<AuditPage>({
          items: [{ ...audit, id: 'b4aa07f7-3a62-40ee-99aa-5066043b4914', event: 'login' }],
          nextCursor: null,
        })
      }
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: query.has('requestId') ? null : 'next_page' })
    }),
  )

  const input = showRoute('/admin/audit')
  expect(await screen.findByText('조회 결과 1건 이상')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '더 보기' }))
  expect(await screen.findByText('조회 결과 2건')).toBeVisible()
  const [first, second] = queries
  assert(first && second)
  expect(Date.parse(first.get('to') ?? '') - Date.parse(first.get('from') ?? '')).toBe(30 * 24 * 60 * 60 * 1000)
  expect(second.get('from')).toBe(first.get('from'))
  expect(second.get('to')).toBe(first.get('to'))
  const table = within(screen.getByRole('table', { name: '감사 기록' }))
  const original = within(table.getByRole('rowheader', { name: '첫 관리자 생성' }).closest('tr')!)
  const copyButton = original.getByRole('button', { name: `요청 ID 복사 ${requestId}` })
  expect(copyButton).toHaveTextContent(/^6a0b97b4…$/)
  await input.click(copyButton)
  expect(await screen.findByText('ID를 복사했습니다.')).toBeVisible()
  expect(await navigator.clipboard.readText()).toBe(requestId)

  await input.type(screen.getByRole('textbox', { name: '요청 ID' }), requestId)
  await input.click(screen.getByRole('button', { name: '기간 지우기' }))
  const result = await screen.findByText('조회 결과 1건')
  await waitFor(() => expect(result).toHaveFocus())
  expect([...queries.at(-1)!.entries()]).toEqual([['requestId', requestId]])
})

test('감사 조회 오류와 재시도 후 빈 결과를 같은 영역에서 안내한다', async () => {
  let available = true
  server.use(
    http.get(endpoint('/audit-events'), ({ request }): HttpResponse<AuditPage | ContractError> => {
      if (!available) {
        return HttpResponse.json<ContractError>(
          { code: 'UNAVAILABLE', reason: 'Unavailable', retryable: true },
          { status: 503 },
        )
      }
      const query = new URL(request.url).searchParams
      return HttpResponse.json<AuditPage>({ items: query.has('event') ? [] : [audit], nextCursor: null })
    }),
  )

  const input = showRoute('/admin/audit')
  const region = within(await screen.findByRole('region', { name: '감사 조회 결과' }))
  expect(await region.findByText('조회 결과 1건')).toBeVisible()
  available = false
  await chooseOption(input, '이벤트', '로그인')
  await input.click(screen.getByRole('button', { name: '조회' }))
  expect(await region.findByRole('alert')).toHaveTextContent('감사 기록을 불러오지 못했습니다.')
  expect(region.queryByRole('table')).not.toBeInTheDocument()
  await waitFor(() => expect(region.getByRole('status')).toHaveFocus())

  available = true
  await input.click(region.getByRole('button', { name: '다시 시도' }))
  expect(await region.findByText('조건에 맞는 감사 기록이 없습니다.')).toBeVisible()
  expect(region.getByRole('status')).toHaveTextContent('조회 결과 0건')
})

test('감사에서 이벤트를 골랐다가 전체로 되돌리면 요청에서 조건이 빠진다', async () => {
  const queries: URLSearchParams[] = []
  server.use(
    http.get(endpoint('/audit-events'), ({ request }) => {
      queries.push(new URL(request.url).searchParams)
      return HttpResponse.json<AuditPage>({ items: [audit], nextCursor: null })
    }),
  )
  const input = showRoute('/admin/audit')
  expect(await screen.findByText('조회 결과 1건')).toBeVisible()
  await chooseOption(input, '이벤트', '로그인')
  await input.click(screen.getByRole('button', { name: '조회' }))
  await waitFor(() => expect(queries.at(-1)?.get('event')).toBe('login'))
  const countAfterEvent = queries.length
  await chooseOption(input, '이벤트', '전체')
  await input.click(screen.getByRole('button', { name: '조회' }))
  await waitFor(() => expect(queries.length).toBe(countAfterEvent + 1))
  expect(queries.at(-1)?.has('event')).toBe(false)
  expect(queries.at(-1)?.get('from')).toBeTruthy()
  expect(queries.at(-1)?.get('to')).toBeTruthy()
})

test('감사 필터 라벨을 누르면 목록을 열지 않고 선택 상자에 초점만 간다', async () => {
  server.use(
    http.get(endpoint('/audit-events'), () => HttpResponse.json<AuditPage>({ items: [audit], nextCursor: null })),
  )
  const input = showRoute('/admin/audit')
  expect(await screen.findByText('조회 결과 1건')).toBeVisible()
  const trigger = screen.getByRole('combobox', { name: '이벤트' })
  await input.click(screen.getByText('이벤트', { exact: true, selector: 'label' }))
  expect(trigger).toHaveFocus()
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
})

test('시스템 조회 권한이 사라지면 열린 카드의 정보를 지운다', async () => {
  let allow = true
  server.use(
    http.get(endpoint('/system'), () => {
      if (allow) return HttpResponse.json(info)
      return HttpResponse.json<ContractError>(
        { code: 'FORBIDDEN', reason: 'Forbidden', retryable: false },
        { status: 403 },
      )
    }),
  )

  const input = showRoute('/admin/system')
  expect(await screen.findByText('전체 상태 · 정상')).toBeVisible()
  expect(screen.getByText('18.1')).toBeVisible()
  expect(screen.getByRole('heading', { name: '증거 저장소' })).toBeVisible()
  expect(screen.queryByText('여유 공간')).not.toBeInTheDocument()
  expect(screen.queryByText('마지막 백업')).not.toBeInTheDocument()

  allow = false
  await input.click(screen.getByRole('button', { name: '새로고침' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('시스템 정보를 볼 권한이 없습니다.')
  expect(screen.queryByRole('heading', { name: '데이터베이스' })).not.toBeInTheDocument()
  expect(screen.queryByText('18.1')).not.toBeInTheDocument()

  allow = true
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByText('전체 상태 · 정상')).toBeVisible()
})

test('열린 시스템 정보 화면은 30초마다 다시 조회한다', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  const fetched = vi.fn()
  server.use(
    http.get(endpoint('/system'), () => {
      fetched()
      return HttpResponse.json(info)
    }),
  )
  try {
    showRoute('/admin/system')
    expect(await screen.findByText('전체 상태 · 정상')).toBeVisible()
    expect(fetched).toHaveBeenCalledTimes(1)
    await act(() => vi.advanceTimersByTimeAsync(29_999))
    expect(fetched).toHaveBeenCalledTimes(1)
    await act(() => vi.advanceTimersByTimeAsync(1))
    await waitFor(() => expect(fetched).toHaveBeenCalledTimes(2))
  } finally {
    cleanup()
    vi.useRealTimers()
  }
})
