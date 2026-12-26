import '@testing-library/jest-dom/vitest'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createBrowserHistory, RouterProvider } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import { makeRouter } from '@/app/router'
import {
  caseDetailResponse,
  caseEditor,
  caseOutput,
  endpoint,
  openEditor,
  project,
  projectB,
  setupCatalogServer,
  show,
  tool,
  toolDetailOutput,
  toolDetailResponse,
  toolEditor,
  toolListResponse,
  user,
} from '@/test/catalog-page'

const server = setupCatalogServer()

type Input = ReturnType<typeof show>['input']

const asked = () => screen.queryByRole('button', { name: '머무르기' })
const cancel = (input: Input) => input.click(screen.getByRole('button', { name: '취소' }))

async function expectAskedAndStay(input: Input) {
  await input.click(await screen.findByRole('button', { name: '머무르기' }))
  await waitFor(() => expect(asked()).not.toBeInTheDocument())
}

test.each([
  { label: 'TC', path: `/tcs/new?project=${project.key}`, list: '/tcs' },
  { label: 'Tool', path: `/tools/new?project=${project.key}`, list: '/tools' },
])('$label 만들기는 입력한 뒤 떠나면 묻고, 되돌리면 묻지 않는다', async ({ path, list }) => {
  const { input, router } = show(path)
  const name = await screen.findByLabelText('이름')
  await input.type(name, '새 이름')

  await input.click(screen.getByRole('link', { name: '홈' }))
  await expectAskedAndStay(input)
  expect(name).toHaveValue('새 이름')

  await cancel(input)
  await expectAskedAndStay(input)
  expect(screen.getByRole('button', { name: '취소' })).toHaveFocus()

  await input.clear(name)
  await cancel(input)
  await waitFor(() => expect(router.state.location.pathname).toBe(list))
  expect(asked()).not.toBeInTheDocument()
})

test('TC 편집은 단계를 고치면 묻고 되돌리면 묻지 않는다', async () => {
  server.use(caseDetailResponse())
  const { input, router } = await openEditor(caseEditor)
  const title = await screen.findByDisplayValue(caseOutput.steps[0]!.title)
  await input.type(title, '!')
  await cancel(input)
  await expectAskedAndStay(input)

  await input.type(title, '{Backspace}')
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await cancel(input)
  await expectAskedAndStay(input)

  await input.click(screen.getByRole('button', { name: /2.*삭제/ }))
  await cancel(input)
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('Tool 편집은 저장에 성공하면 묻지 않고 목록으로 간다', async () => {
  server.use(
    toolDetailResponse(),
    toolListResponse([tool]),
    http.put(endpoint(toolEditor.detailPath), () => HttpResponse.json({ ...toolDetailOutput, revision: 2 })),
  )
  const { input, router } = await openEditor(toolEditor)
  await input.type(screen.getByLabelText('이름'), ' 수정')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
  expect(asked()).not.toBeInTheDocument()
})

test('떠나기 확인은 비교 창을 닫고 Esc 뒤 편집을 유지하며, 내 수정 버리기는 묻지 않는다', async () => {
  server.use(
    toolDetailResponse(),
    http.put(endpoint(toolEditor.detailPath), () =>
      HttpResponse.json({ code: 'STALE_REVISION', reason: 'stale', retryable: false }, { status: 409 }),
    ),
  )
  const { input, router } = await openEditor(toolEditor)
  await input.type(screen.getByLabelText('이름'), ' 수정')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await screen.findByRole('button', { name: '내 수정 버리기' })
  const compare = screen.getByRole('button', { name: '바뀐 내용 보기' })
  await input.click(compare)
  const comparison = await screen.findByRole('dialog')
  act(() => {
    void router.navigate({ to: '/tools' })
  })
  await screen.findByRole('button', { name: '머무르기' })
  expect(comparison).not.toBeInTheDocument()
  await input.keyboard('{Escape}')
  await waitFor(() => expect(compare).toHaveFocus())
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.getByLabelText('이름')).toHaveValue(tool.name + ' 수정')

  await input.click(screen.getByRole('button', { name: '내 수정 버리기' }))
  await waitFor(() => expect(router.state.location.pathname).toBe(`/tools/${tool.id}`))
  expect(asked()).not.toBeInTheDocument()
})

test('주소에 프로젝트가 없는 만들기 화면에서 다른 프로젝트를 고르고 머무르면 프로젝트와 입력이 그대로다', async () => {
  server.use(http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])))
  const { input, router } = show('/tools/new')
  await input.type(await screen.findByLabelText('이름'), '새 이름')
  const trigger = screen.getByRole('button', { name: '프로젝트 · 프로젝트 선택' })
  await input.click(trigger)
  await input.click(within(await screen.findByRole('menu')).getByRole('menuitemradio', { name: projectB.name }))
  await expectAskedAndStay(input)
  await waitFor(() => expect(trigger).toHaveFocus())
  expect(screen.getByLabelText('이름')).toHaveValue('새 이름')
  expect(screen.getByRole('button', { name: '프로젝트 · 프로젝트 선택' })).toHaveTextContent(project.name)
  expect(router.state.location.pathname).toBe('/tools/new')
})

test.each([
  { label: 'TC', route: '/tcs/new' as const },
  { label: 'Tool', route: '/tools/new' as const },
])('$label 만들기에서 떠나기로 다른 프로젝트의 만들기에 가면 빈 폼으로 시작한다', async ({ route }) => {
  server.use(http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])))
  const { input, router } = show(`${route}?project=${project.key}`)
  await input.type(await screen.findByLabelText('이름'), '새 이름')
  // 뒤로·앞으로 가기처럼 같은 화면의 주소만 바뀐다.
  act(() => {
    void router.navigate({ to: route, search: { project: projectB.key } })
  })
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await waitFor(() => expect(screen.getByLabelText('이름')).toHaveValue(''))
  await input.click(screen.getByRole('link', { name: '홈' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/'))
})

test('사이드바에서 떠나기를 고르면 누른 링크에 초점이 남는다', async () => {
  const { input, router } = show(`/tools/new?project=${project.key}`)
  await input.type(await screen.findByLabelText('이름'), '새 이름')
  const home = screen.getByRole('link', { name: '홈' })
  await input.click(home)
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/'))
  await waitFor(() => expect(home).toHaveFocus())
})

// 뒤로 가기와 새로고침은 메모리 기록이 막지 않아 브라우저 기록으로 확인한다.
test('만들기 화면은 입력한 뒤 뒤로 가기와 새로고침을 막는다', async () => {
  window.history.replaceState(null, '', `/tools?project=${project.key}`)
  sessionStorage.setItem('qarness-web:tab-user', user.id)
  const history = createBrowserHistory()
  const router = makeRouter(history)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  const input = userEvent.setup()
  await act(() => router.navigate({ to: '/tools/new', search: { project: project.key } }))
  const name = await screen.findByLabelText('이름')
  const unload = () => {
    const event = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(event)
    return event.defaultPrevented
  }
  expect(unload()).toBe(false)
  await input.type(name, '새 이름')
  expect(unload()).toBe(true)

  act(() => history.back())
  await expectAskedAndStay(input)
  await waitFor(() => expect(window.location.pathname).toBe('/tools/new'))
  expect(name).toHaveValue('새 이름')
  history.destroy()
})
