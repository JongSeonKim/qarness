import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, assert, beforeAll, expect, test, vi } from 'vitest'

import type {
  AuditItem,
  AuditPage,
  ContractError,
  CurrentUser,
  DatabaseStatus,
  EvidenceStorageStatus,
  SystemInfo,
} from '@/api/schema.gen'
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
const systemAsOf = new Date(2026, 11, 17, 13, 0, 15).toISOString()
const systemCheckedAt = new Date(2026, 11, 17, 13, 0, 0).toISOString()
const systemLastWriteAt = new Date(2026, 11, 17, 12, 59, 0).toISOString()
const audit: AuditItem = {
  id: '7e954c52-1c90-49de-8d20-63c3b25d0100',
  at: asOf,
  event: 'first_admin_created',
  source: 'server_cli',
  actorId: null,
  actorRole: null,
  subjectType: 'user',
  subjectId: admin.id,
  projectId: null,
  projectName: null,
  requestId,
  outcome: 'success',
  reasonCode: null,
}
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
  expect(await screen.findByText('정상')).toBeVisible()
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
  expect(await screen.findByText('정상')).toBeVisible()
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
    expect(await screen.findByText('정상')).toBeVisible()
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

test('정상 시스템 정보는 판정과 카드별 속성, 시각과 용량을 보여 준다', async () => {
  showSystem(info)
  expect(await screen.findByText('정상')).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('정상')

  const server = card('서버 상태')
  const storage = card('증거 저장소')
  const database = card('데이터베이스')

  for (const name of ['웹 준비', '배포 채널', '조회 기준']) {
    expect(within(server).getByText(name, { selector: 'dt' })).toBeVisible()
  }
  for (const name of ['연결 상태', '마지막 점검', '등록된 증거 용량', '마지막 증거 등록']) {
    expect(within(storage).getByText(name, { selector: 'dt' })).toBeVisible()
  }
  for (const name of ['연결 상태', '마지막 점검', '엔진', '엔진 버전', '확인된 스키마 리비전', '배포 요구 리비전']) {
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
    [storage, '마지막 점검'],
    [storage, '마지막 증거 등록'],
    [database, '마지막 점검'],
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
  expect(await screen.findByText('정상')).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('정상')
  expect(screen.queryByText('실패')).not.toBeInTheDocument()
  expect(screen.queryByText('점검 실패')).not.toBeInTheDocument()
  expect(screen.queryByText('시간 초과 · 서비스 상태를 확인한 뒤 새로고침하세요.')).not.toBeInTheDocument()
})
