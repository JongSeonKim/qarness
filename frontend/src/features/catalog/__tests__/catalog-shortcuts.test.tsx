import '@testing-library/jest-dom/vitest'

import { fireEvent, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import type { ContractError } from '@/api/schema.gen'
import { conflictCase, conflictToolDetail, staleNotice, staleTargets } from '@/test/catalog-conflict'
import {
  caseOutput,
  endpoint,
  item,
  project,
  setupCatalogServer,
  show,
  tool,
  toolDetailOutput,
  user,
} from '@/test/catalog-page'
import { holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const server = setupCatalogServer()

const shortcutFields = [
  {
    fieldName: 'TC 이름',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    heading: `${item.key} ${item.name} 편집`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    listRoute: '/tcs',
    label: '이름',
    initialValue: item.name,
    detail: caseOutput,
    response: { ...caseOutput, revision: 2 },
    assertSaved: (saved: unknown) => expect(saved).toMatchObject({ name: item.name, expectedRevision: 1 }),
  },
  {
    fieldName: '단계 제목',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    heading: `${item.key} ${item.name} 편집`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    listRoute: '/tcs',
    label: '제목',
    initialValue: '첫 단계',
    detail: caseOutput,
    response: { ...caseOutput, revision: 2 },
    assertSaved: (saved: unknown) =>
      expect(saved).toMatchObject({ steps: [{ title: '첫 단계', bodyMarkdown: '단계 내용' }] }),
  },
  {
    fieldName: 'Tool 이름',
    path: `/tools/${tool.id}/edit?project=${project.key}`,
    heading: `${tool.name} 편집`,
    detailPath: `/projects/${project.id}/tools/${tool.id}`,
    putPath: `/projects/${project.id}/tools/${tool.id}`,
    listRoute: '/tools',
    label: '이름',
    initialValue: tool.name,
    detail: toolDetailOutput,
    response: { ...toolDetailOutput, revision: 2 },
    assertSaved: (saved: unknown) => expect(saved).toMatchObject({ name: tool.name, expectedRevision: 1 }),
  },
]

const shortcutModifiers = [
  { name: 'Ctrl', keys: '{Control>}{Enter}{/Control}' },
  { name: 'Meta', keys: '{Meta>}{Enter}{/Meta}' },
]

test.each(
  shortcutFields.flatMap((field) =>
    shortcutModifiers.map((modifier) => ({ ...field, modifier: modifier.name, keys: modifier.keys })),
  ),
)('$fieldName $modifier+Enter로 저장을 한 번 요청한다', async (field) => {
  let requests = 0
  let saved: unknown
  server.use(
    http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
    http.put(endpoint(field.putPath), async ({ request }) => {
      requests += 1
      saved = await request.json()
      return HttpResponse.json(field.response)
    }),
  )
  const { queryClient, input, router } = show(field.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: field.heading, level: 1 })).toBeVisible()
  const target = screen.getByLabelText(field.label)
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  expect(save).toHaveAttribute('aria-keyshortcuts', 'Control+Enter Meta+Enter')
  expect(screen.getByText('Ctrl').closest('[aria-hidden="true"]')).not.toBeNull()
  await input.click(target)
  await input.keyboard(field.keys)
  await waitFor(() => expect(requests).toBe(1))
  await waitFor(() => expect(saved).toBeDefined())
  field.assertSaved(saved)
  await waitFor(() => expect(router.state.location.pathname).toBe(field.listRoute))
  expect(requests).toBe(1)
})

test.each(shortcutFields)('$fieldName 저장 단축키가 검증에 막히면 요청하지 않는다', async (field) => {
  let requests = 0
  server.use(
    http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
    http.put(endpoint(field.putPath), () => {
      requests += 1
      return HttpResponse.json(field.response)
    }),
  )
  const { queryClient, input } = show(field.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: field.heading, level: 1 })).toBeVisible()
  const target = screen.getByLabelText(field.label)
  await input.clear(target)
  await input.click(target)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(requests).toBe(0)
  await waitFor(() => expect(target).toHaveFocus())
  expect(target).toHaveAttribute('aria-invalid', 'true')
})

test.each(shortcutFields)(
  '$fieldName 한글 조합 중이거나 반복 입력인 저장 단축키는 무시하고 끝난 뒤 한 번에 저장한다',
  async (field) => {
    let requests = 0
    let saved: unknown
    server.use(
      http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
      http.put(endpoint(field.putPath), async ({ request }) => {
        requests += 1
        saved = await request.json()
        return HttpResponse.json(field.response)
      }),
    )
    const { queryClient, input, router } = show(field.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: field.heading, level: 1 })).toBeVisible()
    const target = screen.getByLabelText(field.label)
    await input.click(target)
    fireEvent.keyDown(target, { key: 'Enter', ctrlKey: true, isComposing: true })
    fireEvent.keyDown(target, { key: 'Enter', ctrlKey: true, keyCode: 229 })
    fireEvent.keyDown(target, { key: 'Enter', ctrlKey: true, repeat: true })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(requests).toBe(0)
    expect(target).toHaveValue(field.initialValue)
    fireEvent.keyDown(target, { key: 'Enter', metaKey: true })
    await waitFor(() => expect(requests).toBe(1))
    await waitFor(() => expect(saved).toBeDefined())
    field.assertSaved(saved)
    await waitFor(() => expect(router.state.location.pathname).toBe(field.listRoute))
    expect(requests).toBe(1)
  },
)

test.each(shortcutFields)('$fieldName 저장 요청 중에는 저장 단축키로 다시 요청하지 않는다', async (field) => {
  const held = holdResponse()
  let requests = 0
  server.use(
    http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
    http.put(endpoint(field.putPath), async () => {
      requests += 1
      await held.pending
      return HttpResponse.json(field.response)
    }),
  )
  const { queryClient, input, router } = show(field.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: field.heading, level: 1 })).toBeVisible()
  const target = screen.getByLabelText(field.label)
  await input.click(target)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await waitFor(() => expect(requests).toBe(1))
  const save = screen.getByRole('button', { name: '저장' })
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(screen.getByText('Ctrl').closest('[aria-hidden="true"]')).not.toBeNull()
  fireEvent.keyDown(target, { key: 'Enter', ctrlKey: true })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(requests).toBe(1)
  held.release()
  await waitFor(() => expect(router.state.location.pathname).toBe(field.listRoute))
  expect(requests).toBe(1)
})

test.each(staleTargets)('$kind 편집에서 저장 충돌 뒤에는 저장 단축키로 요청하지 않는다', async (target) => {
  let phase: 'initial' | 'current' = 'initial'
  let putRequests = 0
  server.use(
    http.get(endpoint(target.listPath), () => HttpResponse.json(target.kind === 'TC' ? [item] : [tool])),
    http.get(endpoint(target.detailPath), () => {
      if (target.kind === 'TC') {
        return HttpResponse.json(phase === 'initial' ? caseOutput : conflictCase)
      }
      return HttpResponse.json(phase === 'initial' ? toolDetailOutput : conflictToolDetail)
    }),
    http.put(endpoint(target.putPath), () => {
      putRequests += 1
      return HttpResponse.json<ContractError>(
        { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
        { status: 409 },
      )
    }),
  )
  const { queryClient, input } = show(target.path)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: target.heading, level: 1 })).toBeVisible()
  phase = 'current'
  const name = screen.getByLabelText('이름')
  await input.click(name)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await waitFor(() => expect(putRequests).toBe(1))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent(staleNotice(target.kind))
  const save = screen.getByRole('button', { name: '저장' })
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(screen.getByText('Ctrl').closest('[aria-hidden="true"]')).not.toBeNull()
  await input.click(name)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(putRequests).toBe(1)
})

test('참조 Tool 목록을 받기 전에는 저장 단축키 글자를 숨기고 단축키로 요청하지 않는다', async () => {
  const held = holdResponse()
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.get(endpoint(`/projects/${project.id}/tools`), async () => {
      await held.pending
      return HttpResponse.json([])
    }),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => {
      requests += 1
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  const save = screen.getByRole('button', { name: '저장' })
  expect(save).toHaveAttribute('aria-disabled', 'true')
  expect(save).toHaveAttribute('aria-keyshortcuts', 'Control+Enter Meta+Enter')
  expect(screen.getByText('Ctrl').closest('[aria-hidden="true"]')).not.toBeNull()
  const name = screen.getByLabelText('이름')
  await input.click(name)
  await input.keyboard('{Control>}{Enter}{/Control}')
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(requests).toBe(0)
  held.release()
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
})

const excludedShortcutControls = [
  {
    controlName: 'TC 개요 입력',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    detail: caseOutput,
    control: () => screen.getByLabelText('개요'),
  },
  {
    controlName: 'TC 단계 본문 입력',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    detail: caseOutput,
    control: () => screen.getByLabelText('S1 본문'),
  },
  {
    controlName: 'Tool 사용법 입력',
    path: `/tools/${tool.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/tools/${tool.id}`,
    putPath: `/projects/${project.id}/tools/${tool.id}`,
    detail: toolDetailOutput,
    control: () => screen.getByLabelText('사용법'),
  },
  {
    controlName: 'Tool 브라우저 선택',
    path: `/tools/${tool.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/tools/${tool.id}`,
    putPath: `/projects/${project.id}/tools/${tool.id}`,
    detail: toolDetailOutput,
    control: () => screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }),
  },
  {
    controlName: 'TC 단독 실행 체크 상자',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    detail: caseOutput,
    control: () => screen.getByRole('checkbox', { name: '단독 실행' }),
  },
  {
    controlName: 'TC 도움말 버튼',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    detail: caseOutput,
    control: () => screen.getByRole('button', { name: '단독 실행 도움말' }),
  },
]

test.each(excludedShortcutControls)('$controlName 저장 단축키로 저장하지 않는다', async (field) => {
  let requests = 0
  server.use(
    http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
    http.put(endpoint(field.putPath), () => {
      requests += 1
      return HttpResponse.json(field.detail)
    }),
  )
  const { queryClient, input } = show(field.path)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: /편집$/, level: 1 })
  const control = field.control()
  await input.click(control)
  fireEvent.keyDown(control, { key: 'Enter', ctrlKey: true })
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(requests).toBe(0)
})
