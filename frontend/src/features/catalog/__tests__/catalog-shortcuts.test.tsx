import '@testing-library/jest-dom/vitest'

import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import { conflictCase, conflictToolDetail, staleNotice, staleRevision, staleTargets } from '@/test/catalog-conflict'
import {
  caseDetailResponse,
  caseEditor,
  caseOutput,
  categoriesResponse,
  endpoint,
  item,
  openEditor,
  payment,
  setupCatalogServer,
  show,
  tool,
  toolDetailOutput,
  toolEditor,
  user,
} from '@/test/catalog-page'
import { holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const server = setupCatalogServer()

const shortcutFields = [
  {
    fieldName: 'TC 이름',
    ...caseEditor,
    label: '이름',
    initialValue: item.name,
    detail: caseOutput,
    response: { ...caseOutput, revision: 2 },
    assertSaved: (saved: unknown) => expect(saved).toMatchObject({ name: item.name, expectedRevision: 1 }),
  },
  {
    fieldName: '단계 제목',
    ...caseEditor,
    label: '제목',
    initialValue: '첫 단계',
    detail: caseOutput,
    response: { ...caseOutput, revision: 2 },
    assertSaved: (saved: unknown) =>
      expect(saved).toMatchObject({ steps: [{ title: '첫 단계', bodyMarkdown: '단계 내용' }] }),
  },
  {
    fieldName: 'Tool 이름',
    ...toolEditor,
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
    http.put(endpoint(field.detailPath), async ({ request }) => {
      requests += 1
      saved = await request.json()
      return HttpResponse.json(field.response)
    }),
  )
  const { input, router, heading } = await openEditor(field)
  expect(heading).toBeVisible()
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
    http.put(endpoint(field.detailPath), () => {
      requests += 1
      return HttpResponse.json(field.response)
    }),
  )
  const { input, heading } = await openEditor(field)
  expect(heading).toBeVisible()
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
      http.put(endpoint(field.detailPath), async ({ request }) => {
        requests += 1
        saved = await request.json()
        return HttpResponse.json(field.response)
      }),
    )
    const { input, router, heading } = await openEditor(field)
    expect(heading).toBeVisible()
    const target = screen.getByLabelText(field.label)
    await input.click(target)
    fireEvent.keyDown(target, { key: 'Enter', ctrlKey: true, isComposing: true })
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
    http.put(endpoint(field.detailPath), async () => {
      requests += 1
      await held.pending
      return HttpResponse.json(field.response)
    }),
  )
  const { input, router, heading } = await openEditor(field)
  expect(heading).toBeVisible()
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
    http.put(endpoint(target.detailPath), () => {
      putRequests += 1
      return staleRevision()
    }),
  )
  const { input, heading } = await openEditor(target)
  expect(heading).toBeVisible()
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
    caseDetailResponse(),
    http.get(endpoint(toolEditor.listPath), async () => {
      await held.pending
      return HttpResponse.json([])
    }),
    http.put(endpoint(caseEditor.detailPath), () => {
      requests += 1
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  const { input, heading } = await openEditor(caseEditor)
  expect(heading).toBeVisible()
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

const textControls = [
  {
    controlName: 'TC 개요',
    ...caseEditor,
    detail: caseOutput,
    control: () => screen.getByLabelText('개요'),
    saved: { outlineMarkdown: '개요 내용' },
  },
  {
    controlName: 'TC 단계 본문',
    ...caseEditor,
    detail: caseOutput,
    control: () => screen.getByLabelText('S1 본문'),
    saved: { steps: [{ bodyMarkdown: '단계 내용' }] },
  },
  {
    controlName: 'TC 분류 검색',
    ...caseEditor,
    detail: caseOutput,
    control: () => screen.getByRole('combobox', { name: '분류 (선택)' }),
    saved: { categoryIds: [] },
  },
  {
    controlName: 'Tool 용도',
    ...toolEditor,
    detail: toolDetailOutput,
    control: () => screen.getByLabelText('용도'),
    saved: { purpose: tool.purpose },
  },
  {
    controlName: 'Tool 사용법',
    ...toolEditor,
    detail: toolDetailOutput,
    control: () => screen.getByLabelText('사용법'),
    saved: { bodyMarkdown: tool.bodyMarkdown },
  },
  ...['편집', '미리 보기'].flatMap((button) => [
    {
      controlName: `TC 단계 본문의 ${button} 탭`,
      ...caseEditor,
      detail: caseOutput,
      control: () => screen.getByRole('tab', { name: `S1 본문 ${button}` }),
      saved: { steps: [{ bodyMarkdown: '단계 내용' }] },
    },
    {
      controlName: `Tool 사용법의 ${button} 탭`,
      ...toolEditor,
      detail: toolDetailOutput,
      control: () => screen.getByRole('tab', { name: `사용법 ${button}` }),
      saved: { bodyMarkdown: tool.bodyMarkdown },
    },
  ]),
]

type Editor = Pick<(typeof textControls)[number], 'path' | 'detailPath' | 'detail'>

async function openSavable(editor: Editor) {
  const bodies: unknown[] = []
  server.use(
    http.get(endpoint(editor.detailPath), () => HttpResponse.json(editor.detail)),
    http.put(endpoint(editor.detailPath), async ({ request }) => {
      bodies.push(await request.json())
      return HttpResponse.json({ ...editor.detail, revision: 2 })
    }),
  )
  const opened = show(editor.path)
  await waitForProjects(opened.queryClient, user.id)
  await screen.findByRole('heading', { name: /편집$/, level: 1 })
  await waitFor(() => expect(screen.getByRole('button', { name: '저장' })).not.toHaveAttribute('aria-disabled'))
  return { ...opened, bodies }
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 20))

test.each(textControls.flatMap((field) => shortcutModifiers.map((modifier) => ({ ...field, ...modifier }))))(
  '$controlName 칸의 $name+Enter는 저장을 한 번 요청한다',
  async (field) => {
    const { input, bodies } = await openSavable(field)
    act(() => field.control().focus())
    await input.keyboard(field.keys)
    await waitFor(() => expect(bodies).toHaveLength(1))
    expect(bodies[0]).toMatchObject(field.saved)
    await settle()
    expect(bodies).toHaveLength(1)
  },
)

const multilineFields = [
  { fieldName: 'TC 개요', ...caseEditor, detail: caseOutput, label: '개요', initialValue: '개요 내용' },
  { fieldName: 'TC 단계 본문', ...caseEditor, detail: caseOutput, label: 'S1 본문', initialValue: '단계 내용' },
  { fieldName: 'Tool 용도', ...toolEditor, detail: toolDetailOutput, label: '용도', initialValue: tool.purpose },
  {
    fieldName: 'Tool 사용법',
    ...toolEditor,
    detail: toolDetailOutput,
    label: '사용법',
    initialValue: tool.bodyMarkdown,
  },
]

test.each(multilineFields)('$fieldName의 Enter와 Shift+Enter는 저장하지 않고 줄을 바꾼다', async (field) => {
  const { input, bodies } = await openSavable(field)
  const target = screen.getByLabelText(field.label)
  await input.type(target, '{Enter}가{Shift>}{Enter}{/Shift}나')
  await settle()
  expect(target).toHaveValue(`${field.initialValue}\n가\n나`)
  expect(bodies).toHaveLength(0)
})

const composingFields = [
  { fieldName: 'TC 이름', ...caseEditor, detail: caseOutput, label: '이름', saved: { name: '한글' } },
  {
    fieldName: 'TC 단계 본문',
    ...caseEditor,
    detail: caseOutput,
    label: 'S1 본문',
    saved: { steps: [{ bodyMarkdown: '한글' }] },
  },
  {
    fieldName: 'Tool 사용법',
    ...toolEditor,
    detail: toolDetailOutput,
    label: '사용법',
    saved: { bodyMarkdown: '한글' },
  },
]

function pressWhileComposing(target: HTMLElement, modifier: { ctrlKey?: true; metaKey?: true }) {
  act(() => target.focus())
  fireEvent.compositionStart(target)
  fireEvent.change(target, { target: { value: '한ㄱ' } })
  return fireEvent.keyDown(target, { key: 'Enter', keyCode: 229, isComposing: true, ...modifier })
}

function commit(target: HTMLElement) {
  fireEvent.change(target, { target: { value: '한글' } })
  fireEvent.compositionEnd(target)
}

test.each(composingFields)('$fieldName 조합 중의 저장 단축키는 글자가 반영된 뒤 한 번 저장한다', async (field) => {
  const { bodies } = await openSavable(field)
  const target = screen.getByLabelText(field.label)
  expect(pressWhileComposing(target, { metaKey: true })).toBe(false)
  await settle()
  expect(bodies).toHaveLength(0)
  commit(target)
  await waitFor(() => expect(bodies).toHaveLength(1))
  expect(bodies[0]).toMatchObject(field.saved)
  await settle()
  expect(bodies).toHaveLength(1)
})

// 조합이 끝난 뒤에 마지막 글자의 입력이 오는 순서들이다. `again`은 그 사이에 한 번 더 오는 같은 단축키다.
const lateInputs = [
  { order: '조합 중 단축키, 조합 종료, 최종 입력', composing: true },
  { order: '조합 중 단축키, 조합 종료, 같은 단축키, 최종 입력', composing: true, again: {} },
  { order: '조합 중 단축키, 조합 종료, 229 단축키, 최종 입력', composing: true, again: { keyCode: 229 } },
  { order: '조합 종료, 229 단축키, 최종 입력', composing: false, again: { keyCode: 229 } },
]

test.each(lateInputs)('$order 순서에도 최종 글자를 한 번 저장한다', async ({ composing, again }) => {
  const { bodies } = await openSavable(composingFields[1]!)
  const target = screen.getByLabelText('S1 본문')
  if (composing) pressWhileComposing(target, { metaKey: true })
  else {
    act(() => target.focus())
    fireEvent.compositionStart(target)
    fireEvent.change(target, { target: { value: '한ㄱ' } })
  }
  fireEvent.compositionEnd(target)
  if (again) expect(fireEvent.keyDown(target, { key: 'Enter', metaKey: true, ...again })).toBe(false)
  fireEvent.change(target, { target: { value: '한글' } })
  await waitFor(() => expect(bodies).toHaveLength(1))
  await settle()
  expect(bodies).toHaveLength(1)
  expect(bodies[0]).toMatchObject({ steps: [{ bodyMarkdown: '한글' }] })
})

test('저장할 수 없을 때 조합 중에 누른 저장 단축키는 저장할 수 있게 된 뒤에도 실행하지 않는다', async () => {
  const held = holdResponse()
  let requests = 0
  server.use(
    caseDetailResponse(),
    http.get(endpoint(toolEditor.listPath), async () => {
      await held.pending
      return HttpResponse.json([])
    }),
    http.put(endpoint(caseEditor.detailPath), () => {
      requests += 1
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  await openEditor(caseEditor)
  const save = screen.getByRole('button', { name: '저장' })
  expect(save).toHaveAttribute('aria-disabled', 'true')
  const target = screen.getByLabelText('S1 본문')
  pressWhileComposing(target, { metaKey: true })
  held.release()
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  commit(target)
  await settle()
  expect(requests).toBe(0)
})

const exclusiveBox = () => screen.getByRole('checkbox', { name: '단독 실행' })

// 초점을 옮기지 않는 누르기가 있어, 초점 이동과 따로 확인한다.
const interruptions = [
  { cause: '초점을 먼저 잃으면', interrupt: (target: HTMLElement) => act(() => target.blur()) },
  { cause: '다른 버튼을 누르면', interrupt: () => fireEvent.click(exclusiveBox()) },
  { cause: '화면의 다른 곳을 누르면', interrupt: () => fireEvent.pointerDown(document.body) },
  {
    cause: 'Tab으로 옮겨 가면',
    interrupt: (target: HTMLElement) => {
      fireEvent.keyDown(target, { key: 'Tab' })
      act(() => exclusiveBox().focus())
    },
  },
  { cause: '다른 글자를 이어서 치면', interrupt: (target: HTMLElement) => fireEvent.keyDown(target, { key: 'a' }) },
  { cause: '폼이 닫히면', interrupt: () => fireEvent.click(screen.getByRole('button', { name: '취소' })) },
]

test.each(interruptions)('조합 중 저장 단축키를 누른 뒤 $cause 저장하지 않는다', async ({ interrupt }) => {
  const { bodies } = await openSavable(composingFields[1]!)
  const target = screen.getByLabelText('S1 본문')
  pressWhileComposing(target, { metaKey: true })
  interrupt(target)
  await settle()
  fireEvent.compositionEnd(target)
  await settle()
  expect(bodies).toHaveLength(0)
})

test.each(interruptions)('조합이 끝난 직후 $cause 저장하지 않는다', async ({ interrupt }) => {
  const { bodies } = await openSavable(composingFields[1]!)
  const target = screen.getByLabelText('S1 본문')
  pressWhileComposing(target, { metaKey: true })
  commit(target)
  interrupt(target)
  await settle()
  expect(bodies).toHaveLength(0)
})

test.each([{ composing: false }, { composing: true }])(
  '태그 검색어가 있을 때의 저장 단축키는 고르지 않고 한 번 저장한다 (조합 중: $composing)',
  async ({ composing }) => {
    server.use(categoriesResponse([payment]))
    const { input, bodies } = await openSavable(composingFields[0]!)
    const search = screen.getByRole('combobox', { name: '분류 (선택)' })
    if (composing) {
      pressWhileComposing(search, { ctrlKey: true })
      await settle()
      expect(bodies).toHaveLength(0)
      fireEvent.change(search, { target: { value: '결' } })
      fireEvent.compositionEnd(search)
    } else {
      await input.type(search, '결')
      await input.keyboard('{Meta>}{Enter}{/Meta}')
    }
    await waitFor(() => expect(bodies).toHaveLength(1))
    expect(bodies[0]).toMatchObject({ name: item.name, categoryIds: [] })
    await settle()
    expect(bodies).toHaveLength(1)
  },
)

test('클릭이 초점을 주지 않는 브라우저에서도 미리 보기 뒤에 바로 저장한다', async () => {
  const { input, bodies } = await openSavable(composingFields[2]!)
  const preview = screen.getByRole('tab', { name: '사용법 미리 보기' })
  fireEvent.click(preview)
  expect(preview).toHaveFocus()
  await input.keyboard('{Meta>}{Enter}{/Meta}')
  await waitFor(() => expect(bodies).toHaveLength(1))
})

test('조합 중 저장 단축키를 누른 뒤 미리 보기 탭을 누르면 예약을 버리고 탭만 바꾼다', async () => {
  const { input, bodies } = await openSavable(composingFields[2]!)
  const target = screen.getByLabelText('사용법')
  pressWhileComposing(target, { metaKey: true })
  const preview = screen.getByRole('tab', { name: '사용법 미리 보기' })
  await input.click(preview)
  expect(preview).toHaveFocus()
  expect(preview).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('tabpanel', { name: '사용법 미리 보기' })).toBeVisible()
  await settle()
  fireEvent.compositionEnd(target)
  await settle()
  expect(bodies).toHaveLength(0)
})

const overlays = [
  {
    overlayName: 'Tool 브라우저 선택 목록',
    ...toolEditor,
    detail: toolDetailOutput,
    open: () => screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }),
    inside: () => screen.getByRole('option', { name: '불필요' }),
  },
  {
    overlayName: 'TC 도움말 팝오버',
    ...caseEditor,
    detail: caseOutput,
    open: () => screen.getByRole('button', { name: '단독 실행 도움말' }),
    inside: () => screen.getByRole('dialog'),
  },
]

test.each(overlays)('$overlayName 안의 저장 단축키로 저장하지 않는다', async (overlay) => {
  const { input, bodies } = await openSavable(overlay)
  await input.click(overlay.open())
  fireEvent.keyDown(overlay.inside(), { key: 'Enter', ctrlKey: true })
  await settle()
  expect(bodies).toHaveLength(0)
})

const excludedShortcutControls = [
  {
    controlName: 'Tool 브라우저 선택',
    ...toolEditor,
    detail: toolDetailOutput,
    control: () => screen.getByRole('combobox', { name: '실행에 필요한 브라우저' }),
  },
  {
    controlName: 'TC 단독 실행 체크 상자',
    ...caseEditor,
    detail: caseOutput,
    control: () => screen.getByRole('checkbox', { name: '단독 실행' }),
  },
  {
    controlName: 'TC 도움말 버튼',
    ...caseEditor,
    detail: caseOutput,
    control: () => screen.getByRole('button', { name: '단독 실행 도움말' }),
  },
]

test.each(excludedShortcutControls)('$controlName 저장 단축키로 저장하지 않는다', async (field) => {
  let requests = 0
  server.use(
    http.get(endpoint(field.detailPath), () => HttpResponse.json(field.detail)),
    http.put(endpoint(field.detailPath), () => {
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
