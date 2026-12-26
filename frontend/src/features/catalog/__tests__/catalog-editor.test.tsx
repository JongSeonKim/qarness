import '@testing-library/jest-dom/vitest'

import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test, vi } from 'vitest'

import { testCases } from '@/api/catalog'
import type { CaseDetail, ContractError, ToolDetail, ToolListItem } from '@/api/schema.gen'
import { conflictCase, rev2Case, rev2ToolDetail } from '@/test/catalog-conflict'
import {
  asToolDetail,
  caseDetailResponse,
  caseEditor,
  caseListResponse,
  caseOutput,
  categoriesResponse,
  endpoint,
  item,
  login,
  openEditor,
  payment,
  project,
  projectB,
  refocus,
  setupCatalogServer,
  show,
  tool,
  toolDetailOutput,
  toolDetailResponse,
  toolEditor,
  toolListResponse,
  user,
  visibilityRefetch,
} from '@/test/catalog-page'
import { forbidWrite, sessions } from '@/test/forbidden-write'
import { holdRequest, holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const server = setupCatalogServer()

test.each([
  {
    label: 'TC 편집',
    path: caseEditor.path,
    heading: caseEditor.heading,
    detail: () => HttpResponse.json(caseOutput),
  },
  {
    label: 'Tool 편집',
    path: toolEditor.path,
    heading: toolEditor.heading,
    detail: () => HttpResponse.json(toolDetailOutput),
  },
  { label: 'TC 만들기', path: `/tcs/new?project=${project.key}`, heading: '새 TC' },
  { label: 'Tool 만들기', path: `/tools/new?project=${project.key}`, heading: '새 Tool' },
])('$label 제목 줄은 전체 제목을 title로 제공한다', async ({ path, heading, detail }) => {
  if (detail) {
    const detailPath = path.startsWith('/tcs') ? caseEditor.detailPath : toolEditor.detailPath
    server.use(http.get(endpoint(detailPath), detail))
  }
  const { queryClient } = show(path)
  await waitForProjects(queryClient, user.id)
  await screen.findByLabelText('이름')
  const title = screen.getByRole('heading', { name: heading, level: 1 })
  expect(title).toHaveAttribute('title', heading)
})

test('편집 중 일반 재조회 실패는 입력값을 유지하고 취소하면 실패 안내를 보여 준다', async () => {
  let requests = 0
  let failure = false
  let listFailure = false
  const held = holdResponse()
  server.use(
    http.get(endpoint(toolEditor.listPath), () => {
      if (!listFailure) return HttpResponse.json([tool])
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
    http.get(endpoint(toolEditor.detailPath), async () => {
      requests += 1
      if (!failure) return HttpResponse.json(toolDetailOutput)
      await held.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input, router, heading } = await openEditor(toolEditor)
  expect(heading).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  expect(name).toHaveValue('변경한 이름')

  failure = true
  refocus()
  await waitFor(() => expect(requests).toBe(2))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  held.release()
  await waitFor(() => expect(queryClient.getQueryState(['tool', user.id, project.id, tool.id])?.status).toBe('error'))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()

  listFailure = true
  await input.click(screen.getByRole('button', { name: '취소' }))
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(screen.queryByRole('link', { name: tool.name })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: `${tool.name} 편집`, level: 1 })).not.toBeInTheDocument()
})

test('TC 편집은 연 시점 리비전과 기준 표시로 저장한다', async () => {
  let revision = 1
  let detailRequests = 0
  let saved: unknown
  server.use(
    http.get(endpoint(caseEditor.listPath), () => {
      return HttpResponse.json([revision === 1 ? item : { ...item, revision: 2, name: rev2Case.name }])
    }),
    http.get(endpoint(caseEditor.detailPath), () => {
      detailRequests += 1
      return HttpResponse.json(revision === 1 ? caseOutput : rev2Case)
    }),
    http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(rev2Case)
    }),
  )
  server.use(categoriesResponse([payment]))
  const { queryClient, input, heading } = await openEditor(caseEditor)
  expect(heading).toBeVisible()
  expect(screen.getByText('기준 rev.1')).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  revision = 2
  refocus()
  await waitFor(() => expect(detailRequests).toBe(2))
  await waitFor(() =>
    expect(queryClient.getQueryData<CaseDetail>(['test-case', user.id, project.id, item.id])?.revision).toBe(2),
  )
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByText('기준 rev.1')).toBeVisible()
  await input.click(screen.getByRole('combobox', { name: '분류 (선택)' }))
  await input.click(await screen.findByRole('option', { name: '결제' }))
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ expectedRevision: 1, name: '변경한 이름', categoryIds: [payment.id] })
})

test('TC 편집 중 상세 일반 재조회 실패는 입력을 유지하고 취소하면 목록을 다시 읽는다', async () => {
  let failure = false
  let listFailure = false
  let detailRequests = 0
  const held = holdResponse()
  server.use(
    http.get(endpoint(caseEditor.listPath), () => {
      if (!listFailure) return HttpResponse.json([item])
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
    http.get(endpoint(caseEditor.detailPath), async () => {
      detailRequests += 1
      if (!failure) return HttpResponse.json(caseOutput)
      await held.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input, router, heading } = await openEditor(caseEditor)
  expect(heading).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')
  failure = true
  refocus()
  await waitFor(() => expect(detailRequests).toBe(2))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  held.release()
  await waitFor(() =>
    expect(queryClient.getQueryState(['test-case', user.id, project.id, item.id])?.status).toBe('error'),
  )
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  listFailure = true
  await input.click(screen.getByRole('button', { name: '취소' }))
  await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
  expect(await screen.findByRole('alert')).toHaveTextContent('목록을 불러오지 못했습니다.')
  expect(screen.getByRole('button', { name: '다시 시도' })).toBeVisible()
  expect(screen.queryByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).not.toBeInTheDocument()
})

test('TC 상세 재조회가 접근 거절이면 편집 폼을 숨기고 목록과 같은 오류를 보여 준다', async () => {
  let forbidden = false
  let detailRequests = 0
  server.use(
    http.get(endpoint(caseEditor.detailPath), () => {
      detailRequests += 1
      if (!forbidden) return HttpResponse.json(caseOutput)
      return HttpResponse.json<ContractError>(
        { code: 'FORBIDDEN', reason: 'Forbidden', retryable: false },
        { status: 403 },
      )
    }),
  )
  const { heading } = await openEditor(caseEditor)
  expect(heading).toBeVisible()
  expect(document.title).toBe(`${caseEditor.heading} | qarness`)
  forbidden = true
  refocus()
  await waitFor(() => expect(detailRequests).toBe(2))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('접근 권한이 없습니다.')
  expect(alert).toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  expect(document.title).toBe('접근 권한이 없습니다. | qarness')
  expect(screen.queryByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).not.toBeInTheDocument()
  // 입력하던 값을 되살릴 수 있게 폼은 남기되 보이지 않는다.
  expect(screen.getByLabelText('이름')).not.toBeVisible()
})

test('Tool의 네 칸이 비면 문구 네 개와 첫 오류 초점을 보이고 요청하지 않으며 고친 칸의 오류만 지운다', async () => {
  const { queryClient, input } = show(`/tools/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByLabelText('이름')
  expect(screen.getByRole('heading', { name: '새 Tool', level: 1 })).toBeVisible()
  const requests: string[] = []
  server.use(
    http.post(endpoint(toolEditor.listPath), () => {
      requests.push('create')
      return HttpResponse.json({}, { status: 201 })
    }),
  )
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByText('이름을 입력하세요')).toBeVisible()
  expect(screen.getByText('용도를 입력하세요')).toBeVisible()
  expect(screen.getByText('브라우저가 필요한지 선택하세요')).toBeVisible()
  expect(screen.getByText('사용법을 입력하세요')).toBeVisible()
  expect(screen.getByLabelText('이름')).toHaveFocus()
  expect(screen.getByLabelText('이름')).toHaveAttribute('aria-invalid', 'true')
  expect(screen.getByLabelText('이름')).toHaveAttribute('aria-describedby', 'tool-name-error')
  expect(screen.getByText('이름을 입력하세요')).toHaveAttribute('id', 'tool-name-error')
  expect(screen.getByLabelText('용도')).toHaveAttribute('aria-describedby', 'tool-purpose-error')
  expect(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' })).toHaveAttribute(
    'aria-describedby',
    'tool-browser-error',
  )
  expect(screen.getByLabelText('사용법')).toHaveAttribute('aria-describedby', 'tool-body-error')
  expect(requests).toEqual([])

  await input.type(screen.getByLabelText('이름'), '이름')
  expect(screen.queryByText('이름을 입력하세요')).not.toBeInTheDocument()
  expect(screen.getByText('용도를 입력하세요')).toBeVisible()
  expect(screen.getByText('브라우저가 필요한지 선택하세요')).toBeVisible()
  expect(screen.getByText('사용법을 입력하세요')).toBeVisible()
})

test('Tool에서 사용법만 공백이면 사용법에 초점을 두고 요청하지 않는다', async () => {
  const requests: string[] = []
  server.use(
    http.post(endpoint(toolEditor.listPath), () => {
      requests.push('create')
      return HttpResponse.json({}, { status: 201 })
    }),
  )
  const { queryClient, input } = show(`/tools/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 Tool', level: 1 })
  await input.type(screen.getByLabelText('이름'), '이름')
  await input.type(screen.getByLabelText('용도'), '용도')
  await input.click(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }))
  await input.click(await screen.findByRole('option', { name: '불필요' }))
  await input.type(screen.getByLabelText('사용법'), '   ')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByText('사용법을 입력하세요')).toBeVisible()
  expect(screen.getByLabelText('사용법')).toHaveFocus()
  expect(screen.queryByText('이름을 입력하세요')).not.toBeInTheDocument()
  expect(requests).toEqual([])
})

test('사용법이 빈 기존 Tool을 열어 채운 뒤 저장하면 요청을 한 번만 보낸다', async () => {
  const emptyBodyTool: ToolListItem = { ...tool, bodyMarkdown: '' }
  let requests = 0
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${emptyBodyTool.id}`), () =>
      HttpResponse.json(asToolDetail(emptyBodyTool)),
    ),
    http.put(endpoint(`/projects/${project.id}/tools/${emptyBodyTool.id}`), async ({ request }) => {
      requests += 1
      saved = await request.json()
      return HttpResponse.json({ ...asToolDetail(emptyBodyTool), bodyMarkdown: '채운 사용법', revision: 2 })
    }),
  )
  const { queryClient, input, router } = show(`/tools/${emptyBodyTool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${emptyBodyTool.name} 편집`, level: 1 })).toBeVisible()
  expect(screen.getByLabelText('사용법')).toHaveValue('')
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '이름만 고침')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByText('사용법을 입력하세요')).toBeVisible()
  expect(screen.getByLabelText('사용법')).toHaveFocus()
  expect(requests).toBe(0)
  await input.type(screen.getByLabelText('사용법'), '채운 사용법')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(requests).toBe(1))
  expect(saved).toMatchObject({ bodyMarkdown: '채운 사용법', expectedRevision: 1 })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
})

test('Tool 이름이 겹치면 이름 칸 아래에 오류를 보이고 입력을 남긴 채 이름에 초점을 둔다', async () => {
  server.use(
    http.post(endpoint(toolEditor.listPath), () =>
      HttpResponse.json<ContractError>({ code: 'TOOL_NAME_TAKEN', reason: 'Taken', retryable: false }, { status: 409 }),
    ),
  )
  const { queryClient, input } = show(`/tools/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 Tool', level: 1 })
  await input.type(screen.getByLabelText('이름'), '주문 확인')
  await input.type(screen.getByLabelText('용도'), '용도')
  await input.click(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }))
  await input.click(await screen.findByRole('option', { name: '필요' }))
  await input.type(screen.getByLabelText('사용법'), '사용법')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  const name = screen.getByLabelText('이름')
  expect(await screen.findByText('이 프로젝트에 같은 이름의 Tool 정의가 있습니다.')).toBeVisible()
  expect(name).toHaveValue('주문 확인')
  expect(name).toHaveAttribute('aria-invalid', 'true')
  expect(name).toHaveAttribute('aria-describedby', 'tool-name-error')
  expect(name).toHaveFocus()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  await input.type(name, ' 2')
  expect(screen.queryByText('이 프로젝트에 같은 이름의 Tool 정의가 있습니다.')).not.toBeInTheDocument()
  expect(name).not.toHaveAttribute('aria-invalid')
  expect(name).toHaveValue('주문 확인 2')
})

test('저장 응답을 붙잡은 동안 다른 화면으로 가면 응답 뒤에도 그 화면에 머물고 목록은 무효화한다', async () => {
  const held = holdRequest()
  server.use(
    caseListResponse([item]),
    caseDetailResponse(),
    http.put(endpoint(caseEditor.detailPath), async () => {
      await held.waitForRelease()
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await input.click(await screen.findByRole('link', { name: item.name }))
  expect(await screen.findByRole('heading', { name: item.name, level: 1 })).toBeVisible()
  await input.click(screen.getByRole('link', { name: '편집' }))
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(screen.getByRole('button', { name: '저장' }))
  await held.started
  const nav = screen.getByRole('navigation', { name: '사이드바' })
  await input.click(within(nav).getByRole('link', { name: '받은 일' }))
  expect(await screen.findByRole('heading', { name: '받은 일', level: 1 })).toBeVisible()
  held.release()
  await waitFor(() =>
    expect(queryClient.getQueryState(testCases(user.id, project.id).queryKey)?.isInvalidated).toBe(true),
  )
  expect(router.state.location.pathname).toBe('/inbox')
  expect(screen.getByRole('heading', { name: '받은 일', level: 1 })).toBeVisible()
})

test.each([
  {
    label: 'Tool',
    path: `/tools/${tool.id}/edit?project=QB`,
    title: `${tool.name} 편집`,
    handlers: [
      http.get(endpoint(`/projects/${projectB.id}/tools/${tool.id}`), () => HttpResponse.json(toolDetailOutput)),
    ],
  },
  {
    label: 'TC',
    path: `/tcs/${item.id}/edit?project=QB`,
    title: `${item.key} ${item.name} 편집`,
    handlers: [
      http.get(endpoint(`/projects/${projectB.id}/tools`), () => HttpResponse.json([])),
      http.get(endpoint(`/projects/${projectB.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    ],
  },
])('$label 편집 주소를 새로 그려도 같은 항목과 프로젝트가 열린다', async ({ path, title, handlers }) => {
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])),
    ...handlers,
  )
  const first = show(path)
  await waitForProjects(first.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: title, level: 1 })).toBeVisible()
  expect(screen.getByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  expect(screen.getByLabelText('이름')).toBeVisible()
  first.view.unmount()
  cleanup()

  localStorage.setItem(`qarness-web:project:${user.id}`, project.id)
  const second = show(path)
  await waitForProjects(second.queryClient, user.id)
  expect(await screen.findByRole('heading', { name: title, level: 1 })).toBeVisible()
  expect(screen.getByRole('button', { name: `${projectB.name} · 프로젝트 선택` })).toBeVisible()
  expect(screen.getByLabelText('이름')).toBeVisible()
})

test('저장 중에는 같은 순간 두 번 눌러도 요청이 하나이고 버튼 초점을 유지한다', async () => {
  const held = holdRequest()
  let requests = 0
  server.use(
    caseDetailResponse(),
    http.put(endpoint(caseEditor.detailPath), async () => {
      requests += 1
      await held.waitForRelease()
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  const { router } = await openEditor(caseEditor)
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  save.focus()
  const form = save.closest('form')
  expect(form).not.toBeNull()
  act(() => {
    form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
  await held.started
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(save).toHaveFocus()
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20))
  })
  expect(requests).toBe(1)
  held.release()
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('편집 화면에서 다른 프로젝트를 고르면 그 프로젝트의 목록으로 가고 같은 프로젝트는 그대로 남는다', async () => {
  const requested: string[] = []
  server.use(
    http.get(endpoint('/projects'), () => HttpResponse.json([project, projectB])),
    toolListResponse([tool]),
    toolDetailResponse(),
    http.get(endpoint(`/projects/${projectB.id}/tools`), () => {
      requested.push('B tools')
      return HttpResponse.json([])
    }),
  )
  const { input, router, heading } = await openEditor(toolEditor)
  expect(heading).toBeVisible()
  await input.click(screen.getByRole('button', { name: `${project.name} · 프로젝트 선택` }))
  const menu = await screen.findByRole('menu')
  await input.click(within(menu).getByRole('menuitemradio', { name: project.name }))
  expect(router.state.location.pathname).toBe(`/tools/${tool.id}/edit`)
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(project.key)
  expect(screen.getByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()

  await input.click(screen.getByRole('button', { name: `${project.name} · 프로젝트 선택` }))
  const nextMenu = await screen.findByRole('menu')
  await input.click(within(nextMenu).getByRole('menuitemradio', { name: projectB.name }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
  expect(new URLSearchParams(router.state.location.searchStr).get('project')).toBe(projectB.key)
  expect(await screen.findByRole('heading', { name: '등록된 Tool이 없습니다', level: 2 })).toBeVisible()
  expect(requested).toEqual(['B tools'])
})

test.each([
  { kind: 'tool', path: '/tools/new' },
  { kind: 'tc', path: '/tcs/new' },
  { kind: 'tool', path: `/tools/${tool.id}/edit` },
  { kind: 'tc', path: `/tcs/${item.id}/edit` },
])('$path 주소의 프로젝트에 접근할 수 없으면 목록과 같은 프로젝트 없음 안내를 보인다', async ({ path }) => {
  const { queryClient } = show(`${path}?project=NOACCESS`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByText('프로젝트를 찾을 수 없습니다.')).toBeVisible()
  expect(screen.getByText('사이드바에서 다른 프로젝트를 선택하세요.')).toBeVisible()
  expect(screen.queryByLabelText('이름')).not.toBeInTheDocument()
})

test('편집 첫 읽기는 불러오는 중만 보이고 실패하면 다시 시도로 폼을 연다', async () => {
  const requested = holdResponse()
  const held = holdResponse()
  let succeed = false
  server.use(
    http.get(endpoint(toolEditor.detailPath), async () => {
      requested.release()
      if (succeed) return HttpResponse.json(toolDetailOutput)
      await held.pending
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { queryClient, input } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await requested.pending
  const status = await screen.findByRole('status')
  expect(status).toHaveTextContent('불러오는 중')
  expect(screen.queryByText('목록이 표시될 때까지 잠시 기다려 주세요.')).not.toBeInTheDocument()
  held.release()
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('불러오지 못했습니다.')
  expect(screen.queryByText('목록을 불러오지 못했습니다.')).not.toBeInTheDocument()
  succeed = true
  await input.click(screen.getByRole('button', { name: '다시 시도' }))
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  expect(screen.getByLabelText('이름')).toHaveValue(tool.name)
})

test.each([
  { route: 'tcs', endpointName: 'test-cases', label: 'TC', id: item.id, code: 'NOT_FOUND', status: 404 },
  { route: 'tcs', endpointName: 'test-cases', label: 'TC', id: 'zzz', code: 'INVALID_PAYLOAD', status: 422 },
  { route: 'tools', endpointName: 'tools', label: 'Tool', id: tool.id, code: 'NOT_FOUND', status: 404 },
  { route: 'tools', endpointName: 'tools', label: 'Tool', id: 'zzz', code: 'INVALID_PAYLOAD', status: 422 },
])(
  '$label 편집 첫 조회가 $status이면 목록 링크와 없는 항목 안내를 보인다',
  async ({ route, endpointName, id, code, status }) => {
    server.use(
      http.get(endpoint(`/projects/${project.id}/${endpointName}/${id}`), () =>
        HttpResponse.json<ContractError>({ code, reason: code, retryable: false }, { status }),
      ),
    )
    const { queryClient } = show(`/${route}/${id}/edit?project=${project.key}`)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      route === 'tcs' ? 'TC를 찾을 수 없습니다' : 'Tool을 찾을 수 없습니다',
    )
    expect(screen.getByRole('link', { name: '목록으로' })).toHaveAttribute('href', `/${route}?project=${project.key}`)
    expect(screen.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('이름')).not.toBeInTheDocument()
  },
)

test('재조회가 503 뒤 새 리비전으로 성공해도 입력과 기준 리비전을 유지하고 그 기준으로 저장한다', async () => {
  let detailRequests = 0
  let phase: 'rev1' | 'unavailable' | 'rev2' = 'rev1'
  const held = holdRequest()
  let saved: unknown
  server.use(
    http.get(endpoint(toolEditor.detailPath), async () => {
      detailRequests += 1
      if (phase === 'unavailable') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      if (phase === 'rev2') {
        await held.waitForRelease()
      }
      return HttpResponse.json(phase === 'rev1' ? toolDetailOutput : rev2ToolDetail)
    }),
    http.put(endpoint(toolEditor.detailPath), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(rev2ToolDetail)
    }),
  )
  const { queryClient, input, router, heading } = await openEditor(toolEditor)
  expect(heading).toBeVisible()
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '변경한 이름')

  phase = 'unavailable'
  visibilityRefetch()
  await waitFor(() => expect(detailRequests).toBe(2))
  await waitFor(() => expect(queryClient.getQueryState(['tool', user.id, project.id, tool.id])?.status).toBe('error'))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByText('기준 rev.1')).toBeVisible()
  expect(screen.getByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()

  phase = 'rev2'
  visibilityRefetch()
  await held.started
  await waitFor(() => expect(detailRequests).toBe(3))
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByText('기준 rev.1')).toBeVisible()
  expect(screen.getByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  held.release()
  await waitFor(() =>
    expect(queryClient.getQueryData<ToolDetail>(['tool', user.id, project.id, tool.id])?.revision).toBe(2),
  )
  expect(screen.getByLabelText('이름')).toHaveValue('변경한 이름')
  expect(screen.getByText('기준 rev.1')).toBeVisible()

  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ expectedRevision: 1, name: '변경한 이름' })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
})

test('저장 실패 뒤 입력을 유지해 다시 저장하고 입력 검사에 막히면 이전 서버 오류를 지운다', async () => {
  let requests = 0
  server.use(
    http.post(endpoint(toolEditor.listPath), () => {
      requests += 1
      if (requests === 1) return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json({ ...tool, revision: 2 }, { status: 201 })
    }),
  )
  const { queryClient, input, router } = show(`/tools/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByLabelText('이름')
  const name = screen.getByLabelText('이름')
  await input.type(name, '주문 확인')
  await input.type(screen.getByLabelText('용도'), '용도')
  await input.click(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }))
  await input.click(await screen.findByRole('option', { name: '필요' }))
  await input.type(screen.getByLabelText('사용법'), '사용법')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(name).toHaveValue('주문 확인')
  expect(screen.getByLabelText('용도')).toHaveValue('용도')
  expect(screen.getByLabelText('사용법')).toHaveValue('사용법')

  await input.clear(name)
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByText('이름을 입력하세요')).toBeVisible()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(name).toHaveFocus()
  await input.type(name, '주문 확인')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(requests).toBe(2))
  await waitFor(() => expect(router.state.location.pathname).toBe('/tools'))
})

test('Tool 저장 응답을 기다리는 동안 입력과 브라우저 선택을 막고 실패하면 다시 편집할 수 있다', async () => {
  const held = holdRequest()
  server.use(
    toolDetailResponse(),
    http.put(endpoint(toolEditor.detailPath), async () => {
      await held.waitForRelease()
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { input } = await openEditor(toolEditor)
  const name = screen.getByLabelText('이름')
  const trigger = screen.getByRole('combobox', { name: '실행에 필요한 브라우저' })
  const form = name.closest('form')
  expect(form).not.toBeNull()
  name.focus()
  fireEvent.submit(form!)
  await held.started
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).toHaveAttribute('aria-disabled', 'true'))
  expect(name).toHaveProperty('readOnly', true)
  expect(screen.getByLabelText('용도')).toHaveProperty('readOnly', true)
  expect(screen.getByLabelText('사용법')).toHaveProperty('readOnly', true)
  expect(trigger).toHaveAttribute('aria-disabled', 'true')
  expect(name).toHaveFocus()
  await input.type(name, ' 변경')
  expect(name).toHaveValue(tool.name)
  await input.click(trigger)
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()

  held.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  expect(name).toHaveProperty('readOnly', false)
  expect(trigger).not.toHaveAttribute('aria-disabled')
  await input.click(trigger)
  expect(await screen.findByRole('listbox')).toBeVisible()
})

test.each(['저장', '취소'])('분류를 빼고 %s하면 목록 조건과 결과에 맞는 초점을 복원한다', async (action) => {
  const another = {
    ...item,
    id: 'other',
    key: 'QA-002',
    name: '다른 검사',
    categories: [payment],
    categoryIds: [payment.id],
  }
  let categories = [payment]
  let saved: unknown
  const current = () => ({ categories, categoryIds: categories.map((category) => category.id) })
  server.use(
    categoriesResponse([payment]),
    caseDetailResponse({ ...caseOutput, ...current() }),
    http.get(endpoint(caseEditor.listPath), () => HttpResponse.json([{ ...item, ...current() }, another])),
    http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
      saved = await request.json()
      categories = []
      return HttpResponse.json({ ...rev2Case, ...current() })
    }),
  )
  const { input, router } = await openEditor({
    ...caseEditor,
    path: `${caseEditor.path}&q=검사&category=${payment.id}`,
  })
  await input.click(await screen.findByRole('button', { name: '결제 빼기' }))
  await input.click(screen.getByRole('button', { name: action }))
  if (action === '취소') await input.click(await screen.findByRole('button', { name: '떠나기' }))
  await screen.findByRole('link', { name: another.name })
  expect(router.state.location.search).toMatchObject({ q: '검사', category: payment.id })
  if (action === '저장') {
    expect(saved).toMatchObject({ categoryIds: [] })
    expect(screen.getByLabelText('이름 · 키 검색')).toHaveFocus()
  } else {
    expect(screen.getByRole('link', { name: item.name })).toHaveFocus()
  }
})

test.each(['저장 전에 읽은 목록', '저장 거절 뒤 다시 읽은 목록'])(
  '%s에서 분류가 삭제됐으면 검색해도 남는 오류로 저장을 막고 태그를 빼면 저장한다',
  async (when) => {
    const rejected = when === '저장 거절 뒤 다시 읽은 목록'
    const bodies: { categoryIds: string[] }[] = []
    let deleted = !rejected
    server.use(
      http.get(endpoint(`/projects/${project.id}/tc-categories`), () =>
        HttpResponse.json(deleted ? [login] : [payment, login]),
      ),
      caseDetailResponse({ ...caseOutput, categories: [payment], categoryIds: [payment.id] }),
      http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
        bodies.push((await request.json()) as { categoryIds: string[] })
        if (deleted && bodies.at(-1)?.categoryIds.includes(payment.id)) {
          return HttpResponse.json<ContractError>(
            { code: 'CATEGORY_DELETED', reason: 'deleted', retryable: false },
            { status: 409 },
          )
        }
        if (bodies.length === 1 && rejected) {
          deleted = true
          return HttpResponse.json<ContractError>(
            { code: 'CATEGORY_DELETED', reason: 'deleted', retryable: false },
            { status: 409 },
          )
        }
        return HttpResponse.json(rev2Case)
      }),
    )
    const { input, router } = await openEditor(caseEditor)
    const save = screen.getByRole('button', { name: '저장' })
    await screen.findByRole('button', { name: rejected ? '결제 빼기' : '결제 (삭제됨) 빼기' })
    await input.click(save)
    const field = screen.getByRole('combobox', { name: '분류 (선택)' })
    const message = '분류가 삭제됐습니다. 해당 태그를 빼고 다시 저장하세요.'
    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    await screen.findByRole('button', { name: '결제 (삭제됨) 빼기' })
    expect(field).toHaveFocus()
    await input.type(field, '로')
    await input.keyboard('{Escape}')
    expect(screen.getByRole('alert')).toHaveTextContent(message)
    expect(bodies).toHaveLength(rejected ? 1 : 0)

    await input.click(screen.getByRole('button', { name: '결제 (삭제됨) 빼기' }))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await input.click(save)
    await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
    expect(bodies.at(-1)?.categoryIds).toEqual([])
  },
)

test('분류는 10개까지 고르고 한도에서는 고른 분류를 빼는 것만 된다', async () => {
  const many = Array.from({ length: 11 }, (_, index) => ({
    id: `c1a7e9d2-4b8f-4f0a-9e2d-6a5b3c1d${String(index).padStart(4, '0')}`,
    name: `분류${String(index).padStart(2, '0')}`,
    tcCount: 0,
  }))
  const chosen = many.slice(0, 10)
  server.use(
    categoriesResponse(many),
    caseDetailResponse({ ...caseOutput, categories: chosen, categoryIds: chosen.map((category) => category.id) }),
  )
  const { input } = await openEditor(caseEditor)
  await input.click(screen.getByRole('combobox', { name: '분류 (선택)' }))
  expect(await screen.findByRole('status')).toHaveTextContent('최대 10개까지 고를 수 있습니다.')
  const extra = screen.getByRole('option', { name: '분류10' })
  expect(extra).toHaveAttribute('aria-disabled', 'true')
  await input.click(extra)
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(10)

  await input.click(screen.getByRole('option', { name: '분류00' }))
  expect(extra).not.toHaveAttribute('aria-disabled')
  await input.click(extra)
  expect(screen.getByRole('button', { name: '분류10 빼기' })).toBeVisible()
})

test.each([
  { role: '관리자', isAdmin: true, guidance: '원하는 분류가 없으면 프로젝트 설정(새 탭)에서 추가하세요.', links: 1 },
  { role: '일반', isAdmin: false, guidance: '원하는 분류가 없으면 관리자에게 요청하세요.', links: 0 },
] as const)('$role 사용자에게 맞는 분류 추가 안내를 열린 목록에 보인다', async ({ isAdmin, guidance, links }) => {
  server.use(
    http.get(endpoint('/me'), () => HttpResponse.json({ ...user, isAdmin })),
    categoriesResponse([payment]),
    caseDetailResponse(),
  )
  const { input } = await openEditor(caseEditor)
  await input.click(screen.getByRole('combobox', { name: '분류 (선택)' }))
  await waitFor(() => expect(document.body).toHaveTextContent(guidance))
  const settings = screen.queryAllByRole('link', { name: '프로젝트 설정(새 탭)' })
  expect(settings).toHaveLength(links)
  // 새 탭에서 쓰려면 로그인한 탭의 정보를 이어받아야 한다.
  for (const link of settings) {
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'opener')
    expect(link).toHaveAttribute('href', `/admin/projects/${project.id}#s-tc-categories`)
  }
})

test('목록을 다시 읽어 가리킨 분류의 자리가 바뀌면 따라가고 그대로면 직접 옮긴 스크롤을 둔다', async () => {
  const rows = ['가', '나', '다', '라'].map((name, index) => ({
    id: `c1a7e9d2-4b8f-4f0a-9e2d-6a5b3c1d${String(index).padStart(4, '0')}`,
    name,
    tcCount: 0,
  }))
  let categories = rows
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/tc-categories`), () => {
      requests += 1
      return HttpResponse.json(categories)
    }),
    caseDetailResponse(),
  )
  const { input } = await openEditor(caseEditor)
  await input.click(screen.getByRole('combobox', { name: '분류 (선택)' }))
  await screen.findByRole('option', { name: '라' })
  const listbox = screen.getByRole('listbox', { name: '분류 (선택) 후보' })
  // 한 줄이 32px이고 두 줄만 보이는 목록이다.
  const rect = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    if (this === listbox) return new DOMRect(0, 0, 200, 64)
    const index = [...listbox.children].indexOf(this)
    return index < 0 ? new DOMRect() : new DOMRect(0, index * 32 - listbox.scrollTop, 200, 32)
  })
  try {
    await input.keyboard('{ArrowDown}')
    expect(listbox.scrollTop).toBe(0)

    // 가리킨 「가」가 뒤로 밀리는 이름으로 바뀐다.
    categories = rows.map((row, index) => (index === 0 ? { ...row, name: '하' } : row))
    visibilityRefetch()
    await waitFor(() => expect(screen.getByRole('option', { name: '하' })).toBeInTheDocument())
    expect(listbox.scrollTop).toBe(64)

    listbox.scrollTop = 0
    const seen = requests
    visibilityRefetch()
    await waitFor(() => expect(requests).toBeGreaterThan(seen))
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(listbox.scrollTop).toBe(0)
  } finally {
    rect.mockRestore()
  }
})

function answer(status: number, body: object) {
  if (status === 200) return HttpResponse.json(body)
  const code = status === 403 ? 'FORBIDDEN' : status === 404 ? 'NOT_FOUND' : 'UNAVAILABLE'
  return HttpResponse.json({ code, retryable: false }, { status })
}

test.each([403, 404])('Tool 편집 중 상세 조회가 %s이면 폼을 감추고 다시 읽으면 입력을 되살린다', async (refusal) => {
  let status = 200
  server.use(http.get(endpoint(toolEditor.detailPath), () => answer(status, toolDetailOutput)))
  const { input } = await openEditor(toolEditor)
  const name = screen.getByLabelText('이름')
  await input.clear(name)
  await input.type(name, '입력하던 이름')

  status = refusal
  visibilityRefetch()
  const notice = refusal === 404 ? '프로젝트 또는 항목을 찾을 수 없습니다.' : '접근 권한이 없습니다.'
  expect(await screen.findByText(notice)).toBeVisible()
  expect(screen.queryByRole('button', { name: '저장' })).not.toBeInTheDocument()

  status = 200
  visibilityRefetch()
  expect(await screen.findByRole('textbox', { name: '이름' })).toHaveValue('입력하던 이름')
})

/** 감춘 폼의 입력과 태그는 보이지도, 조작되지도 않는다. */
function expectFormWithheld() {
  for (const field of screen.queryAllByLabelText('이름')) expect(field).not.toBeVisible()
  expect(screen.queryByRole('button', { name: '결제 빼기' })).not.toBeInTheDocument()
  expect(screen.queryByRole('combobox', { name: '분류 (선택)' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^(저장|만들기)$/ })).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
}

test.each([
  { form: '만들기', refused: '분류와 Tool', path: `/tcs/new?project=${project.key}`, refusal: 403 },
  { form: '편집', refused: '분류', path: caseEditor.path, refusal: 403 },
  { form: '편집', refused: '상세, 분류, Tool', path: caseEditor.path, refusal: 403 },
  { form: '편집', refused: '상세', path: caseEditor.path, refusal: 404 },
])(
  'TC $form 중 $refused 조회가 $refusal이면 다시 확인될 때까지 폼을 감추고 돌아오면 입력을 되살린다',
  async ({ refused, path, refusal }) => {
    let status = 200
    let requests = 0
    const reply = (name: string, body: object) => {
      requests += 1
      return answer(refused.includes(name) ? status : 200, body)
    }
    server.use(
      http.get(endpoint(`/projects/${project.id}/tc-categories`), () => reply('분류', [payment])),
      http.get(endpoint(`/projects/${project.id}/tools`), () => reply('Tool', [tool])),
      http.get(endpoint(caseEditor.detailPath), () => reply('상세', caseOutput)),
    )
    const { input } = show(path)
    const name = await screen.findByLabelText('이름')
    await input.clear(name)
    await input.type(name, '입력하던 이름')
    await input.click(screen.getByRole('combobox', { name: '분류 (선택)' }))
    await input.click(await screen.findByRole('option', { name: '결제' }))
    await input.keyboard('{Escape}')
    if (path !== caseEditor.path) await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
    await input.clear(screen.getByLabelText('제목'))
    await input.type(screen.getByLabelText('제목'), '입력하던 단계')
    await input.click(screen.getByRole('button', { name: '단독 실행 도움말' }))
    expect(screen.getByRole('dialog')).toBeVisible()

    status = refusal
    visibilityRefetch()
    const notice = refusal === 404 ? '프로젝트 또는 항목을 찾을 수 없습니다.' : '접근 권한이 없습니다.'
    expect(await screen.findByText(notice)).toBeVisible()
    await waitFor(expectFormWithheld)

    status = 503
    const seen = requests
    visibilityRefetch()
    await waitFor(() => expect(requests).toBeGreaterThan(seen))
    expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
    expectFormWithheld()

    status = 200
    await input.click(screen.getByRole('button', { name: '다시 시도' }))
    await waitFor(() => expect(screen.getByLabelText('이름')).toBeVisible())
    expect(screen.getByLabelText('이름')).toHaveValue('입력하던 이름')
    expect(screen.getByRole('button', { name: '결제 빼기' })).toBeVisible()
    expect(screen.getByLabelText('제목')).toHaveValue('입력하던 단계')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  },
)

test('거절된 적 없는 분류 조회 오류에서는 TC 폼의 입력과 태그를 그대로 둔다', async () => {
  let status = 200
  server.use(
    http.get(endpoint(`/projects/${project.id}/tc-categories`), () => answer(status, [payment])),
    caseDetailResponse({ ...caseOutput, categories: [payment], categoryIds: [payment.id] }),
  )
  const { input, queryClient } = await openEditor(caseEditor)
  await input.type(screen.getByLabelText('이름'), ' 고침')
  status = 503
  visibilityRefetch()
  await waitFor(() => expect(queryClient.getQueryState(['tc-categories', user.id, project.id])?.status).toBe('error'))
  expect(screen.getByLabelText('이름')).toBeVisible()
  expect(screen.getByLabelText('이름')).toHaveValue(`${caseOutput.name} 고침`)
  expect(screen.getByRole('button', { name: '결제 빼기' })).toBeVisible()
  expect(screen.getByRole('button', { name: '저장' })).toBeVisible()
})

test('바뀐 내용 보기를 연 채 분류 조회가 거절되면 비교 창을 닫는다', async () => {
  let status = 200
  let stale = false
  server.use(
    http.get(endpoint(`/projects/${project.id}/tc-categories`), () => answer(status, [payment])),
    http.get(endpoint(caseEditor.detailPath), () => HttpResponse.json(stale ? conflictCase : caseOutput)),
    http.put(endpoint(caseEditor.detailPath), () => {
      stale = true
      return HttpResponse.json({ code: 'STALE_REVISION', retryable: false }, { status: 409 })
    }),
  )
  const { input } = await openEditor(caseEditor)
  await input.click(screen.getByRole('button', { name: '저장' }))
  const compare = await screen.findByRole('button', { name: '바뀐 내용 보기' })
  await waitFor(() => expect(compare).not.toHaveAttribute('aria-disabled'))
  await input.click(compare)
  expect(await screen.findByRole('dialog')).toBeVisible()
  status = 403
  visibilityRefetch()
  expect(await screen.findByText('접근 권한이 없습니다.')).toBeVisible()
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
})

test.each(['저장', '덮어쓰기'])('감춘 TC 폼은 %s 요청을 보내지 않는다', async (action) => {
  let status = 200
  let puts = 0
  let stale = false
  server.use(
    http.get(endpoint(`/projects/${project.id}/tc-categories`), () => answer(status, [payment])),
    http.get(endpoint(caseEditor.detailPath), () => HttpResponse.json(stale ? conflictCase : caseOutput)),
    http.put(endpoint(caseEditor.detailPath), () => {
      puts += 1
      stale = true
      return HttpResponse.json({ code: 'STALE_REVISION', retryable: false }, { status: 409 })
    }),
  )
  const { input } = await openEditor(caseEditor)
  const save = screen.getByRole('button', { name: '저장' })
  const form = save.closest('form')!
  if (action === '덮어쓰기') {
    await input.click(save)
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '내 수정으로 덮어쓰기' })).not.toHaveAttribute('aria-disabled'),
    )
  }
  const sent = puts
  status = 403
  visibilityRefetch()
  expect(await screen.findByText('접근 권한이 없습니다.')).toBeVisible()

  // 감춘 폼에 남은 버튼과 제출 처리기를 직접 부른다.
  if (action === '저장') fireEvent.submit(form)
  else fireEvent.click(within(form).getByText('내 수정으로 덮어쓰기'))
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(puts).toBe(sent)
})

test.each([caseEditor, toolEditor].flatMap((editor) => sessions.map((session) => ({ editor, session }))))(
  '$editor.heading 저장이 거절되면 세션을 확인한다 · $session',
  async ({ editor, session }) => {
    const { deny, check } = forbidWrite(server, user, session)
    server.use(caseDetailResponse(), toolDetailResponse(), http.put(endpoint(editor.detailPath), deny))
    const { input } = await openEditor(editor)
    await input.type(screen.getByLabelText('이름'), ' 수정')
    await input.click(screen.getByRole('button', { name: '저장' }))
    await check('이 화면에 접근할 권한이 없습니다.', '요청을 완료하지 못했습니다. 다시 시도하세요.')
  },
)

test.each(sessions)('Tool 만들기가 거절되면 세션을 확인한다 · %s', async (session) => {
  const { deny, check } = forbidWrite(server, user, session)
  server.use(http.post(endpoint(toolEditor.listPath), deny))
  const { input } = await openEditor({ path: '/tools/new?project=' + project.key, heading: '새 Tool' })
  await input.type(screen.getByLabelText('이름'), '주문')
  await input.type(screen.getByLabelText('용도'), '확인')
  await input.click(screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }))
  await input.click(await screen.findByRole('option', { name: '불필요' }))
  await input.type(screen.getByLabelText('사용법'), '실행')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await check('이 화면에 접근할 권한이 없습니다.', '요청을 완료하지 못했습니다. 다시 시도하세요.')
})
