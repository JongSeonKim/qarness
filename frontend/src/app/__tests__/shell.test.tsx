import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { StrictMode } from 'react'
import { afterAll, afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest'

import type { ContractError, CurrentUser } from '@/api/schema.gen'
import { makeRouter } from '@/app/router'
import { caseRunHandlers } from '@/test/case-runs'
import { environmentHandler, workloadHandler } from '@/test/environment'
import { helpHtml } from '@/test/help-html'
import { inboxHandler } from '@/test/inbox'
import { setViewportWidth } from '@/test/setup'

const endpoint = (path: string) => `*/api/v1/console${path}`
const adminId = '2bfb72c0-e61f-434a-b00a-afc512a1c1c9'
const memberId = '8cb48973-03fd-46ba-a072-37c76f67d5cb'
const admin: CurrentUser = {
  id: adminId,
  email: 'owner@example.org',
  role: 'admin',
  isAdmin: true,
  allProjectsAccess: true,
  accessibleProjects: [],
  adminCounts: { activeAdminCount: 1 },
}
const member: CurrentUser = {
  ...admin,
  id: memberId,
  email: 'writer@example.org',
  role: 'user',
  isAdmin: false,
  allProjectsAccess: false,
  adminCounts: null,
}
const server = setupServer(
  inboxHandler,
  workloadHandler,
  ...caseRunHandlers,
  http.get(endpoint('/projects/:projectId/tc-categories'), () => HttpResponse.json([])),

  http.get(endpoint('/me'), () => HttpResponse.json(admin)),
  http.get(endpoint('/projects'), () => HttpResponse.json([])),
  http.get(endpoint('/admin/projects'), () => HttpResponse.json([])),
  environmentHandler,
  http.get(endpoint('/me/author-key'), () => HttpResponse.json(null)),
  http.get(endpoint('/users'), () => HttpResponse.json([])),
  http.get('*/settings/help', () => HttpResponse.html(helpHtml)),
)

beforeAll(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  server.listen({ onUnhandledFrame: 'error' })
})
beforeEach(() => {
  setViewportWidth(1024)
})
afterEach(() => {
  cleanup()
  sessionStorage.clear()
  localStorage.clear()
  server.resetHandlers()
  setViewportWidth(1024)
})
afterAll(() => {
  vi.unstubAllGlobals()
  server.close()
})

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  const input = userEvent.setup()
  const view = render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { input, router, view }
}

function menuGroups() {
  const nav = screen.getByRole('navigation', { name: '사이드바' })
  return { nav, groups: within(nav).getAllByRole('group') }
}

test('일반 사용자는 열 개 메뉴를 세 그룹으로 보고 관리자는 관리자 그룹까지 열다섯 개를 본다', async () => {
  server.use(http.get(endpoint('/me'), () => HttpResponse.json(member)))
  const first = renderAt('/inbox')
  await screen.findByRole('navigation', { name: '사이드바' })
  const user = menuGroups()
  expect(user.groups.map((group) => group.getAttribute('aria-label'))).toEqual(['작업', '테스트 자산', '내 환경'])
  expect(
    user.groups.map((group) =>
      within(group)
        .getAllByRole('link')
        .map((link) => link.textContent?.trim()),
    ),
  ).toEqual([
    ['홈', '받은 일', '회차', '제안'],
    ['TC', 'Tool'],
    ['실행 환경', '프로바이더', 'Agent 프로필', '계정 설정'],
  ])
  expect(within(user.nav).getAllByRole('link')).toHaveLength(10)
  await screen.findByRole('heading', { name: '받은 일' })
  first.view.unmount()

  sessionStorage.clear()
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(admin)),
    http.get(endpoint('/admin/projects'), () => HttpResponse.json([])),
  )
  renderAt('/inbox')
  await screen.findByRole('navigation', { name: '사이드바' })
  const manager = menuGroups()
  expect(manager.groups.map((group) => group.getAttribute('aria-label'))).toEqual([
    '작업',
    '테스트 자산',
    '내 환경',
    '관리자',
  ])
  expect(
    manager.groups.map((group) =>
      within(group)
        .getAllByRole('link')
        .map((link) => link.textContent?.trim()),
    ),
  ).toEqual([
    ['홈', '받은 일', '회차', '제안'],
    ['TC', 'Tool'],
    ['실행 환경', '프로바이더', 'Agent 프로필', '계정 설정'],
    ['프로젝트', '사용자', '권한', '감사 기록', '시스템 정보'],
  ])
  expect(within(manager.nav).getAllByRole('link')).toHaveLength(15)
})

test('하위 주소와 도움말에서 현재 메뉴와 상단 현재 위치가 규칙을 따른다', async () => {
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json(admin)),
    http.get(endpoint('/proposals/abc'), () =>
      HttpResponse.json<ContractError>({ code: 'NOT_FOUND', reason: 'not found', retryable: false }, { status: 404 }),
    ),
  )
  const cases = [
    { path: '/proposals/abc', active: '제안', location: '제안' },
    { path: '/admin/projects/new', active: '프로젝트', location: '프로젝트' },
    { path: '/tcs?project=ABC', active: 'TC', location: 'TC' },
    { path: '/environment/providers', active: '프로바이더', location: '프로바이더' },
    { path: '/settings/help', active: null, location: '도움말' },
  ]
  for (const entry of cases) {
    const { view } = renderAt(entry.path)
    const nav = await screen.findByRole('navigation', { name: '사이드바' })
    if (entry.active) {
      const current = within(nav).getByRole('link', { name: entry.active })
      expect(current).toHaveAttribute('aria-current', 'page')
      expect(
        within(nav)
          .getAllByRole('link')
          .filter((link) => link.hasAttribute('aria-current')),
      ).toHaveLength(1)
    } else {
      expect(
        within(nav)
          .getAllByRole('link')
          .filter((link) => link.hasAttribute('aria-current')),
      ).toHaveLength(0)
    }
    const header = screen.getByRole('banner')
    expect(within(header).getByText(entry.location)).toBeVisible()
    if (entry.path === '/settings/help') {
      const help = within(header).getByRole('link', { name: '도움말' })
      expect(help).toHaveAttribute('aria-current', 'page')
      expect(await screen.findByRole('heading', { level: 2, name: '문제 해결' })).toBeVisible()
    }
    view.unmount()
    cleanup()
  }
})

test('관리자가 아닌 사용자도 관리자 주소의 현재 위치 이름을 전체 메뉴에서 찾고 관리자 메뉴는 숨긴다', async () => {
  sessionStorage.setItem('qarness-web:tab-user', memberId)
  server.use(http.get(endpoint('/me'), () => HttpResponse.json(member)))
  const cases = [
    { path: '/admin/users', location: '사용자' },
    { path: '/admin/audit', location: '감사 기록' },
    { path: '/admin/system', location: '시스템 정보' },
  ]
  for (const entry of cases) {
    const { input, view } = renderAt(entry.path)
    const header = await screen.findByRole('banner')
    const location = within(header).getByRole('button', { name: `현재 위치 ${entry.location} · 화면 전환` })
    expect(location).toHaveTextContent(entry.location)
    const nav = screen.getByRole('navigation', { name: '사이드바' })
    expect(within(nav).getAllByRole('link')).toHaveLength(10)
    expect(within(nav).queryByRole('link', { name: entry.location })).toBeNull()
    await input.click(location)
    const menu = await screen.findByRole('menu')
    expect(within(menu).getAllByRole('menuitem')).toHaveLength(10)
    expect(within(menu).queryByRole('menuitem', { name: entry.location })).toBeNull()
    view.unmount()
    cleanup()
  }
})

test('토글과 단축키로 접고 다시 그려도 접힘이 유지되며 입력과 대화상자에서는 단축키를 쓰지 않는다', async () => {
  const { input, view } = renderAt('/inbox')
  const collapse = await screen.findByRole('button', { name: '사이드바 접기' })
  expect(collapse).toHaveAttribute('aria-expanded', 'true')
  await input.click(collapse)
  const expand = screen.getByRole('button', { name: '사이드바 펼치기' })
  expect(expand).toHaveAttribute('aria-expanded', 'false')
  expect(localStorage.getItem('qarness-web:sidebar')).toBe('collapsed')

  const menuLink = screen.getByRole('link', { name: '회차' })
  act(() => menuLink.focus())
  await input.keyboard('{Control>}b{/Control}')
  expect(screen.getByRole('button', { name: '사이드바 접기' })).toHaveAttribute('aria-expanded', 'true')
  expect(menuLink).toHaveFocus()
  expect(localStorage.getItem('qarness-web:sidebar')).toBe('expanded')
  await input.keyboard('{Meta>}b{/Meta}')
  expect(screen.getByRole('button', { name: '사이드바 펼치기' })).toHaveAttribute('aria-expanded', 'false')
  expect(localStorage.getItem('qarness-web:sidebar')).toBe('collapsed')
  view.unmount()

  renderAt('/inbox')
  expect(await screen.findByRole('button', { name: '사이드바 펼치기' })).toHaveAttribute('aria-expanded', 'false')
  cleanup()
  localStorage.clear()

  const account = renderAt('/account')
  const currentPassword = await screen.findByLabelText('현재 암호')
  act(() => currentPassword.focus())
  const inputNotPrevented = fireEvent.keyDown(currentPassword, { key: 'b', ctrlKey: true })
  expect(inputNotPrevented).toBe(true)
  expect(screen.getByRole('button', { name: '사이드바 접기' })).toHaveAttribute('aria-expanded', 'true')
  account.view.unmount()
  cleanup()

  const users = renderAt('/admin/users')
  await users.input.click(await screen.findByRole('button', { name: '사용자 만들기' }))
  await screen.findByRole('dialog', { name: '사용자 만들기' })
  const dialogNotPrevented = fireEvent.keyDown(document.body, { key: 'b', ctrlKey: true })
  expect(dialogNotPrevented).toBe(true)
  expect(screen.getByRole('button', { name: '사이드바 접기', hidden: true })).toHaveAttribute('aria-expanded', 'true')
  expect(localStorage.getItem('qarness-web:sidebar')).toBeNull()
  users.view.unmount()
})

test('접힌 사이드바의 말풍선은 옆 아이콘에서도 0.7초를 머물러야 뜨고 누르면 뜨지 않는다', async () => {
  localStorage.setItem('qarness-web:sidebar', 'collapsed')
  renderAt('/inbox')
  const home = await screen.findByRole('link', { name: '홈' })
  const rounds = screen.getByRole('link', { name: '회차' })
  const wait = (ms: number) =>
    act(() => {
      vi.advanceTimersByTime(ms)
    })
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  try {
    for (const [link, name] of [
      [home, '홈'],
      [rounds, '회차'],
    ] as const) {
      fireEvent.pointerMove(link, { pointerType: 'mouse' })
      wait(699)
      expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
      wait(1)
      expect(screen.getByRole('tooltip')).toHaveTextContent(name)
      fireEvent.pointerLeave(link)
    }
    fireEvent.pointerMove(home, { pointerType: 'mouse' })
    fireEvent.pointerDown(home)
    wait(700)
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
  } finally {
    vi.useRealTimers()
  }
})

test('좁은 화면 시트는 토글과 단축키로 열고 닫으며 초점을 돌려주고 메뉴 선택과 넓은 화면 전환에 닫힌다', async () => {
  setViewportWidth(640)
  localStorage.setItem('qarness-web:sidebar', 'collapsed')
  const { input, router } = renderAt('/inbox')
  const toggle = await screen.findByRole('button', { name: '사이드바 펼치기' })
  expect(toggle).toHaveAttribute('aria-expanded', 'false')

  await input.click(toggle)
  const sheet = await screen.findByRole('dialog', { name: '사이드바' })
  expect(within(sheet).getByRole('button', { name: '사이드바 닫기' })).toBeVisible()
  expect(within(sheet).getByRole('navigation', { name: '사이드바' })).toBeVisible()
  expect(sheet.contains(document.activeElement)).toBe(true)
  expect(localStorage.getItem('qarness-web:sidebar')).toBe('collapsed')
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '사이드바' })).not.toBeInTheDocument())
  expect(toggle).toHaveFocus()

  const help = screen.getByRole('link', { name: '도움말' })
  act(() => help.focus())
  await input.keyboard('{Control>}b{/Control}')
  await screen.findByRole('dialog', { name: '사이드바' })
  await input.keyboard('{Control>}b{/Control}')
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '사이드바' })).not.toBeInTheDocument())
  expect(help).toHaveFocus()
  await input.click(toggle)
  const closeSheet = await screen.findByRole('dialog', { name: '사이드바' })
  await input.click(within(closeSheet).getByRole('button', { name: '사이드바 닫기' }))
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '사이드바' })).not.toBeInTheDocument())
  expect(toggle).toHaveFocus()

  await input.click(toggle)
  const navigateSheet = await screen.findByRole('dialog', { name: '사이드바' })
  await input.click(within(navigateSheet).getByRole('link', { name: '회차' }))
  expect(await screen.findByRole('heading', { name: '회차' })).toBeVisible()
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '사이드바' })).not.toBeInTheDocument())
  expect(router.state.location.pathname).toBe('/rounds')

  await input.click(toggle)
  await screen.findByRole('dialog', { name: '사이드바' })
  act(() => setViewportWidth(1280))
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '사이드바' })).not.toBeInTheDocument())
  const wideToggle = await screen.findByRole('button', { name: '사이드바 펼치기' })
  expect(wideToggle).toHaveAttribute('aria-expanded', 'false')
  expect(localStorage.getItem('qarness-web:sidebar')).toBe('collapsed')
})

test('시트를 연 채 넓혔다가 다시 좁히면 시트가 닫혀 있다', async () => {
  setViewportWidth(640)
  const { input } = renderAt('/inbox')
  const toggle = await screen.findByRole('button', { name: '사이드바 펼치기' })
  await input.click(toggle)
  await screen.findByRole('dialog', { name: '사이드바' })
  act(() => setViewportWidth(1280))
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '사이드바' })).not.toBeInTheDocument())
  expect(await screen.findByRole('button', { name: '사이드바 접기' })).toHaveAttribute('aria-expanded', 'true')
  act(() => setViewportWidth(640))
  expect(await screen.findByRole('button', { name: '사이드바 펼치기' })).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('dialog', { name: '사이드바' })).not.toBeInTheDocument()
})

test('프로젝트 목록이 열려 있으면 단축키를 처리하지 않는다', async () => {
  const project = { id: 'ed2dedf8-825e-494c-a377-dbd662dd3739', key: 'QA', name: '프로젝트', tcCount: 0 }
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project])),
    http.get(endpoint(`/projects/${project.id}/test-cases`), () => HttpResponse.json([])),
  )
  const { input } = renderAt('/tcs?project=QA')
  await input.click(await screen.findByRole('button', { name: `${project.name} · 프로젝트 선택` }))
  const menu = await screen.findByRole('menu')
  const option = within(menu).getByRole('menuitemradio', { name: project.name })
  expect(option).toHaveAttribute('aria-checked', 'true')
  const notPrevented = fireEvent.keyDown(option, { key: 'b', ctrlKey: true })
  expect(notPrevented).toBe(true)
  expect(screen.getByRole('button', { name: '사이드바 접기', hidden: true })).toHaveAttribute('aria-expanded', 'true')
  expect(localStorage.getItem('qarness-web:sidebar')).toBeNull()
  expect(menu).toBeVisible()
})

test('계정 메뉴가 열려 있으면 단축키를 처리하지 않는다', async () => {
  const { input } = renderAt('/inbox')
  await input.click(await screen.findByRole('button', { name: '계정 메뉴' }))
  const menu = await screen.findByRole('menu')
  const notPrevented = fireEvent.keyDown(within(menu).getByRole('menuitem', { name: '계정 설정' }), {
    key: 'b',
    ctrlKey: true,
  })
  expect(notPrevented).toBe(true)
  expect(screen.getByRole('button', { name: '사이드바 접기', hidden: true })).toHaveAttribute('aria-expanded', 'true')
  expect(localStorage.getItem('qarness-web:sidebar')).toBeNull()
  expect(menu).toBeVisible()
})

test('선택 목록이 열려 있으면 단축키를 처리하지 않는다', async () => {
  const project = { id: 'ed2dedf8-825e-494c-a377-dbd662dd3739', key: 'QA', name: '프로젝트', tcCount: 0 }
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project])),
    http.get(endpoint(`/projects/${project.id}/proposals`), () => HttpResponse.json({ items: [] })),
  )
  const { input } = renderAt(`/proposals?project=${project.id}`)
  await input.click(await screen.findByRole('combobox', { name: '제출' }))
  const listbox = await screen.findByRole('listbox', { name: '제출' })
  const notPrevented = fireEvent.keyDown(within(listbox).getByRole('option', { name: '작성 Agent' }), {
    key: 'b',
    ctrlKey: true,
  })
  expect(notPrevented).toBe(true)
  expect(screen.getByRole('button', { name: '사이드바 접기', hidden: true })).toHaveAttribute('aria-expanded', 'true')
  expect(localStorage.getItem('qarness-web:sidebar')).toBeNull()
  expect(listbox).toBeVisible()
})

test('다른 주소로 이동하면 본문이 맨 위로 가고 뒤로 가면 이전 위치로 돌아간다', async () => {
  const { input, router } = renderAt('/account')
  await screen.findByRole('heading', { name: '계정 설정' })
  const main = document.querySelector<HTMLElement>('main[data-scroll-restoration-id="main"]')
  expect(main).not.toBeNull()
  main!.scrollTop = 120
  fireEvent.scroll(main!)
  await input.click(screen.getByRole('link', { name: '받은 일' }))
  await screen.findByRole('heading', { name: '받은 일' })
  await waitFor(() => expect(main!.scrollTop).toBe(0))
  act(() => router.history.back())
  await screen.findByRole('heading', { name: '계정 설정' })
  await waitFor(() => expect(main!.scrollTop).toBe(120))
})

test('계정 메뉴를 키보드로 열어 로그아웃한다', async () => {
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  let ended = false
  server.use(
    http.get(endpoint('/me'), () =>
      ended
        ? HttpResponse.json<ContractError>(
            { code: 'SESSION_EXPIRED', reason: 'expired', retryable: false },
            { status: 401 },
          )
        : HttpResponse.json(admin),
    ),
    http.delete(endpoint('/session'), ({ request }) => {
      expect(request.headers.get('X-QA-User')).toBe(adminId)
      ended = true
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const first = renderAt('/inbox')
  const trigger = await screen.findByRole('button', { name: '계정 메뉴' })
  act(() => trigger.focus())
  await first.input.keyboard('{Enter}')
  const menu = await screen.findByRole('menu')
  expect(within(menu).getByRole('menuitem', { name: '계정 설정' })).toHaveFocus()
  await first.input.keyboard('{ArrowDown}')
  expect(within(menu).getByRole('menuitem', { name: '로그아웃' })).toHaveFocus()
  await first.input.keyboard('{Enter}')
  expect(await screen.findByRole('heading', { name: '로그인' })).toBeVisible()
  expect(ended).toBe(true)
})

test('로그아웃에 실패하면 상단 막대 아래에 문구를 보인다', async () => {
  sessionStorage.setItem('qarness-web:tab-user', adminId)
  server.use(
    http.delete(endpoint('/session'), () =>
      HttpResponse.json<ContractError>(
        { code: 'UNAVAILABLE', reason: 'unavailable', retryable: true },
        { status: 503 },
      ),
    ),
  )
  const { input } = renderAt('/inbox')
  await input.click(await screen.findByRole('button', { name: '계정 메뉴' }))
  await input.click(await screen.findByRole('menuitem', { name: '로그아웃' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('로그아웃하지 못했습니다. 다시 시도하세요.')
  expect(screen.getByRole('heading', { name: '받은 일' })).toBeVisible()
})

test('도움말 링크는 마우스를 올리면 이름 툴팁을 보인다', async () => {
  const { input } = renderAt('/inbox')
  const help = await screen.findByRole('link', { name: '도움말' })
  await input.hover(help)
  expect(await screen.findByRole('tooltip')).toHaveTextContent('도움말')
})

test('도움말 링크는 키보드 초점에서 이름 툴팁을 보인다', async () => {
  const { input } = renderAt('/inbox')
  const help = await screen.findByRole('link', { name: '도움말' })
  const toggle = screen.getByRole('button', { name: '사이드바 접기' })
  act(() => toggle.focus())
  await input.tab()
  expect(screen.getByRole('button', { name: '현재 위치 받은 일 · 화면 전환' })).toHaveFocus()
  await input.tab()
  expect(screen.getByRole('link', { name: '실행 환경 · 연결 안 됨' })).toHaveFocus()
  await input.tab()
  expect(help).toHaveFocus()
  expect(await screen.findByRole('tooltip')).toHaveTextContent('도움말')
})
