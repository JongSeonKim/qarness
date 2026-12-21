import '@testing-library/jest-dom/vitest'

import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import { testCases } from '@/api/catalog'
import type { CaseDetail, ContractError, ToolDetail, ToolListItem } from '@/api/schema.gen'
import { rev2Case, rev2ToolDetail } from '@/test/catalog-conflict'
import {
  asToolDetail,
  caseDetailResponse,
  caseEditor,
  caseListResponse,
  caseOutput,
  endpoint,
  item,
  openEditor,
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
import { holdRequest, holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const server = setupCatalogServer()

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
      return HttpResponse.json([
        revision === 1 ? item : { ...item, revision: 2, name: rev2Case.name, category: '결제' },
      ])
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
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ expectedRevision: 1, name: '변경한 이름', category: '결제' })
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
  forbidden = true
  refocus()
  await waitFor(() => expect(detailRequests).toBe(2))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('접근 권한이 없습니다.')
  expect(alert).toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  expect(screen.queryByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).not.toBeInTheDocument()
  expect(screen.queryByLabelText('이름')).not.toBeInTheDocument()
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

test('Tool 편집은 불러오는 중을 보이고 없는 항목은 안내를 보인다', async () => {
  const held = holdRequest()
  server.use(
    http.get(endpoint(toolEditor.detailPath), async () => {
      await held.waitForRelease()
      return HttpResponse.json(toolDetailOutput)
    }),
  )
  const first = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(first.queryClient, user.id)
  await held.started
  expect(await screen.findByRole('status')).toHaveTextContent('불러오는 중')
  expect(screen.queryByText('프로젝트 또는 항목을 찾을 수 없습니다.')).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  first.view.unmount()
  cleanup()

  const missingId = 'ffffffff-ffff-4fff-8fff-ffffffffffff'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${missingId}`), () =>
      HttpResponse.json<ContractError>({ code: 'NOT_FOUND', reason: 'Not found', retryable: false }, { status: 404 }),
    ),
  )
  const second = show(`/tools/${missingId}/edit?project=${project.key}`)
  await waitForProjects(second.queryClient, user.id)
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('프로젝트 또는 항목을 찾을 수 없습니다.')
  expect(alert).toHaveTextContent('접근이 필요하면 관리자에게 문의하세요.')
  expect(screen.queryByLabelText('이름')).not.toBeInTheDocument()
})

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

test.each(['버튼', 'Control', 'Meta'])(
  '한글 조합 중 후보를 고른 뒤 늦은 입력이 와도 %s 저장은 선택값을 한 번만 보낸다',
  async (method) => {
    const saved: unknown[] = []
    server.use(
      caseDetailResponse(caseOutput),
      http.get(endpoint(caseEditor.listPath), () =>
        HttpResponse.json([
          { ...item, category: '결제' },
          { ...item, id: 'other', category: '로그인' },
        ]),
      ),
      http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
        saved.push(await request.json())
        return HttpResponse.json(rev2Case)
      }),
    )
    const { input } = await openEditor(caseEditor)
    const field = screen.getByRole('combobox', { name: '분류 (선택)' })
    await input.click(field)
    fireEvent.compositionStart(field)
    fireEvent.input(field, { target: { value: '겨' }, isComposing: true })
    const option = await screen.findByRole('option', { name: '결제' })
    expect(screen.getAllByRole('option')).toHaveLength(1)
    await input.click(option)
    fireEvent.compositionEnd(field, { data: '겨' })
    fireEvent.input(field, { target: { value: '겨' } })
    expect(field).toHaveValue('결제')
    if (method === '버튼') await input.click(screen.getByRole('button', { name: '저장' }))
    else await input.keyboard(`{${method}>}{Enter}{/${method}}`)
    await waitFor(() => expect(saved).toEqual([expect.objectContaining({ category: '결제' })]))
  },
)

test('분류는 조합 확정 후 새 후보를 보여 주고 강조된 후보와 무관하게 정리한 입력을 단축키로 저장한다', async () => {
  let saved: unknown
  server.use(
    caseDetailResponse(caseOutput),
    http.get(endpoint(caseEditor.listPath), () => HttpResponse.json([{ ...item, category: '결제' }])),
    http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(rev2Case)
    }),
  )
  const { input } = await openEditor(caseEditor)
  const field = screen.getByRole('combobox', { name: '분류 (선택)' })
  await input.click(field)
  fireEvent.input(field, { target: { value: '😀'.repeat(51) } })
  expect(screen.getByRole('alert')).toHaveTextContent('50자')
  expect(screen.getByRole('button', { name: '저장' })).toHaveAttribute('aria-disabled', 'true')
  fireEvent.input(field, { target: { value: '  ' + '😀'.repeat(50) } })
  expect(screen.getByText('비워 두면 분류 없이 저장됩니다.')).toBeVisible()
  fireEvent.compositionStart(field)
  fireEvent.input(field, { target: { value: '결' }, isComposing: true })
  fireEvent.compositionEnd(field, { data: '결' })
  expect(await screen.findByRole('option', { name: '새 분류 · 결' })).toBeVisible()
  await input.keyboard('{ArrowDown}{Control>}{Enter}{/Control}')
  await waitFor(() => expect(saved).toMatchObject({ category: '결' }))
})

test.each(['저장', '취소'])('분류를 지우고 %s하면 목록 조건과 결과에 맞는 초점을 복원한다', async (action) => {
  const another = { ...item, id: 'other', key: 'QA-002', name: '다른 검사', category: '계정' }
  let category: string | null = '계정'
  server.use(
    caseDetailResponse({ ...caseOutput, category }),
    http.get(endpoint(caseEditor.listPath), () => HttpResponse.json([{ ...item, category }, another])),
    http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
      category = ((await request.json()) as { category: string | null }).category
      return HttpResponse.json({ ...rev2Case, category })
    }),
  )
  const { input, router } = await openEditor({ ...caseEditor, path: caseEditor.path + '&q=검사&category=name%3A계정' })
  await input.clear(screen.getByRole('combobox', { name: '분류 (선택)' }))
  await input.click(screen.getByRole('button', { name: action }))
  await screen.findByRole('link', { name: another.name })
  expect(router.state.location.search).toMatchObject({ q: '검사', category: 'name:계정' })
  if (action === '저장') {
    expect(category).toBeNull()
    expect(screen.getByLabelText('이름 · 키 검색')).toHaveFocus()
  } else {
    expect(screen.getByRole('link', { name: item.name })).toHaveFocus()
  }
})

test.each([
  ['겨', '결제', true],
  ['ㄹ', '로그인', false],
  ['로그이', '로그인', false],
] as const)('마우스로 %s 조합이 먼저 끝나도 같은 자리에 있던 %s 후보를 저장한다', async (partial, name, pressed) => {
  let saved: unknown
  server.use(
    caseDetailResponse(),
    caseListResponse([{ ...item, category: name }]),
    http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(rev2Case)
    }),
  )
  const { input } = await openEditor(caseEditor)
  const field = screen.getByRole('combobox', { name: '분류 (선택)' })
  await input.click(field)
  fireEvent.compositionStart(field)
  fireEvent.input(field, { target: { value: partial }, isComposing: true })
  const row = await screen.findByRole('option', { name })
  if (pressed) fireEvent.pointerDown(row)
  fireEvent.compositionEnd(field, { data: partial })
  fireEvent.input(field, { target: { value: partial } })
  if (!pressed) {
    expect(screen.getAllByRole('option').map((el) => el.textContent)).toEqual([name, `새 분류 · ${partial}`])
    fireEvent.pointerDown(row)
  }
  const first = screen.getAllByRole('option')[0]!
  fireEvent.pointerUp(first)
  fireEvent.click(first)
  fireEvent.input(field, { target: { value: partial } })
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ category: name })
})

test('분류 후보는 완전 일치, 접두어, 나머지 순서로 표시하고 Esc로 닫는다', async () => {
  server.use(
    caseDetailResponse(),
    caseListResponse(['가결제', '결제', '결제 확인'].map((category, i) => ({ ...item, id: String(i), category }))),
  )
  const { input } = await openEditor(caseEditor)
  const field = screen.getByRole('combobox', { name: '분류 (선택)' })
  await input.type(field, '결제')
  expect((await screen.findAllByRole('option')).map((row) => row.textContent)).toEqual(['결제', '결제 확인', '가결제'])
  await input.keyboard('{Escape}')
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
  expect(field).toHaveFocus()
  fireEvent.input(field, { target: { value: '결\0제' } })
  expect(screen.getByRole('alert')).toHaveTextContent('분류에 사용할 수 없는 문자가 있습니다.')
})

test.each(['결제😀', '결제 확인', ''])('후보 선택 뒤 키 이벤트 없이 받은 입력 "%s"을 저장한다', async (value) => {
  let saved: unknown
  server.use(
    caseDetailResponse(),
    caseListResponse([{ ...item, category: '결제' }]),
    http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(rev2Case)
    }),
  )
  const { input } = await openEditor(caseEditor)
  const field = screen.getByRole('combobox', { name: '분류 (선택)' })
  await input.type(field, '결')
  await input.click(await screen.findByRole('option', { name: '결제' }))
  fireEvent.input(field, { target: { value } })
  expect.soft(field).toHaveValue(value)
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ category: value || null })
})
