import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, assert, beforeAll, expect, test, vi } from 'vitest'

import type { ContractError, CurrentUser, DatabaseStatus, EvidenceStorageStatus, SystemInfo } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { holdRequest } from '@/test/hold-response'
import { inboxHandler } from '@/test/inbox'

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
const systemAsOf = new Date(2026, 11, 17, 13, 0, 15).toISOString()
const systemCheckedAt = new Date(2026, 11, 17, 13, 0, 0).toISOString()
const systemLastWriteAt = new Date(2026, 11, 17, 12, 59, 0).toISOString()
const info: SystemInfo = {
  asOf: systemAsOf,
  state: 'ready',
  channel: 'production',
  evidenceStorage: {
    status: 'connected',
    checkedAt: systemCheckedAt,
    errorCode: null,
    usedBytes: 4096,
    freeBytes: null,
    lastWriteAt: systemLastWriteAt,
  },
  database: {
    status: 'connected',
    checkedAt: systemCheckedAt,
    errorCode: null,
    engine: 'PostgreSQL',
    engineVersion: '18.1',
    schemaRevision: '0001',
    expectedRevision: '0001',
    lastBackupAt: null,
  },
}

const server = setupServer(
  inboxHandler,
  workloadHandler,
  environmentHandler,
  http.get(endpoint('/me'), () => HttpResponse.json(admin)),
)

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

function showSystem(data: SystemInfo) {
  server.use(http.get(endpoint('/system'), () => HttpResponse.json(data)))
  return showRoute('/admin/system')
}

function systemInfo({
  channel,
  evidenceStorage,
  database,
}: {
  channel?: SystemInfo['channel']
  evidenceStorage?: Partial<EvidenceStorageStatus>
  database?: Partial<DatabaseStatus>
} = {}): SystemInfo {
  return {
    ...info,
    channel: channel ?? info.channel,
    evidenceStorage: { ...info.evidenceStorage, ...evidenceStorage },
    database: { ...info.database, ...database },
  }
}

function failedStorage(errorCode: EvidenceStorageStatus['errorCode']): EvidenceStorageStatus {
  return { ...info.evidenceStorage, status: 'failed', errorCode, usedBytes: null, lastWriteAt: null }
}

function failedDatabase(errorCode: DatabaseStatus['errorCode']): DatabaseStatus {
  return { ...info.database, status: 'failed', errorCode, engineVersion: null, schemaRevision: null }
}

function card(title: string) {
  const section = screen.getByRole('heading', { name: title }).closest('section')
  assert(section)
  return section
}

function metricValue(section: HTMLElement, name: string) {
  const dt = within(section).getByText(name, { selector: 'dt' })
  const dd = dt.parentElement?.querySelector('dd')
  assert(dd)
  return dd
}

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
  expect(await screen.findByRole('heading', { name: '서버 상태' })).toBeVisible()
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
  expect(await screen.findByRole('heading', { name: '서버 상태' })).toBeVisible()
})

test('열린 시스템 정보는 30초마다 다시 조회하며 불러오는 중을 다시 알리지 않는다', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  const fetched = vi.fn()
  const refresh = holdRequest()
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([])),
    http.get(endpoint('/system'), async () => {
      fetched()
      if (fetched.mock.calls.length === 2) await refresh.waitForRelease()
      return HttpResponse.json(info)
    }),
  )
  try {
    showRoute('/admin/system')
    expect(await screen.findByRole('heading', { name: '서버 상태' })).toBeVisible()
    expect(fetched).toHaveBeenCalledTimes(1)
    await act(() => vi.advanceTimersByTimeAsync(29_999))
    expect(fetched).toHaveBeenCalledTimes(1)
    await act(() => vi.advanceTimersByTimeAsync(1))
    await refresh.started
    const button = screen.getByRole('button', { name: '새로고침' })
    await waitFor(() => expect(button).toHaveAttribute('aria-disabled', 'true'))
    expect(screen.queryByText('시스템 정보를 불러오는 중')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '서버 상태' })).toBeVisible()
  } finally {
    refresh.release()
    cleanup()
    vi.useRealTimers()
  }
})

test('정상 시스템 정보는 판정과 카드별 속성, 시각과 용량을 보여 준다', async () => {
  showSystem(info)
  expect(await screen.findByRole('heading', { name: '서버 상태' })).toBeVisible()
  expect(screen.getByRole('status')).toBeEmptyDOMElement()

  const server = card('서버 상태')
  const storage = card('증거 저장소')
  const database = card('데이터베이스')

  for (const name of ['웹 준비', '배포 채널', '조회 기준']) {
    expect(within(server).getByText(name, { selector: 'dt' })).toBeVisible()
  }
  for (const name of ['연결 상태', '마지막 상태 확인', '등록된 증거 용량', '마지막 증거 등록']) {
    expect(within(storage).getByText(name, { selector: 'dt' })).toBeVisible()
  }
  for (const name of [
    '연결 상태',
    '마지막 상태 확인',
    '엔진',
    '엔진 버전',
    '확인된 스키마 리비전',
    '배포 요구 리비전',
  ]) {
    expect(within(database).getByText(name, { selector: 'dt' })).toBeVisible()
  }

  expect(metricValue(server, '웹 준비').textContent).toBe('준비 완료')
  expect(metricValue(server, '배포 채널').textContent).toBe('production')
  expect(metricValue(storage, '등록된 증거 용량').textContent).toBe('4 KiB')
  expect(metricValue(storage, '연결 상태').textContent).toBe('연결됨')
  expect(metricValue(database, '연결 상태').textContent).toBe('연결됨')
  expect(metricValue(database, '엔진').textContent).toBe('PostgreSQL')
  expect(metricValue(database, '엔진 버전').textContent).toBe('18.1')
  expect(metricValue(database, '확인된 스키마 리비전').textContent).toBe('0001')
  expect(metricValue(database, '배포 요구 리비전').textContent).toBe('0001')

  const times = [...document.querySelectorAll('time')]
  expect(times.map((time) => [time.getAttribute('dateTime'), time.textContent])).toEqual([
    [systemAsOf, '2026. 12. 17. 13:00:15'],
    [systemCheckedAt, '2026. 12. 17. 13:00:00'],
    [systemLastWriteAt, '2026. 12. 17. 12:59:00'],
    [systemCheckedAt, '2026. 12. 17. 13:00:00'],
  ])
})

const failureCases = [
  {
    label: '증거 저장소 접근 권한',
    target: 'storage',
    errorCode: 'access_denied',
    message: '접근 권한 확인 필요 · 증거 저장소 읽기 권한을 확인하세요.',
  },
  {
    label: '데이터베이스 접근 권한',
    target: 'database',
    errorCode: 'access_denied',
    message: '접근 권한 확인 필요 · 데이터베이스 접근 권한을 확인하세요.',
  },
  {
    label: '시간 초과',
    target: 'storage',
    errorCode: 'timeout',
    message: '시간 초과 · 서비스 상태를 확인한 뒤 새로고침하세요.',
  },
  {
    label: '연결할 수 없음',
    target: 'storage',
    errorCode: 'unreachable',
    message: '연결할 수 없음 · 서비스와 네트워크 상태를 확인하세요.',
  },
  {
    label: '점검 실패',
    target: 'storage',
    errorCode: 'check_failed',
    message: '서비스 상태를 확인한 뒤 새로고침하세요.',
  },
  {
    label: '사유 코드 없음',
    target: 'database',
    errorCode: null,
    message: '서비스 상태를 확인한 뒤 새로고침하세요.',
  },
] as const

test.each(failureCases)(
  '점검 실패($label)는 연결 상태와 사유를 따로 보여 준다',
  async ({ target, errorCode, message }) => {
    const data =
      target === 'storage'
        ? systemInfo({ evidenceStorage: failedStorage(errorCode) })
        : systemInfo({ database: failedDatabase(errorCode) })
    showSystem(data)
    const section = await waitForCard(target === 'storage' ? '증거 저장소' : '데이터베이스')
    expect(screen.getByRole('status')).toHaveTextContent('실패')
    const connection = metricValue(section, '연결 상태')
    expect(connection).toBeVisible()
    expect(connection.textContent).toBe('점검 실패')
    expect(within(section).getByText(message)).toBeVisible()
    expect(within(section).queryByText('연결됨')).not.toBeInTheDocument()
  },
)

async function waitForCard(title: string) {
  await screen.findByRole('heading', { name: title })
  return card(title)
}

test('저장소와 데이터베이스가 함께 실패하면 판정에 두 실패를 잇는다', async () => {
  showSystem(systemInfo({ evidenceStorage: failedStorage('timeout'), database: failedDatabase('unreachable') }))
  expect(await screen.findByText('실패')).toBeVisible()
  const status = screen.getByRole('status')
  expect(within(status).getByText('실패')).toBeVisible()
  expect(within(status).getByText('증거 저장소 점검 실패 · 데이터베이스 점검 실패')).toBeVisible()
  expect(within(card('증거 저장소')).getByText('점검 실패')).toBeVisible()
  expect(within(card('데이터베이스')).getByText('점검 실패')).toBeVisible()
})

test('점검 지연과 미확인은 다음 행동을 안내하고 판정을 확인 필요로 표시한다', async () => {
  showSystem(
    systemInfo({
      evidenceStorage: {
        status: 'stale',
        checkedAt: new Date(2026, 11, 17, 12, 58, 44).toISOString(),
        errorCode: null,
        usedBytes: null,
        lastWriteAt: null,
      },
      database: {
        status: 'unknown',
        checkedAt: null,
        errorCode: null,
        engineVersion: null,
        schemaRevision: null,
      },
    }),
  )
  expect(await screen.findByText('확인 필요')).toBeVisible()
  const status = screen.getByRole('status')
  expect(status).toHaveTextContent(/^확인 필요$/)
  expect(screen.queryByText('스키마 불일치')).not.toBeInTheDocument()

  const storage = card('증거 저장소')
  expect(within(storage).getByText('점검 지연')).toBeVisible()
  expect(within(storage).getByText('점검이 90초 넘게 갱신되지 않았습니다. 새로고침하세요.')).toBeVisible()
  expect(within(storage).queryByText('연결됨')).not.toBeInTheDocument()

  const database = card('데이터베이스')
  expect(within(database).getByText('미확인')).toBeVisible()
  expect(within(database).getByText('아직 완료된 점검이 없습니다. 첫 점검 뒤 다시 조회하세요.')).toBeVisible()
  expect(within(database).queryByText('연결됨')).not.toBeInTheDocument()
})

test('스키마 리비전이 다르면 경고 상자와 마이그레이션 안내를 보여 준다', async () => {
  showSystem(systemInfo({ database: { schemaRevision: '0000' } }))
  expect(await screen.findByText('확인 필요')).toBeVisible()
  const status = screen.getByRole('status')
  expect(within(status).getByText('확인 필요')).toBeVisible()
  expect(within(status).getByText('데이터베이스 스키마 불일치')).toBeVisible()

  const database = card('데이터베이스')
  expect(within(database).getByText('스키마 불일치')).toBeVisible()
  expect(within(database).getByText('현재 배포의 마이그레이션 적용 상태를 확인하세요.')).toBeVisible()
  expect(metricValue(database, '연결 상태').textContent).toBe('연결됨')
})

test('스키마 불일치 응답에는 alert 역할 없이 경고 내용만 보인다', async () => {
  showSystem(systemInfo({ database: { schemaRevision: '0000' } }))
  const database = await waitForCard('데이터베이스')
  expect(within(database).getByText('스키마 불일치')).toBeVisible()
  expect(within(database).getByText('현재 배포의 마이그레이션 적용 상태를 확인하세요.')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('스키마 불일치가 보이는 상태에서 재조회가 실패하면 조회 오류 하나만 alert 역할을 쓴다', async () => {
  let fail = false
  server.use(
    http.get(endpoint('/system'), () => {
      if (fail) {
        return HttpResponse.json<ContractError>(
          { code: 'FORBIDDEN', reason: 'Forbidden', retryable: false },
          { status: 403 },
        )
      }
      return HttpResponse.json(systemInfo({ database: { schemaRevision: '0000' } }))
    }),
  )
  const input = showRoute('/admin/system')
  expect(await screen.findByText('확인 필요')).toBeVisible()
  expect(screen.getByText('스키마 불일치')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()

  fail = true
  await input.click(screen.getByRole('button', { name: '새로고침' }))
  expect(await screen.findByText('시스템 정보를 볼 권한이 없습니다.')).toBeVisible()
  const alerts = screen.getAllByRole('alert')
  expect(alerts).toHaveLength(1)
  expect(alerts[0]).toHaveTextContent('시스템 정보를 볼 권한이 없습니다.')
})

test('저장소 점검 실패와 스키마 불일치가 겹치면 판정은 실패이고 두 사유를 보여 준다', async () => {
  showSystem(
    systemInfo({
      evidenceStorage: failedStorage('timeout'),
      database: { schemaRevision: '0000' },
    }),
  )
  expect(await screen.findByText('실패')).toBeVisible()
  const status = screen.getByRole('status')
  expect(within(status).getByText('실패')).toBeVisible()
  expect(within(status).getByText('증거 저장소 점검 실패 · 데이터베이스 스키마 불일치')).toBeVisible()

  const database = card('데이터베이스')
  expect(within(database).getByText('스키마 불일치')).toBeVisible()
  expect(metricValue(database, '연결 상태').textContent).toBe('연결됨')
})

test.each([
  { label: '0바이트', usedBytes: 0, expected: '0 B' },
  { label: '1023바이트', usedBytes: 1023, expected: '1023 B' },
  { label: '1024바이트', usedBytes: 1024, expected: '1 KiB' },
  { label: '1536바이트', usedBytes: 1536, expected: '1.5 KiB' },
  { label: '1,048,575바이트', usedBytes: 1_048_575, expected: '1 MiB' },
  { label: '1,048,576바이트', usedBytes: 1_048_576, expected: '1 MiB' },
  { label: '1,048,525바이트', usedBytes: 1_048_525, expected: '1 MiB' },
  { label: '1,101,004바이트', usedBytes: 1_101_004, expected: '1 MiB' },
  { label: '1,127,428,915바이트', usedBytes: 1_127_428_915, expected: '1 GiB' },
  { label: '값 없음', usedBytes: null, expected: '확인 불가' },
])('등록된 증거 용량을 단위에 맞게 표시한다: $label', async ({ usedBytes, expected }) => {
  showSystem(
    systemInfo({
      evidenceStorage: {
        usedBytes,
        lastWriteAt: usedBytes === null ? null : info.evidenceStorage.lastWriteAt,
      },
    }),
  )
  const storage = await waitForCard('증거 저장소')
  expect(metricValue(storage, '등록된 증거 용량').textContent).toBe(expected)
})

test('값이 없는 점검 항목은 확인 불가로 표시하고 time 요소를 쓰지 않는다', async () => {
  showSystem(
    systemInfo({
      evidenceStorage: {
        status: 'unknown',
        checkedAt: null,
        errorCode: null,
        usedBytes: null,
        lastWriteAt: null,
      },
      database: {
        status: 'unknown',
        checkedAt: null,
        errorCode: null,
        engineVersion: null,
        schemaRevision: null,
      },
    }),
  )
  const storage = await waitForCard('증거 저장소')
  const database = card('데이터베이스')
  for (const [section, name] of [
    [storage, '마지막 상태 확인'],
    [storage, '마지막 증거 등록'],
    [database, '마지막 상태 확인'],
    [database, '엔진 버전'],
    [database, '확인된 스키마 리비전'],
  ] as const) {
    const value = metricValue(section, name)
    expect(value.textContent).toBe('확인 불가')
    expect(value.querySelector('time')).not.toBeInTheDocument()
  }
})

test('점검 실패 응답에서도 새로고침으로 정상 상태를 다시 받는다', async () => {
  let failed = true
  server.use(
    http.get(endpoint('/system'), () =>
      HttpResponse.json(failed ? systemInfo({ evidenceStorage: failedStorage('timeout') }) : info),
    ),
  )
  const input = showRoute('/admin/system')
  expect(await screen.findByText('실패')).toBeVisible()
  expect(screen.getByRole('button', { name: '새로고침' })).toBeVisible()
  expect(screen.getByText('점검 실패')).toBeVisible()
  expect(screen.getByText('시간 초과 · 서비스 상태를 확인한 뒤 새로고침하세요.')).toBeVisible()

  failed = false
  await input.click(screen.getByRole('button', { name: '새로고침' }))
  await waitFor(() => expect(screen.getByRole('status')).toBeEmptyDOMElement())
  expect(screen.queryByText('실패')).not.toBeInTheDocument()
  expect(screen.queryByText('점검 실패')).not.toBeInTheDocument()
  expect(screen.queryByText('시간 초과 · 서비스 상태를 확인한 뒤 새로고침하세요.')).not.toBeInTheDocument()
})
