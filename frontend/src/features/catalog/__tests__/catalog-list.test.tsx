import '@testing-library/jest-dom/vitest'

import { QueryClient } from '@tanstack/react-query'
import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import type { CatalogItem, ContractError, ToolListItem } from '@/api/schema.gen'
import {
  asToolDetail,
  caseOutput,
  endpoint,
  item,
  project,
  setupCatalogServer,
  show,
  tool,
  user,
} from '@/test/catalog-page'
import { holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const server = setupCatalogServer()

const lists = [
  {
    kind: 'tc',
    path: '/tcs',
    newPath: '/tcs/new',
    listPath: `/projects/${project.id}/test-cases`,
    create: 'TC 만들기',
    newTitle: '새 TC',
    emptyTitle: '이 프로젝트에 TC가 없습니다.',
    emptyDescription: '계정 설정에서 작성 키를 발급하면 작성 Agent의 제안을 받을 수 있습니다.',
    failureDescription: '연결 상태를 확인한 뒤 TC 목록을 다시 불러오세요.',
    rows: [item],
    row: item,
  },
  {
    kind: 'tool',
    path: '/tools',
    newPath: '/tools/new',
    listPath: `/projects/${project.id}/tools`,
    create: 'Tool 만들기',
    newTitle: '새 Tool',
    emptyTitle: '등록된 Tool이 없습니다',
    emptyDescription: 'TC에서 참조할 Tool을 등록하세요.',
    failureDescription: '연결 상태를 확인한 뒤 목록을 다시 불러오세요.',
    rows: [tool],
    row: tool,
  },
] as const

test.each(lists)('$path 목록을 읽는 동안 로딩 안내만 보이고 만들기 링크는 없다', async (list) => {
  const requested = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(list.listPath), async () => {
      requested.release()
      await held.pending
      return HttpResponse.json([])
    }),
  )
  show(list.path)
  try {
    await requested.pending
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('불러오는 중')
    expect(status).toHaveTextContent('목록이 표시될 때까지 잠시 기다려 주세요.')
    expect(screen.getByRole('heading', { name: '불러오는 중', level: 2 })).toBeVisible()
    const main = within(screen.getByRole('main'))
    expect(main.queryByRole('link', { name: list.create })).not.toBeInTheDocument()
    expect(main.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
    expect(main.queryByRole('table')).not.toBeInTheDocument()
  } finally {
    held.release()
  }
  await screen.findByRole('heading', { name: list.emptyTitle, level: 2 })
})

test.each(lists)('$path 빈 목록은 만들기 링크가 하나뿐이고 결과 수가 없으며 새 화면과 취소를 오간다', async (list) => {
  const { input, router } = show(list.path)
  expect(await screen.findByRole('heading', { name: list.emptyTitle, level: 2 })).toBeVisible()
  expect(screen.getByText(list.emptyDescription)).toBeVisible()
  const main = within(screen.getByRole('main'))
  expect(main.getAllByRole('link', { name: list.create })).toHaveLength(1)
  expect(main.queryByText(/^\d+개$/)).not.toBeInTheDocument()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  await input.click(main.getByRole('link', { name: list.create }))
  expect(await screen.findByRole('heading', { name: list.newTitle, level: 1 })).toBeVisible()
  expect(router.state.location.pathname).toBe(list.newPath)
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '취소' }))
  expect(await screen.findByRole('heading', { name: list.emptyTitle, level: 2 })).toBeVisible()
  expect(router.state.location.pathname).toBe(list.path)
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
})

test.each(lists)('$path 실패 뒤 다시 시도는 요청을 한 번만 늘리고 성공하면 목록을 보여 준다', async (list) => {
  let requests = 0
  let held: ReturnType<typeof holdResponse> | null = null
  let phase: 'fail' | 'hold-fail' | 'success' = 'fail'
  server.use(
    http.get(endpoint(list.listPath), async () => {
      requests += 1
      if (phase === 'fail') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      if (phase === 'hold-fail') {
        await held?.pending
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }
      return HttpResponse.json(list.rows)
    }),
  )
  const { queryClient, input } = show(list.path, new QueryClient())
  await waitForProjects(queryClient, user.id)
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(alert).toHaveTextContent(list.failureDescription)
  expect(alert).not.toHaveTextContent('다시 시도')
  expect(requests).toBe(1)
  expect(screen.queryByRole('link', { name: list.create })).not.toBeInTheDocument()

  held = holdResponse()
  phase = 'hold-fail'
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  await waitFor(() => expect(requests).toBe(2))
  expect(await screen.findByRole('status')).toHaveTextContent('불러오는 중')
  expect(screen.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(requests).toBe(2)

  phase = 'success'
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('link', { name: list.row.name })).toBeVisible()
  expect(requests).toBe(3)
})

test('즉시 503이면 다시 시도를 빠르게 두 번 눌러도 요청은 한 번만 늘고 키보드로도 다시 시도한다', async () => {
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => {
      requests += 1
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input } = show('/tcs')
  await waitForProjects(queryClient, user.id)
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  expect(requests).toBe(1)
  await input.dblClick(retry)
  await screen.findByRole('button', { name: '다시 시도' })
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(requests).toBe(2)
  const next = screen.getByRole('button', { name: '다시 시도' })
  next.focus()
  await input.keyboard('{Enter}')
  await waitFor(() => expect(requests).toBe(3))
})

test('다시 시도가 성공해 목록이 나와도 초점이 감싸는 요소에 남고 Tab은 만들기 링크로 간다', async () => {
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => {
      requests += 1
      if (requests === 1) return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json([item])
    }),
  )
  const { queryClient, input } = show('/tcs')
  await waitForProjects(queryClient, user.id)
  const retry = await screen.findByRole('button', { name: '다시 시도' })
  const wrapper = screen.getByRole('main').querySelector('[tabindex="-1"]')
  expect(wrapper).not.toBeNull()
  await input.click(retry)
  expect(await screen.findByRole('link', { name: item.name })).toBeVisible()
  expect(wrapper).toHaveFocus()
  await input.tab()
  expect(screen.getByRole('link', { name: 'TC 만들기' })).toHaveFocus()
  expect(requests).toBe(2)
})

test.each([
  { path: '/tcs', listPath: `/projects/${project.id}/test-cases`, code: 'FORBIDDEN', status: 403 },
  { path: '/tcs', listPath: `/projects/${project.id}/test-cases`, code: 'NOT_FOUND', status: 404 },
  { path: '/tools', listPath: `/projects/${project.id}/tools`, code: 'FORBIDDEN', status: 403 },
  { path: '/tools', listPath: `/projects/${project.id}/tools`, code: 'NOT_FOUND', status: 404 },
] as const)('$path $code 응답은 문의 안내만 보여 준다', async ({ path, listPath, code, status }) => {
  server.use(
    http.get(endpoint(listPath), () =>
      HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status }),
    ),
  )
  const { queryClient } = show(path)
  await waitForProjects(queryClient, user.id)
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent(
    code === 'FORBIDDEN' ? '접근 권한이 없습니다.' : '프로젝트 또는 항목을 찾을 수 없습니다.',
  )
  expect(alert).toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  const main = within(screen.getByRole('main'))
  expect(main.queryByRole('table')).not.toBeInTheDocument()
  expect(main.queryByRole('button')).not.toBeInTheDocument()
})

test('세션이 만료되면 로그인 만료 안내만 보여 준다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () =>
      HttpResponse.json<ContractError>(
        { code: 'SESSION_EXPIRED', reason: 'Session expired', retryable: false },
        { status: 401 },
      ),
    ),
  )
  const { queryClient } = show('/tcs')
  await waitForProjects(queryClient, user.id)
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('로그인 세션이 만료되었습니다.')
  expect(alert).not.toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  const main = within(screen.getByRole('main'))
  expect(main.queryByRole('table')).not.toBeInTheDocument()
  expect(main.queryByRole('button')).not.toBeInTheDocument()
})

test('TC 표는 각 열의 값을 보이고 이름 링크는 같은 프로젝트의 상세 화면을 연다', async () => {
  const updatedAt = new Date(new Date().getFullYear(), 11, 14, 12, 0, 0)
  const rowItem: CatalogItem = {
    ...item,
    tools: [{ id: tool.id, name: '주문 API 응답 확인' }],
    updatedAt: updatedAt.toISOString(),
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([rowItem])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input, router } = show('/tcs')
  await waitForProjects(queryClient, user.id)
  const link = await screen.findByRole('link', { name: rowItem.name })
  const row = link.closest('tr')
  expect(row).not.toBeNull()
  expect(link).toHaveAccessibleDescription(rowItem.key)
  const table = within(screen.getByRole('table', { name: 'TC 목록' }))
  for (const name of ['TC', '저장 버전', '참조 Tool', '수정']) {
    expect(table.getByRole('columnheader', { name })).toBeVisible()
  }
  expect(within(row!).getByText(rowItem.key)).toBeVisible()
  expect(within(row!).getByText('rev.1')).toBeVisible()
  const badge = within(row!).getByTitle('주문 API 응답 확인')
  expect(badge).toHaveTextContent('주문 API 응답 확인')
  expect(badge.closest('a')).toBeNull()
  const time = within(row!).getByText('12. 14.')
  expect(time.tagName).toBe('TIME')
  expect(time).toHaveAttribute('dateTime', rowItem.updatedAt)
  expect(time).toHaveAttribute('title', `${updatedAt.getFullYear()}. 12. 14. 12:00:00`)
  expect(screen.getByText('1개')).toBeVisible()

  await input.click(link)
  expect(await screen.findByRole('heading', { name: rowItem.name, level: 1 })).toBeVisible()
  expect(router.state.location.pathname).toBe(`/tcs/${rowItem.id}`)
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})

test('Tool 표는 각 열의 값을 보이고 이름 링크는 같은 프로젝트의 상세 화면을 연다', async () => {
  const rowTool: ToolListItem = {
    ...tool,
    name: '주문 API 확인',
    purpose: '주문 흐름의 응답을 확인한다.',
    usedByTcCount: 0,
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([rowTool])),
    http.get(endpoint(`/projects/${project.id}/tools/${rowTool.id}`), () => HttpResponse.json(asToolDetail(rowTool))),
  )
  const { queryClient, input, router } = show('/tools')
  await waitForProjects(queryClient, user.id)
  const link = await screen.findByRole('link', { name: rowTool.name })
  const row = link.closest('tr')
  expect(row).not.toBeNull()
  const table = within(screen.getByRole('table', { name: 'Tool 목록' }))
  for (const name of ['이름', '용도', '사용 중인 TC']) {
    expect(table.getByRole('columnheader', { name })).toBeVisible()
  }
  expect(within(row!).getByText(rowTool.purpose)).toBeVisible()
  expect(within(row!).getByText('0')).toBeVisible()
  expect(screen.getByText('1개')).toBeVisible()

  await input.click(link)
  expect(await screen.findByRole('heading', { name: rowTool.name, level: 1 })).toBeVisible()
  expect(router.state.location.pathname).toBe(`/tools/${rowTool.id}`)
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})

test('참조 Tool이 없는 TC와 여러 도구를 쓴 TC, 다른 해 수정일과 사용 TC 0개를 한 흐름에서 보여 준다', async () => {
  const year = new Date().getFullYear()
  const thisYear = new Date(year, 11, 14, 12, 0, 0).toISOString()
  const lastYear = new Date(year - 1, 11, 14, 12, 0, 0).toISOString()
  const longTool = { id: '22222222-2222-4222-8222-222222222222', name: `주문 ${'확인'.repeat(30)}` }
  const shortTool = { id: '33333333-3333-4333-8333-333333333333', name: '검색' }
  const bareItem: CatalogItem = {
    ...item,
    id: '44444444-4444-4444-8444-444444444444',
    key: 'QA-002',
    name: '참조 없는 검사',
    updatedAt: lastYear,
  }
  const linkedItem: CatalogItem = {
    ...item,
    tools: [longTool, shortTool],
    updatedAt: thisYear,
  }
  const unusedTool: ToolListItem = {
    ...tool,
    id: '55555555-5555-4555-8555-555555555555',
    name: '아직 쓰지 않는 Tool',
    usedByTcCount: 0,
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([bareItem, linkedItem])),
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([unusedTool])),
  )
  const { queryClient, input } = show('/tcs')
  await waitForProjects(queryClient, user.id)

  const bareRow = (await screen.findByRole('link', { name: bareItem.name })).closest('tr')
  expect(bareRow).not.toBeNull()
  expect(within(bareRow!).getByText('—')).toBeVisible()
  expect(within(bareRow!).getByText(`${year - 1}. 12. 14.`)).toBeVisible()

  const linkedRow = screen.getByRole('link', { name: linkedItem.name }).closest('tr')
  expect(linkedRow).not.toBeNull()
  const longBadge = within(linkedRow!).getByTitle(longTool.name)
  expect(longBadge).toHaveTextContent(longTool.name)
  expect(longBadge.closest('a')).toBeNull()
  const shortBadge = within(linkedRow!).getByText(shortTool.name)
  expect(longBadge.compareDocumentPosition(shortBadge) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(within(linkedRow!).getByText('12. 14.')).toBeVisible()
  expect(screen.getByText('2개')).toBeVisible()

  const nav = screen.getByRole('navigation', { name: '사이드바' })
  await input.click(within(nav).getByRole('link', { name: 'Tool' }))
  const toolRow = (await screen.findByRole('link', { name: unusedTool.name })).closest('tr')
  expect(toolRow).not.toBeNull()
  expect(within(toolRow!).getByText('0')).toBeVisible()
})
