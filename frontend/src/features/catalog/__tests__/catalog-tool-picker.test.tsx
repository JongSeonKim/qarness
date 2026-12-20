import '@testing-library/jest-dom/vitest'

import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test, vi } from 'vitest'

import { tools } from '@/api/catalog'
import type { ContractError, ToolListItem } from '@/api/schema.gen'
import {
  caseOutput,
  endpoint,
  item,
  project,
  setupCatalogServer,
  show,
  tool,
  user,
  visibilityRefetch,
} from '@/test/catalog-page'
import { holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const server = setupCatalogServer()

function captureFocusoutOnRemoval() {
  const dispatch = (node: Node) => {
    const active = document.activeElement
    if (active instanceof HTMLElement && node.contains(active)) {
      active.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: null }))
    }
  }
  const removeChild = Object.getOwnPropertyDescriptor(Node.prototype, 'removeChild')?.value as
    ((this: Node, child: Node) => Node) | undefined
  const remove = Object.getOwnPropertyDescriptor(Element.prototype, 'remove')?.value as
    ((this: Element) => void) | undefined
  if (!removeChild || !remove) throw new Error('DOM 제거 메서드를 찾지 못했습니다.')
  const removeChildSpy = vi.spyOn(Node.prototype, 'removeChild').mockImplementation(function (this: Node, child: Node) {
    dispatch(child)
    return removeChild.call(this, child)
  })
  const removeSpy = vi.spyOn(Element.prototype, 'remove').mockImplementation(function (this: Element) {
    dispatch(this)
    return remove.call(this)
  })
  return () => {
    removeChildSpy.mockRestore()
    removeSpy.mockRestore()
  }
}

test('TC 폼이 참조 Tool 목록을 처음 읽지 못하면 참조 Tool 자리에 오류와 다시 시도를 보이고 저장을 막는다', async () => {
  let phase: 'initial' | 'retry-fail' | 'success' = 'initial'
  const started = holdResponse()
  const held = holdResponse()
  let savedCase: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), async () => {
      if (phase === 'initial') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      if (phase === 'retry-fail') {
        started.release()
        await held.pending
        return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      }
      return HttpResponse.json([tool])
    }),
    http.post(endpoint(`/projects/${project.id}/test-cases`), async ({ request }) => {
      savedCase = await request.json()
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await input.type(screen.getByLabelText('이름'), '새 검사')
  await input.type(screen.getByLabelText('제목'), '단계 제목')
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  expect(screen.getByRole('button', { name: '만들기' })).toHaveAttribute('aria-disabled', 'true')
  expect(screen.queryByText('요청을 완료하지 못했습니다. 다시 시도하세요.')).not.toBeInTheDocument()

  const area = screen.getByText('참조 Tool').closest('fieldset')
  expect(area).not.toBeNull()
  phase = 'retry-fail'
  const retry = screen.getByRole('button', { name: '다시 시도' })
  retry.focus()
  await input.keyboard('{Enter}')
  await started.pending
  expect(area).toHaveFocus()
  expect(screen.getByRole('status')).toHaveTextContent('불러오는 중')
  expect(screen.queryByRole('button', { name: '다시 시도' })).not.toBeInTheDocument()
  held.release()
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  expect(area).toHaveFocus()
  expect(document.activeElement).not.toBe(document.body)

  phase = 'success'
  const retryAgain = screen.getByRole('button', { name: '다시 시도' })
  retryAgain.focus()
  await input.keyboard('{Enter}')
  expect(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' })).toBeVisible()
  expect(area).toHaveFocus()
  expect(document.activeElement).not.toBe(document.body)
  expect(screen.getByLabelText('이름')).toHaveValue('새 검사')
  expect(screen.getByLabelText('제목')).toHaveValue('단계 제목')
  expect(screen.getByRole('button', { name: '만들기' })).not.toHaveAttribute('aria-disabled')
  await input.click(screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const option = await screen.findByRole('option', { name: new RegExp(tool.name) })
  await input.click(option)
  expect(option).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(savedCase).toBeDefined())
  expect(savedCase).toMatchObject({ name: '새 검사', steps: [{ title: '단계 제목' }], toolIds: [tool.id] })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('TC 폼 참조 Tool 다시 시도가 빈 목록으로 성공하면 영역이 사라지고 초점이 폼 안에 남는다', async () => {
  let phase: 'fail' | 'empty' | 'other-empty' = 'fail'
  const started = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), async () => {
      if (phase === 'fail') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      if (phase === 'other-empty') {
        started.release()
        await held.pending
      }
      return HttpResponse.json([])
    }),
  )
  const first = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(first.queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  phase = 'empty'
  const retry = screen.getByRole('button', { name: '다시 시도' })
  retry.focus()
  await first.input.keyboard('{Enter}')
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  const form = screen.getByRole('button', { name: '만들기' }).closest('form')
  expect(form).not.toBeNull()
  expect(screen.getByLabelText('이름')).toHaveFocus()
  expect(form?.contains(document.activeElement)).toBe(true)
  first.view.unmount()
  cleanup()

  phase = 'fail'
  const second = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(second.queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  phase = 'other-empty'
  const retryAgain = screen.getByRole('button', { name: '다시 시도' })
  retryAgain.focus()
  await second.input.keyboard('{Enter}')
  await started.pending
  await second.input.click(screen.getByRole('button', { name: '개요 (선택)' }))
  const outline = screen.getByLabelText('개요')
  await second.input.click(outline)
  await second.input.type(outline, '작성 중')
  held.release()
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  expect(outline).toHaveFocus()
  expect(outline).toHaveValue('작성 중')
})

test('첫 조회 실패 뒤 다시 시도가 빈 목록이면 지워진 카드의 초점을 이름 입력으로 옮긴다', async () => {
  let calls = 0
  const started = holdResponse()
  const held = holdResponse()
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), async () => {
      calls += 1
      if (calls === 1) return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      started.release()
      await held.pending
      return HttpResponse.json([])
    }),
  )
  const { queryClient, input } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  expect(await screen.findByText('불러오지 못했습니다.')).toBeVisible()
  const retry = screen.getByRole('button', { name: '다시 시도' })
  retry.focus()
  await input.keyboard('{Enter}')
  await started.pending
  const area = screen.getByText('참조 Tool').closest('fieldset')
  if (!area) throw new Error('참조 Tool 영역을 찾지 못했습니다.')
  expect(area).toHaveFocus()
  const restore = captureFocusoutOnRemoval()
  act(() => {
    queryClient.setQueryData(tools(user.id, project.id).queryKey, [])
  })
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  restore()
  held.release()
  await waitFor(() => expect(queryClient.getQueryState(tools(user.id, project.id).queryKey)?.status).toBe('success'))
  expect(screen.getByLabelText('이름')).toHaveFocus()
})

test('TC 폼은 참조 Tool 목록을 한 번 읽었으면 뒤의 재조회 실패에도 저장을 막지 않는다', async () => {
  let phase: 'ok' | 'fail' = 'ok'
  let savedCase: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      if (phase === 'fail') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json([tool])
    }),
    http.post(endpoint(`/projects/${project.id}/test-cases`), async ({ request }) => {
      savedCase = await request.json()
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  expect(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' })).toBeVisible()
  phase = 'fail'
  visibilityRefetch()
  await waitFor(() => expect(queryClient.getQueryState(tools(user.id, project.id).queryKey)?.status).toBe('error'))
  expect(screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' })).toBeVisible()
  expect(screen.queryByText('불러오지 못했습니다.')).not.toBeInTheDocument()
  const save = screen.getByRole('button', { name: '만들기' })
  expect(save).not.toHaveAttribute('aria-disabled')
  await input.click(screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const option = await screen.findByRole('option', { name: new RegExp(tool.name) })
  await input.click(option)
  expect(option).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await input.type(screen.getByLabelText('이름'), '새 검사')
  await input.type(screen.getByLabelText('제목'), '단계 제목')
  await input.click(save)
  await waitFor(() => expect(savedCase).toBeDefined())
  expect(savedCase).toMatchObject({ name: '새 검사', steps: [{ title: '단계 제목' }], toolIds: [tool.id] })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('이름으로 찾아 마우스와 키보드로 각각 참조 Tool을 더하고 저장하면 그 ID들이 요청에 있다', async () => {
  const orderTool: ToolListItem = {
    ...tool,
    id: '33333333-3333-4333-8333-333333333333',
    key: 'QA-003',
    name: '주문 API 응답 확인',
  }
  const paymentTool: ToolListItem = {
    ...tool,
    id: '44444444-4444-4444-8444-444444444444',
    key: 'QA-004',
    name: '결제 확인',
  }
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([orderTool, paymentTool])),
    http.post(endpoint(`/projects/${project.id}/test-cases`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  await input.type(screen.getByLabelText('이름'), '도구 검사')
  await input.click(screen.getByRole('button', { name: '+ 단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '첫 단계')

  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  expect(search).toHaveFocus()
  expect(search).toHaveValue('')
  await input.type(search, ' api ')
  const orderOption = await screen.findByRole('option', { name: new RegExp(orderTool.name) })
  expect(screen.getAllByRole('option')).toHaveLength(1)
  await input.click(orderOption)
  expect(orderOption).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${orderTool.name} 빼기` })).toBeVisible()
  expect(search).toHaveFocus()
  expect(search).toHaveValue(' api ')
  expect(search).toHaveAttribute('aria-activedescendant', orderOption.id)

  await input.clear(search)
  await input.type(search, '결제')
  const paymentOption = await screen.findByRole('option', { name: new RegExp(paymentTool.name) })
  expect(screen.getAllByRole('option')).toHaveLength(1)
  expect(search).toHaveAttribute('aria-activedescendant', paymentOption.id)
  await input.keyboard('{Enter}')
  expect(paymentOption).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${paymentTool.name} 빼기` })).toBeVisible()
  expect(search).toHaveFocus()

  await input.keyboard('{Escape}')
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([orderTool.id, paymentTool.id])
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('저장된 TC에서 참조 Tool 칩을 빼고 저장하면 남은 ID만 요청에 있다', async () => {
  const otherTool: ToolListItem = {
    ...tool,
    id: '55555555-5555-4555-8555-555555555555',
    key: 'QA-005',
    name: '결제 확인',
  }
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool, otherTool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [tool.id, otherTool.id] }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [tool.id] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const secondChip = await screen.findByRole('button', { name: `${otherTool.name} 빼기` })
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  await input.click(secondChip)
  expect(screen.queryByRole('button', { name: `${otherTool.name} 빼기` })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Tool 이름으로 찾아 더하기' })).toHaveFocus()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([tool.id])
})

test('같은 Tool을 여러 번 골라도 칩이 하나이고 저장 요청에 ID가 겹치지 않는다', async () => {
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [tool.id] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const option = await screen.findByRole('option', { name: new RegExp(tool.name) })
  await input.keyboard('{Enter}')
  expect(option).toHaveAttribute('aria-selected', 'true')
  expect(screen.getAllByRole('button', { name: `${tool.name} 빼기` })).toHaveLength(1)
  await input.keyboard('{Enter}')
  expect(option).toHaveAttribute('aria-selected', 'false')
  expect(screen.queryByRole('button', { name: `${tool.name} 빼기` })).not.toBeInTheDocument()
  await input.keyboard('{Enter}')
  expect(option).toHaveAttribute('aria-selected', 'true')
  expect(screen.getAllByRole('button', { name: `${tool.name} 빼기` })).toHaveLength(1)
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([tool.id])
})

test('참조 Tool 검색 칸의 Enter와 저장 단축키로 저장 요청이 나가지 않는다', async () => {
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => {
      requests += 1
      return HttpResponse.json(caseOutput)
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  await input.type(search, '로그인')
  expect(fireEvent.keyDown(search, { key: 'Enter', ctrlKey: true })).toBe(false)
  expect(fireEvent.keyDown(search, { key: 'Enter', metaKey: true })).toBe(false)
  expect(fireEvent.keyDown(search, { key: 'Enter' })).toBe(false)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await input.keyboard('{Meta>}{Enter}{/Meta}')
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(requests).toBe(0)
  expect(await screen.findByRole('option', { name: new RegExp(tool.name) })).toHaveAttribute('aria-selected', 'true')
})

test('참조 Tool 목록에 없는 저장 ID는 칩에 그대로 보이고 저장 요청에서 사라지지 않는다', async () => {
  const unknownId = '99999999-9999-4999-8999-999999999999'
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [tool.id, unknownId] }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [tool.id, unknownId] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(await screen.findByRole('button', { name: `${unknownId} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([tool.id, unknownId])
})

test('참조 Tool 검색과 방향키는 목록을 따르고 Esc·바깥 클릭의 초점 규칙을 지킨다', async () => {
  const orderTool: ToolListItem = {
    ...tool,
    id: '66666666-6666-4666-8666-666666666666',
    key: 'QA-006',
    name: '주문 확인',
    purpose: '주문을 확인한다\n두 번째 줄',
  }
  const cancelTool: ToolListItem = {
    ...tool,
    id: '77777777-7777-4777-8777-777777777777',
    key: 'QA-007',
    name: '주문 취소',
    purpose: '주문을 취소한다',
  }
  const paymentTool: ToolListItem = {
    ...tool,
    id: '88888888-8888-4888-8888-888888888888',
    key: 'QA-008',
    name: '결제 확인',
    purpose: '결제 결과를 확인한다',
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([orderTool, cancelTool, paymentTool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const trigger = await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' })
  await input.click(trigger)
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  expect(search).toHaveFocus()
  expect(search).toHaveValue('')
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  expect(listbox).toHaveAttribute('aria-multiselectable', 'true')
  expect(within(listbox).getAllByRole('option')).toHaveLength(3)
  const orderOption = within(listbox).getByRole('option', { name: new RegExp(orderTool.name) })
  const cancelOption = within(listbox).getByRole('option', { name: new RegExp(cancelTool.name) })
  expect(orderOption).toHaveAttribute('aria-selected', 'false')
  expect(orderOption).toHaveTextContent('주문을 확인한다')
  expect(orderOption).not.toHaveTextContent('두 번째 줄')
  expect(search).toHaveAttribute('aria-activedescendant', orderOption.id)

  await input.type(search, '주')
  expect(within(listbox).getAllByRole('option')).toHaveLength(2)
  listbox.scrollTop = 0
  const listRect = vi.spyOn(listbox, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 100,
    top: 100,
    left: 0,
    right: 200,
    bottom: 300,
    width: 200,
    height: 200,
    toJSON: () => ({}),
  })
  const optionRect = vi.spyOn(cancelOption, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 350,
    top: 350,
    left: 0,
    right: 200,
    bottom: 390,
    width: 200,
    height: 40,
    toJSON: () => ({}),
  })
  await input.keyboard('{ArrowDown}')
  expect(search).toHaveAttribute('aria-activedescendant', cancelOption.id)
  expect(listbox.scrollTop).toBe(90)
  listRect.mockRestore()
  optionRect.mockRestore()
  await input.type(search, '문')
  expect(search).toHaveAttribute('aria-activedescendant', orderOption.id)

  await input.keyboard('{Enter}')
  expect(orderOption).toHaveAttribute('aria-selected', 'true')
  expect(search).toHaveAttribute('aria-activedescendant', orderOption.id)
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(1)
  await input.keyboard('{ArrowDown}')
  await input.keyboard('{Enter}')
  expect(cancelOption).toHaveAttribute('aria-selected', 'true')
  expect(search).toHaveAttribute('aria-activedescendant', cancelOption.id)
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(2)

  await input.clear(search)
  await input.type(search, '주문 ')
  expect(search).toHaveValue('주문 ')
  expect(within(listbox).getAllByRole('option')).toHaveLength(2)
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(2)

  await input.clear(search)
  await input.type(search, '없는 이름')
  expect(screen.getByText('이름이 맞는 Tool이 없습니다.')).toBeVisible()
  expect(within(listbox).queryAllByRole('option')).toHaveLength(0)
  expect(search).not.toHaveAttribute('aria-activedescendant')

  fireEvent.change(search, { target: { value: '결' } })
  const paymentOption = within(listbox).getByRole('option', { name: new RegExp(paymentTool.name) })
  expect(paymentOption).toBeVisible()
  fireEvent.keyDown(search, { key: 'Enter', isComposing: true })
  expect(paymentOption).toHaveAttribute('aria-selected', 'false')
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(2)
  fireEvent.keyDown(search, { key: 'Enter', keyCode: 229 })
  expect(paymentOption).toHaveAttribute('aria-selected', 'false')
  expect(screen.getAllByRole('button', { name: /빼기$/ })).toHaveLength(2)

  await input.keyboard('{Escape}')
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  expect(trigger).toHaveFocus()
  await input.click(trigger)
  expect(screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })).toHaveFocus()
  const outside = screen.getByRole('button', { name: '개요 (선택)' })
  await input.click(outside)
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  expect(outside).toHaveFocus()
})

test('검색어가 바뀌면 같은 첫 항목을 가리켜도 목록 안에서 보이게 스크롤한다', async () => {
  const loginTool: ToolListItem = {
    ...tool,
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1',
    key: 'QA-010',
    name: '로그인 확인',
  }
  const logoutTool: ToolListItem = {
    ...tool,
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2',
    key: 'QA-011',
    name: '로그아웃 확인',
  }
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([loginTool, logoutTool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  const loginOption = within(listbox).getByRole('option', { name: new RegExp(loginTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', loginOption.id)
  listbox.scrollTop = 100
  const listRect = vi.spyOn(listbox, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 100,
    top: 100,
    left: 0,
    right: 200,
    bottom: 300,
    width: 200,
    height: 200,
    toJSON: () => ({}),
  })
  const optionRect = vi.spyOn(loginOption, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 350,
    top: 350,
    left: 0,
    right: 200,
    bottom: 390,
    width: 200,
    height: 40,
    toJSON: () => ({}),
  })
  const scroll = vi.spyOn(Element.prototype, 'scrollIntoView')

  await input.type(search, '로')
  expect(within(listbox).getAllByRole('option')).toHaveLength(2)
  expect(search).toHaveAttribute('aria-activedescendant', loginOption.id)
  expect(listbox.scrollTop).toBe(190)
  expect(scroll).not.toHaveBeenCalled()
  scroll.mockRestore()
  listRect.mockRestore()
  optionRect.mockRestore()
})

test('목록보다 키가 큰 항목은 검색해도 위쪽에 맞추고 유지한다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  const option = within(listbox).getByRole('option', { name: new RegExp(tool.name) })
  let scrollTop = 0
  Object.defineProperty(listbox, 'scrollTop', {
    configurable: true,
    get: () => scrollTop,
    set: (value: number) => {
      scrollTop = value
    },
  })
  const listRect = vi.spyOn(listbox, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 100,
    top: 100,
    left: 0,
    right: 200,
    bottom: 200,
    width: 200,
    height: 100,
    toJSON: () => ({}),
  })
  const optionRect = vi.spyOn(option, 'getBoundingClientRect').mockImplementation(() => ({
    x: 0,
    y: 130 - scrollTop,
    top: 130 - scrollTop,
    left: 0,
    right: 200,
    bottom: 290 - scrollTop,
    width: 200,
    height: 160,
    toJSON: () => ({}),
  }))

  await input.type(search, ' ')
  expect(scrollTop).toBe(30)
  await input.type(search, '  ')
  expect(scrollTop).toBe(30)
  await input.type(search, '   ')
  expect(scrollTop).toBe(30)
  listRect.mockRestore()
  optionRect.mockRestore()
})

test('목록을 다시 읽어 순서와 이름이 바뀌어도 가리킨 Tool을 유지하고 없어지면 첫 항목을 가리킨다', async () => {
  const firstTool: ToolListItem = {
    ...tool,
    id: 'cccccccc-cccc-4ccc-8ccc-ccccccccccc1',
    key: 'QA-012',
    name: '첫 도구',
  }
  const secondTool: ToolListItem = {
    ...tool,
    id: 'cccccccc-cccc-4ccc-8ccc-ccccccccccc2',
    key: 'QA-013',
    name: '둘째 도구',
  }
  const thirdTool: ToolListItem = {
    ...tool,
    id: 'cccccccc-cccc-4ccc-8ccc-ccccccccccc3',
    key: 'QA-014',
    name: '셋째 도구',
  }
  let phase: 'initial' | 'reordered' | 'removed' = 'initial'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      if (phase === 'initial') return HttpResponse.json([firstTool, secondTool, thirdTool])
      if (phase === 'reordered') {
        return HttpResponse.json([{ ...secondTool, name: '둘째 도구 고침' }, thirdTool, firstTool])
      }
      return HttpResponse.json([thirdTool, firstTool])
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  const secondOption = within(listbox).getByRole('option', { name: new RegExp(secondTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', within(listbox).getByRole('option', { name: /첫 도구/ }).id)
  await input.keyboard('{ArrowDown}')
  expect(search).toHaveAttribute('aria-activedescendant', secondOption.id)

  phase = 'reordered'
  visibilityRefetch()
  const renamed = await within(listbox).findByRole('option', { name: /둘째 도구 고침/ })
  expect(search).toHaveAttribute('aria-activedescendant', renamed.id)
  expect(within(listbox).getAllByRole('option')[0]).toHaveAccessibleName(/둘째 도구 고침/)

  phase = 'removed'
  visibilityRefetch()
  await waitFor(() => expect(within(listbox).queryByRole('option', { name: /둘째 도구 고침/ })).not.toBeInTheDocument())
  const firstRemaining = within(listbox).getByRole('option', { name: new RegExp(thirdTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', firstRemaining.id)
})

test('다시 읽은 Tool 목록이 비어도 고른 ID가 있으면 카드와 칩을 보이고 뺄 수 있다', async () => {
  const savedId = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd1'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [savedId] }),
    ),
  )
  const { queryClient } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const chip = await screen.findByRole('button', { name: `${savedId} 빼기` })
  expect(chip).toBeVisible()
  expect(screen.getByText('참조 Tool')).toBeVisible()
  expect(screen.getByText(savedId)).toBeVisible()

  chip.focus()
  const restore = captureFocusoutOnRemoval()
  act(() => {
    fireEvent.click(chip)
  })
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  restore()
  expect(screen.queryByRole('button', { name: `${savedId} 빼기` })).not.toBeInTheDocument()
  const form = screen.getByRole('button', { name: '저장' }).closest('form')
  expect(form?.contains(document.activeElement)).toBe(true)
  expect(screen.getByLabelText('이름')).toHaveFocus()
})

test('다시 읽은 Tool 목록이 비어도 저장 요청에 고른 ID가 남는다', async () => {
  const savedId = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1'
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [savedId] }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [savedId] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(await screen.findByRole('button', { name: `${savedId} 빼기` })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([savedId])
})

test('열려 있던 참조 Tool 목록이 목록 비움으로 사라져도 초점이 문서로 빠지지 않는다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  expect(search).toHaveFocus()
  expect(screen.getByRole('listbox', { name: '참조 Tool' })).toBeVisible()

  const restore = captureFocusoutOnRemoval()
  act(() => {
    queryClient.setQueryData(tools(user.id, project.id).queryKey, [])
  })
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  restore()
  expect(screen.queryByRole('listbox', { name: '참조 Tool' })).not.toBeInTheDocument()
  expect(screen.getByLabelText('이름')).toHaveFocus()
  expect(document.activeElement).not.toBe(document.body)
})

test('방향키 없이 열었던 첫 항목이 두 번째로 밀려도 Enter는 그 항목을 고르고 저장한다', async () => {
  const firstTool: ToolListItem = {
    ...tool,
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1',
    key: 'QA-020',
    name: '첫 도구',
  }
  const secondTool: ToolListItem = {
    ...tool,
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2',
    key: 'QA-021',
    name: '둘째 도구',
  }
  let phase: 'initial' | 'reordered' = 'initial'
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () =>
      HttpResponse.json(phase === 'initial' ? [firstTool, secondTool] : [secondTool, firstTool]),
    ),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [firstTool.id] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  expect(search).toHaveAttribute(
    'aria-activedescendant',
    within(listbox).getByRole('option', { name: new RegExp(firstTool.name) }).id,
  )

  phase = 'reordered'
  visibilityRefetch()
  await waitFor(() =>
    expect(within(listbox).getAllByRole('option')[1]).toHaveAccessibleName(new RegExp(firstTool.name)),
  )
  const movedOption = within(listbox).getByRole('option', { name: new RegExp(firstTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', movedOption.id)
  await input.keyboard('{Enter}')
  expect(movedOption).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${firstTool.name} 빼기` })).toBeVisible()
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([firstTool.id])
})

test('가리킨 Tool이 사라졌다가 다시 나타나도 Enter는 대신 가리킨 첫 항목을 고르고 저장한다', async () => {
  const firstTool: ToolListItem = {
    ...tool,
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1',
    key: 'QA-022',
    name: '첫 도구',
  }
  const secondTool: ToolListItem = {
    ...tool,
    id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2',
    key: 'QA-023',
    name: '둘째 도구',
  }
  let phase: 'initial' | 'removed' | 'restored' = 'initial'
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      if (phase === 'initial') return HttpResponse.json([firstTool, secondTool])
      if (phase === 'removed') return HttpResponse.json([secondTool])
      return HttpResponse.json([firstTool, secondTool])
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [secondTool.id] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  const search = screen.getByRole('combobox', { name: 'Tool 이름으로 찾아 더하기' })
  const listbox = screen.getByRole('listbox', { name: '참조 Tool' })
  expect(search).toHaveAttribute(
    'aria-activedescendant',
    within(listbox).getByRole('option', { name: new RegExp(firstTool.name) }).id,
  )

  phase = 'removed'
  visibilityRefetch()
  await waitFor(() =>
    expect(within(listbox).queryByRole('option', { name: new RegExp(firstTool.name) })).not.toBeInTheDocument(),
  )
  const fallbackOption = within(listbox).getByRole('option', { name: new RegExp(secondTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', fallbackOption.id)

  phase = 'restored'
  visibilityRefetch()
  const restoredOption = await within(listbox).findByRole('option', { name: new RegExp(firstTool.name) })
  expect(within(listbox).getAllByRole('option')[0]).toBe(restoredOption)
  const stillActive = within(listbox).getByRole('option', { name: new RegExp(secondTool.name) })
  expect(search).toHaveAttribute('aria-activedescendant', stillActive.id)
  await input.keyboard('{Enter}')
  expect(stillActive).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('button', { name: `${secondTool.name} 빼기` })).toBeVisible()
  await input.keyboard('{Escape}')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([secondTool.id])
})

test('고른 Tool이 있는 채로 목록이 비었다가 다시 채워지면 칩과 저장 ID가 유지된다', async () => {
  const savedTool: ToolListItem = {
    ...tool,
    id: 'cccccccc-cccc-4ccc-8ccc-ccccccccccc4',
    key: 'QA-024',
    name: '처음 이름',
  }
  const renamedTool: ToolListItem = { ...savedTool, name: '다시 채운 이름' }
  let phase: 'filled' | 'empty' | 'refilled' = 'filled'
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => {
      if (phase === 'filled') return HttpResponse.json([savedTool])
      if (phase === 'empty') return HttpResponse.json([])
      return HttpResponse.json([renamedTool])
    }),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [savedTool.id] }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json({ ...caseOutput, toolIds: [savedTool.id] })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(await screen.findByRole('button', { name: `${savedTool.name} 빼기` })).toBeVisible()

  phase = 'empty'
  visibilityRefetch()
  expect(await screen.findByRole('button', { name: `${savedTool.id} 빼기` })).toBeVisible()
  expect(screen.getByText('참조 Tool')).toBeVisible()

  phase = 'refilled'
  visibilityRefetch()
  expect(await screen.findByRole('button', { name: `${renamedTool.name} 빼기` })).toBeVisible()
  expect(screen.queryByRole('button', { name: `${savedTool.id} 빼기` })).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect((saved as { toolIds: string[] }).toolIds).toEqual([savedTool.id])
})

test('초점이 없던 채로 Tool 카드가 사라지면 이름 입력으로 초점을 옮기지 않는다', async () => {
  let phase: 'initial' | 'empty' = 'initial'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json(phase === 'initial' ? [tool] : [])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' })).toBeVisible()
  expect(document.activeElement).toBe(document.body)

  phase = 'empty'
  visibilityRefetch()
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  expect(document.activeElement).toBe(document.body)
  expect(screen.getByLabelText('이름')).not.toHaveFocus()
})

test('카드 안을 눌렀다가 빈 곳으로 초점을 뺀 뒤 Tool 카드가 사라지면 초점을 옮기지 않는다', async () => {
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
  )
  const { queryClient } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const trigger = await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' })
  trigger.focus()
  fireEvent.focusOut(trigger, { relatedTarget: null })
  await act(async () => {
    await Promise.resolve()
  })
  act(() => {
    queryClient.setQueryData(tools(user.id, project.id).queryKey, [])
  })
  await waitFor(() => expect(screen.queryByText('참조 Tool')).not.toBeInTheDocument())
  expect(document.activeElement).toBe(document.body)
  expect(screen.getByLabelText('이름')).not.toHaveFocus()
})

test('TC 저장 실패와 저장 충돌 뒤에도 고른 참조 Tool이 남는다', async () => {
  const otherTool: ToolListItem = {
    ...tool,
    id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    key: 'QA-009',
    name: '결제 확인',
  }
  let phase: 'fail' | 'conflict' = 'fail'
  const savedCases: { toolIds?: string[] }[] = []
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools`), () => HttpResponse.json([tool, otherTool])),
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, toolIds: [tool.id] }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      savedCases.push((await request.json()) as { toolIds?: string[] })
      if (phase === 'fail') return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
        { status: 409 },
      )
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(await screen.findByRole('button', { name: 'Tool 이름으로 찾아 더하기' }))
  await input.click(await screen.findByRole('option', { name: new RegExp(otherTool.name) }))
  await input.keyboard('{Escape}')
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherTool.name} 빼기` })).toBeVisible()

  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(savedCases).toHaveLength(1))
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherTool.name} 빼기` })).toBeVisible()

  phase = 'conflict'
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(savedCases).toHaveLength(2))
  expect(savedCases[1]?.toolIds).toEqual([tool.id, otherTool.id])
  expect(await screen.findByText('편집하는 동안 이 TC가 바뀌었습니다')).toBeVisible()
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(screen.getByRole('button', { name: `${otherTool.name} 빼기` })).toBeVisible()
})
