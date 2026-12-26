import '@testing-library/jest-dom/vitest'

import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test, vi } from 'vitest'

import type { CaseDetail } from '@/api/schema.gen'
import {
  caseDetailResponse,
  caseEditor,
  caseOutput,
  endpoint,
  item,
  openEditor,
  project,
  setupCatalogServer,
  show,
  tool,
  toolListResponse,
  user,
} from '@/test/catalog-page'
import { holdRequest } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const server = setupCatalogServer()

const threeStepsCase: CaseDetail = {
  ...caseOutput,
  steps: [
    { stepNo: 1, title: '첫 단계', bodyMarkdown: '본문1' },
    { stepNo: 2, title: '둘째 단계', bodyMarkdown: '본문2' },
    { stepNo: 3, title: '셋째 단계', bodyMarkdown: '본문3' },
  ],
}

function stepRow(title: string) {
  const row = screen.getByRole('button', { name: title }).closest('li')
  expect(row).not.toBeNull()
  return row as HTMLElement
}

function stepTitles() {
  return within(screen.getByRole('main'))
    .getAllByRole('listitem')
    .map((row) => within(row).getAllByRole('button')[0]?.textContent ?? '')
}

function fireDrag(target: Element, type: string, dataTransfer: unknown, clientY = 0) {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientY, button: 0 })
  Object.defineProperty(event, 'dataTransfer', { value: dataTransfer })
  fireEvent(target, event)
}

function dropLines() {
  return [...document.querySelectorAll('ol > li')].flatMap((row) => [
    ...row.querySelectorAll(':scope > div[aria-hidden="true"]'),
  ])
}

function dragStep(from: string, to: string, position: 'before' | 'after') {
  const handle = stepRow(from).querySelector('[draggable="true"]')
  expect(handle).not.toBeNull()
  const target = stepRow(to)
  const dataTransfer = {
    effectAllowed: '',
    dropEffect: '',
    setData: vi.fn(),
    getData: vi.fn(() => ''),
  }
  target.getBoundingClientRect = () => ({
    top: 100,
    height: 48,
    left: 0,
    right: 300,
    bottom: 148,
    width: 300,
    x: 0,
    y: 100,
    toJSON: () => ({}),
  })
  const clientY = position === 'before' ? 110 : 140
  fireDrag(handle!, 'dragstart', dataTransfer, clientY)
  fireDrag(target, 'dragover', dataTransfer, clientY)
  fireDrag(target, 'drop', dataTransfer, clientY)
  fireDrag(handle!, 'dragend', dataTransfer, clientY)
}

test('새 TC는 단계 0개로 시작하고 이름·단계·제목 오류를 보이며 초점을 앞의 것부터 옮기고 요청하지 않는다', async () => {
  const requests: string[] = []
  server.use(
    http.post(endpoint(caseEditor.listPath), () => {
      requests.push('create')
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  expect(screen.getByRole('heading', { name: '단계 0', level: 2 })).toBeVisible()
  expect(within(screen.getByRole('main')).queryAllByRole('listitem')).toHaveLength(0)
  expect(screen.queryByLabelText('제목')).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: /편집$/, level: 2 })).not.toBeInTheDocument()

  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(await screen.findByText('이름을 입력하세요')).toBeVisible()
  expect(screen.getByRole('alert')).toHaveTextContent('단계를 하나 이상 추가하세요')
  expect(screen.getByLabelText('이름')).toHaveFocus()
  expect(requests).toEqual([])

  await input.type(screen.getByLabelText('이름'), '새 검사')
  expect(screen.queryByText('이름을 입력하세요')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(screen.getByRole('alert')).toHaveTextContent('단계를 하나 이상 추가하세요')
  expect(screen.getByRole('button', { name: '단계 추가' })).toHaveFocus()
  expect(requests).toEqual([])

  await input.click(screen.getByRole('button', { name: '단계 추가' }))
  expect(screen.queryByText('단계를 하나 이상 추가하세요')).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { name: '단계 1', level: 2 })).toBeVisible()
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveFocus()

  await input.click(screen.getByRole('button', { name: '단계 추가' }))
  expect(screen.getByRole('heading', { name: '단계 2', level: 2 })).toBeVisible()
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveFocus()
  await input.click(screen.getByRole('button', { name: '만들기' }))
  expect(screen.getAllByText('오류')).toHaveLength(2)
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveFocus()
  expect(screen.getByText('S1 제목을 입력하세요.')).toBeVisible()
  expect(screen.getAllByRole('button', { name: '제목 없음' })[0]).toHaveAccessibleDescription('오류')
  expect(requests).toEqual([])

  await input.type(screen.getByLabelText('제목'), '첫 제목')
  expect(screen.getAllByText('오류')).toHaveLength(1)
  expect(screen.queryByText('S1 제목을 입력하세요.')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: 'S2 펼치기' }))
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveFocus()
  expect(screen.getByText('S2 제목을 입력하세요.')).toBeVisible()
  await input.type(screen.getByLabelText('제목'), '둘째 제목')
  expect(screen.queryByText('오류')).not.toBeInTheDocument()
})

test('이름과 제목 오류가 함께 있으면 모두 보이고 Enter도 만들어 두 번째 오류에 초점을 두지 않는다', async () => {
  const requests: string[] = []
  server.use(
    http.post(endpoint(caseEditor.listPath), () => {
      requests.push('create')
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  await input.click(screen.getByRole('button', { name: '단계 추가' }))
  const name = screen.getByLabelText('이름')
  await input.click(name)
  await input.keyboard('{Enter}')
  expect(await screen.findByText('이름을 입력하세요')).toBeVisible()
  expect(screen.getByText('S1 제목을 입력하세요.')).toBeVisible()
  expect(screen.getByText('오류')).toBeVisible()
  expect(name).toHaveFocus()
  expect(requests).toEqual([])
})

test('단계를 열고 접고 다시 펼쳐도 입력이 남고 저장 요청에는 내부 키와 stepNo가 없다', async () => {
  const savedCases: unknown[] = []
  server.use(
    http.post(endpoint(caseEditor.listPath), async ({ request }) => {
      savedCases.push(await request.json())
      return HttpResponse.json(caseOutput, { status: 201 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  await input.type(screen.getByLabelText('이름'), '순서 검사')

  await input.click(screen.getByRole('button', { name: '단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '첫')
  await input.type(screen.getByLabelText('S1 본문'), '본문1')
  await input.click(screen.getByRole('button', { name: '단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '둘')
  await input.type(screen.getByLabelText('S2 본문'), '본문2')
  await input.click(screen.getByRole('button', { name: '단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '셋')
  await input.type(screen.getByLabelText('S3 본문'), '본문3')

  await input.click(screen.getByRole('button', { name: '둘' }))
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘')
  expect(screen.getByLabelText('S2 본문')).toHaveValue('본문2')
  expect(screen.getByLabelText('제목')).toHaveFocus()
  await input.type(screen.getByLabelText('제목'), ' 고침')

  await input.click(screen.getByRole('button', { name: '첫' }))
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('S1 본문')).toHaveValue('본문1')
  await input.click(screen.getByRole('button', { name: '첫' }))
  expect(screen.queryByRole('heading', { name: /편집$/, level: 2 })).not.toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: /^S\d 펼치기$/ })).toHaveLength(3)
  expect(screen.getByRole('button', { name: '첫' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S2 펼치기' }))
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘 고침')
  expect(screen.getByLabelText('S2 본문')).toHaveValue('본문2')
  expect(screen.getByLabelText('제목')).toHaveFocus()
  await input.click(screen.getByRole('button', { name: 'S2 접기' }))
  expect(screen.getByRole('button', { name: '둘 고침', expanded: false })).toBeVisible()
  await input.click(screen.getByRole('button', { name: 'S2 펼치기' }))

  await input.click(screen.getByRole('button', { name: 'S2 위로 이동' }))
  expect(stepTitles()).toEqual(['둘 고침', '첫', '셋'])
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘 고침')
  expect(screen.getByRole('button', { name: '둘 고침' })).toHaveFocus()
  expect(screen.getByRole('button', { name: 'S1 위로 이동' })).toHaveAttribute('aria-disabled', 'true')
  expect(screen.getByRole('button', { name: 'S3 아래로 이동' })).toHaveAttribute('aria-disabled', 'true')

  await input.click(screen.getByRole('button', { name: 'S1 아래로 이동' }))
  expect(stepTitles()).toEqual(['첫', '둘 고침', '셋'])
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByRole('button', { name: '둘 고침' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  expect(stepTitles()).toEqual(['둘 고침', '셋'])
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘 고침')
  expect(screen.getByRole('button', { name: '둘 고침' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S2 삭제' }))
  expect(stepTitles()).toEqual(['둘 고침'])
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(savedCases).toHaveLength(1))
  expect(savedCases[0]).toMatchObject({ name: '순서 검사', steps: [{ title: '둘 고침', bodyMarkdown: '본문2' }] })
  const steps = (savedCases[0] as { steps: Record<string, unknown>[] }).steps
  expect(Object.keys(steps[0] ?? {}).sort()).toEqual(['bodyMarkdown', 'title'])
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('편집의 단계 순서를 바꾸면 선택·입력·stepNo가 따라가고 새 단계에는 stepNo가 없다', async () => {
  let saved: unknown
  server.use(
    caseDetailResponse(threeStepsCase),
    http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(threeStepsCase)
    }),
  )
  const { input } = await openEditor(caseEditor)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])

  await input.click(screen.getByRole('button', { name: 'S2 위로 이동' }))
  expect(stepTitles()).toEqual(['둘째 단계', '첫 단계', '셋째 단계'])
  expect(within(stepRow('둘째 단계')).getByText('S1')).toBeVisible()
  expect(within(stepRow('첫 단계')).getByText('S2')).toBeVisible()
  expect(screen.getByRole('button', { name: '첫 단계', expanded: true })).toBeVisible()
  expect(screen.getByRole('heading', { name: 'S2 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('첫 단계')
  expect(screen.getByRole('button', { name: '둘째 단계' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S1 펼치기' }))
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘째 단계')
  expect(screen.getByLabelText('제목')).toHaveFocus()
  await input.type(screen.getByLabelText('S1 본문'), ' 고침')

  dragStep('셋째 단계', '첫 단계', 'before')
  expect(stepTitles()).toEqual(['둘째 단계', '셋째 단계', '첫 단계'])
  expect(within(stepRow('둘째 단계')).getByText('S1')).toBeVisible()
  expect(screen.getByRole('button', { name: '둘째 단계', expanded: true })).toBeVisible()
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('S1 본문')).toHaveValue('본문2 고침')
  expect(screen.getByRole('button', { name: '셋째 단계' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: '단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '새 단계')
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({
    expectedRevision: 1,
    steps: [
      { stepNo: 2, title: '둘째 단계', bodyMarkdown: '본문2 고침' },
      { stepNo: 3, title: '셋째 단계', bodyMarkdown: '본문3' },
      { stepNo: 1, title: '첫 단계', bodyMarkdown: '본문1' },
      { title: '새 단계', bodyMarkdown: '' },
    ],
  })
  const savedSteps = (saved as { steps: Record<string, unknown>[] }).steps
  expect(Object.keys(savedSteps[3] ?? {}).sort()).toEqual(['bodyMarkdown', 'title'])
})

test('단계 삭제는 선택하지 않은 행의 선택을 유지하고 선택한 행은 다음·이전 행을 선택하며 초점을 옮긴다', async () => {
  server.use(caseDetailResponse(threeStepsCase))
  const { input } = await openEditor(caseEditor)

  await input.click(screen.getByRole('button', { name: 'S2 펼치기' }))
  expect(screen.getByLabelText('제목')).toHaveValue('둘째 단계')
  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  expect(stepTitles()).toEqual(['둘째 단계', '셋째 단계'])
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('둘째 단계')
  expect(screen.getByRole('button', { name: '둘째 단계', expanded: true })).toBeVisible()
  expect(screen.getByRole('button', { name: '둘째 단계' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  expect(stepTitles()).toEqual(['셋째 단계'])
  expect(screen.getByRole('heading', { name: 'S1 편집', level: 2 })).toBeVisible()
  expect(screen.getByLabelText('제목')).toHaveValue('셋째 단계')
  expect(screen.getByRole('button', { name: '셋째 단계' })).toHaveFocus()

  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  expect(screen.getByRole('heading', { name: '단계 0', level: 2 })).toBeVisible()
  expect(screen.queryByRole('heading', { name: /편집$/, level: 2 })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '단계 추가' })).toHaveFocus()
  const notice = screen.getByRole('region', { name: '알림' })
  await waitFor(() => expect(within(notice).getAllByRole('button', { name: '되돌리기' })).toHaveLength(1))
  await input.keyboard('{Alt>}[KeyT]{/Alt}{Tab}{Tab}{Tab}')
  expect(within(notice).getByRole('button', { name: '되돌리기' })).toHaveFocus()
  await input.keyboard('{Enter}')
  expect(stepTitles()).toEqual(['셋째 단계'])
  expect(screen.getByRole('button', { name: '셋째 단계', expanded: true })).toHaveFocus()
})

test.each([
  [1, '첫 단계'],
  [2, '둘째 단계'],
  [3, '셋째 단계'],
] as const)('S%i 삭제를 되돌리면 원래 자리에 돌아오고 이름에 초점을 둔다', async (position, title) => {
  server.use(caseDetailResponse(threeStepsCase))
  const { input } = await openEditor(caseEditor)
  await input.click(screen.getByRole('button', { name: `S${position} 삭제` }))
  expect(stepTitles()).not.toContain(title)
  expect(await screen.findByText('단계를 삭제했습니다.')).toBeVisible()
  await input.click(screen.getByRole('button', { name: '되돌리기' }))
  expect(stepTitles()).toEqual(threeStepsCase.steps.map((step) => step.title))
  expect(screen.getByRole('button', { name: title, expanded: position === 1 })).toHaveFocus()
})

test('삭제 뒤 끌어 옮기고 추가해도 되돌리기는 고치던 단계의 입력과 오류를 복원한다', async () => {
  server.use(caseDetailResponse(threeStepsCase))
  const { input } = await openEditor(caseEditor)
  await input.clear(screen.getByLabelText('제목'))
  await input.type(screen.getByLabelText('S1 본문'), ' 고침')
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(screen.getByText('S1 제목을 입력하세요.')).toBeVisible()
  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  dragStep('셋째 단계', '둘째 단계', 'before')
  await input.click(screen.getByRole('button', { name: '단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '새 단계')
  await input.click(await screen.findByRole('button', { name: '되돌리기' }))
  expect(stepTitles()).toEqual(['제목 없음', '셋째 단계', '둘째 단계', '새 단계'])
  const restored = screen.getByRole('button', { name: '제목 없음', expanded: true })
  expect(restored).toHaveFocus()
  expect(restored).toHaveAccessibleDescription('미저장 오류')
  expect(screen.getByLabelText('제목')).toHaveValue('')
  expect(screen.getByLabelText('S1 본문')).toHaveValue('본문1 고침')
})

test('단계가 없어 저장을 보내지 못하면 되돌리기가 남고, 저장을 보내면 닫힌다', async () => {
  const request = holdRequest()
  server.use(
    caseDetailResponse(),
    http.put(endpoint(caseEditor.detailPath), async () => {
      await request.waitForRelease()
      return HttpResponse.json(caseOutput)
    }),
  )
  const { input, router } = await openEditor(caseEditor)
  const save = screen.getByRole('button', { name: '저장' })
  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  await input.click(save)
  expect(screen.getByText('단계를 하나 이상 추가하세요')).toBeVisible()
  await input.click(await screen.findByRole('button', { name: '되돌리기' }))
  await input.click(screen.getByRole('button', { name: '단계 추가' }))
  await input.type(screen.getByLabelText('제목'), '둘째 단계')
  await input.click(screen.getByRole('button', { name: 'S1 삭제' }))
  await screen.findByRole('button', { name: '되돌리기' })
  await input.click(save)
  await request.started
  try {
    await waitFor(() => expect(screen.queryByRole('button', { name: '되돌리기' })).not.toBeInTheDocument())
  } finally {
    request.release()
  }
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('끌기 취소, 목록 밖 놓기, 파일 끌어놓기는 단계 순서와 값을 바꾸지 않는다', async () => {
  server.use(caseDetailResponse(threeStepsCase))
  await openEditor(caseEditor)

  const handle = stepRow('첫 단계').querySelector('[draggable="true"]')
  expect(handle).not.toBeNull()
  const target = stepRow('셋째 단계')
  const dataTransfer = {
    effectAllowed: '',
    dropEffect: '',
    setData: vi.fn(),
    getData: vi.fn(() => ''),
  }
  target.getBoundingClientRect = () => ({
    top: 100,
    height: 48,
    left: 0,
    right: 300,
    bottom: 148,
    width: 300,
    x: 0,
    y: 100,
    toJSON: () => ({}),
  })
  fireDrag(handle!, 'dragstart', dataTransfer, 110)
  fireDrag(target, 'dragover', dataTransfer, 110)
  fireEvent.keyDown(window, { key: 'Escape' })
  fireDrag(target, 'drop', dataTransfer, 110)
  fireDrag(handle!, 'dragend', dataTransfer, 110)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])

  const outsideHandle = stepRow('첫 단계').querySelector('[draggable="true"]')
  fireDrag(outsideHandle!, 'dragstart', dataTransfer, 110)
  fireDrag(document.body, 'drop', dataTransfer, 110)
  fireDrag(outsideHandle!, 'dragend', dataTransfer, 110)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])

  const files = { types: ['Files'], effectAllowed: '', dropEffect: '', setData: vi.fn(), getData: vi.fn(() => '') }
  fireDrag(stepRow('둘째 단계'), 'dragover', files, 110)
  fireDrag(stepRow('둘째 단계'), 'drop', files, 110)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])
  expect(screen.getByLabelText('제목')).toHaveValue('첫 단계')
  expect(screen.getByLabelText('S1 본문')).toHaveValue('본문1')
})

test('목록 간격에 놓아도 포인터 위치로 놓을 자리를 다시 계산해 선 자리로 옮긴다', async () => {
  server.use(caseDetailResponse(threeStepsCase))
  await openEditor(caseEditor)

  const handle = stepRow('첫 단계').querySelector('[draggable="true"]')
  expect(handle).not.toBeNull()
  const target = stepRow('셋째 단계')
  const list = stepRow('첫 단계').closest('ol')
  expect(list).not.toBeNull()
  const dataTransfer = {
    effectAllowed: '',
    dropEffect: '',
    setData: vi.fn(),
    getData: vi.fn(() => ''),
  }
  const rect = (top: number) => ({
    top,
    height: 48,
    left: 0,
    right: 300,
    bottom: top + 48,
    width: 300,
    x: 0,
    y: top,
    toJSON: () => ({}),
  })
  stepRow('첫 단계').getBoundingClientRect = () => rect(100)
  stepRow('둘째 단계').getBoundingClientRect = () => rect(156)
  stepRow('셋째 단계').getBoundingClientRect = () => rect(212)

  fireDrag(handle!, 'dragstart', dataTransfer, 250)
  fireDrag(target, 'dragover', dataTransfer, 250)
  expect(dropLines()).toHaveLength(1)
  fireDrag(list!, 'dragover', dataTransfer, 208)
  fireDrag(list!, 'drop', dataTransfer, 208)
  fireDrag(handle!, 'dragend', dataTransfer, 208)
  expect(stepTitles()).toEqual(['둘째 단계', '첫 단계', '셋째 단계'])
})

test('저장 응답을 기다리는 동안 단계 이동과 입력·선택을 막고 실패하면 다시 편집할 수 있다', async () => {
  const held = holdRequest()
  const detailWithTool: CaseDetail = { ...threeStepsCase, toolIds: [tool.id] }
  server.use(
    toolListResponse([tool]),
    caseDetailResponse(detailWithTool),
    http.put(endpoint(caseEditor.detailPath), async () => {
      await held.waitForRelease()
      return HttpResponse.json({ code: 'UNAVAILABLE', retryable: true }, { status: 503 })
    }),
  )
  const { input } = await openEditor(caseEditor)
  await screen.findByRole('button', { name: `${tool.name} 빼기` })
  const titleInput = screen.getByLabelText('제목')
  const form = titleInput.closest('form')
  expect(form).not.toBeNull()
  titleInput.focus()
  fireEvent.submit(form!)
  await held.started
  const up = screen.getByRole('button', { name: 'S2 위로 이동' })
  const firstUp = screen.getByRole('button', { name: 'S1 위로 이동' })
  const lastDown = screen.getByRole('button', { name: 'S3 아래로 이동' })
  await waitFor(() => expect(up).toHaveAttribute('aria-disabled', 'true'))
  expect(screen.getByRole('button', { name: '단계 추가' })).toHaveAttribute('aria-disabled', 'true')
  expect(screen.getByRole('button', { name: 'S1 삭제' })).toHaveAttribute('aria-disabled', 'true')
  expect(firstUp).toHaveAttribute('aria-disabled', 'true')
  expect(lastDown).toHaveAttribute('aria-disabled', 'true')
  expect(firstUp).not.toBeDisabled()
  expect(lastDown).not.toBeDisabled()
  expect(titleInput).toHaveProperty('readOnly', true)
  expect(titleInput).toHaveFocus()
  await input.type(titleInput, ' 변경')
  expect(titleInput).toHaveValue('첫 단계')
  await input.click(up)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])
  expect(up).toHaveFocus()
  const exclusive = screen.getByRole('checkbox', { name: '단독 실행' })
  const chip = screen.getByRole('button', { name: `${tool.name} 빼기` })
  expect(exclusive).toHaveAttribute('aria-disabled', 'true')
  expect(chip).toHaveAttribute('aria-disabled', 'true')
  await input.click(exclusive)
  await input.click(chip)
  expect(exclusive).not.toBeChecked()
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  const search = screen.getByRole('combobox', { name: '참조 Tool' })
  expect(search).toHaveAttribute('readonly')
  await input.click(search)
  expect(screen.queryByRole('listbox', { name: '참조 Tool 후보' })).not.toBeInTheDocument()
  firstUp.focus()
  expect(firstUp).toHaveFocus()

  held.release()
  expect(await screen.findByRole('alert')).toHaveTextContent('요청을 완료하지 못했습니다. 다시 시도하세요.')
  await waitFor(() => expect(up).not.toHaveAttribute('aria-disabled'))
  expect(titleInput).toHaveProperty('readOnly', false)
  expect(firstUp).toHaveFocus()
  expect(firstUp).toHaveAttribute('aria-disabled', 'true')
  expect(firstUp).not.toBeDisabled()
  expect(lastDown).toHaveAttribute('aria-disabled', 'true')
  expect(lastDown).not.toBeDisabled()
  await input.click(firstUp)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계', '셋째 단계'])
  expect(firstUp).toHaveFocus()
  await input.click(up)
  expect(stepTitles()).toEqual(['둘째 단계', '첫 단계', '셋째 단계'])
  await input.click(exclusive)
  expect(exclusive).toBeChecked()
  const editableChip = screen.getByRole('button', { name: `${tool.name} 빼기` })
  await input.click(editableChip)
  expect(screen.queryByRole('button', { name: `${tool.name} 빼기` })).not.toBeInTheDocument()
  expect(search).toHaveFocus()
  await input.click(search)
  const editableOption = await screen.findByRole('option', { name: new RegExp(tool.name) })
  expect(editableOption).toHaveAttribute('aria-selected', 'false')
  await input.click(editableOption)
  expect(screen.getByRole('button', { name: `${tool.name} 빼기` })).toBeVisible()
  expect(editableOption).toHaveAttribute('aria-selected', 'true')
  await input.keyboard('{Escape}')
  titleInput.focus()
  await input.type(titleInput, ' 고침')
  expect(titleInput).toHaveValue('첫 단계 고침')
})

test('끌던 행으로 돌아오거나 끄는 도중 단계를 삭제하면 놓기 선과 끌기 상태를 지운다', async () => {
  server.use(caseDetailResponse(threeStepsCase))
  await openEditor(caseEditor)

  const handle = stepRow('첫 단계').querySelector('[draggable="true"]')
  expect(handle).not.toBeNull()
  const dataTransfer = {
    effectAllowed: '',
    dropEffect: '',
    setData: vi.fn(),
    getData: vi.fn(() => ''),
  }
  fireDrag(handle!, 'dragstart', dataTransfer, 110)
  fireDrag(stepRow('둘째 단계'), 'dragover', dataTransfer, 110)
  expect(dropLines()).toHaveLength(1)
  fireDrag(stepRow('첫 단계'), 'dragover', dataTransfer, 110)
  expect(dropLines()).toHaveLength(0)

  fireDrag(stepRow('둘째 단계'), 'dragover', dataTransfer, 110)
  expect(dropLines()).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: 'S3 삭제' }))
  expect(dropLines()).toHaveLength(0)
  const files = { types: ['Files'], effectAllowed: '', dropEffect: '', setData: vi.fn(), getData: vi.fn(() => '') }
  fireDrag(stepRow('둘째 단계'), 'dragover', files, 110)
  expect(dropLines()).toHaveLength(0)
  expect(stepTitles()).toEqual(['첫 단계', '둘째 단계'])
})

test('편집에서 단계를 바꾸면 미저장 배지와 이름 버튼 설명이 바뀌고 새 TC에는 미저장이 보이지 않는다', async () => {
  server.use(caseDetailResponse(threeStepsCase))
  const first = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(first.queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  expect(screen.queryByText('미저장')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '첫 단계' })).toHaveAttribute('aria-expanded', 'true')
  await first.input.type(screen.getByLabelText('제목'), ' 고침')
  expect(within(stepRow('첫 단계 고침')).getByText('미저장')).toBeVisible()
  expect(screen.getByRole('button', { name: '첫 단계 고침' })).toHaveAccessibleDescription('미저장')
  first.view.unmount()
  cleanup()

  const second = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(second.queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  await second.input.click(screen.getByRole('button', { name: '단계 추가' }))
  await second.input.type(screen.getByLabelText('제목'), '단계')
  expect(screen.queryByText('미저장')).not.toBeInTheDocument()
})

test('도움말을 연 채 다른 칸을 누르면 초점이 그곳에 남고 Esc로 닫으면 버튼으로 돌아간다', async () => {
  const { queryClient, input } = show(`/tcs/new?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: '새 TC', level: 1 })
  const name = screen.getByLabelText('이름')
  const checkbox = screen.getByRole('checkbox', { name: '단독 실행' })
  await input.click(checkbox)
  expect(checkbox).toBeChecked()
  const help = screen.getByRole('button', { name: '단독 실행 도움말' })
  const firstParagraph =
    '이 TC를 실행하는 사람의 다른 실행이 모두 끝나면 이 TC만 시작합니다. 이 TC가 끝날 때까지 그 사람의 다음 실행은 기다립니다.'
  const secondParagraph = '실행 한도를 시험하거나 공용 데이터를 바꿔 다른 실행과 겹치면 결과가 달라지는 TC에 켜세요.'

  await input.click(help)
  expect(await screen.findByText(firstParagraph)).toBeVisible()
  expect(screen.getByText(secondParagraph)).toBeVisible()
  await input.click(help)
  await waitFor(() => expect(screen.queryByText(firstParagraph)).not.toBeInTheDocument())
  await waitFor(() => expect(help).toHaveFocus())

  await input.click(help)
  await screen.findByText(firstParagraph)
  await input.click(name)
  await waitFor(() => expect(screen.queryByText(firstParagraph)).not.toBeInTheDocument())
  expect(name).toHaveFocus()
  await input.keyboard('도움말 검사')
  expect(name).toHaveValue('도움말 검사')
  expect(checkbox).toBeChecked()

  await input.click(help)
  await screen.findByText(firstParagraph)
  await input.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByText(firstParagraph)).not.toBeInTheDocument())
  await waitFor(() => expect(help).toHaveFocus())
  expect(name).toHaveValue('도움말 검사')
  expect(checkbox).toBeChecked()

  await input.click(help)
  await screen.findByText(firstParagraph)
  await input.click(screen.getByRole('button', { name: '단계 추가' }))
  await waitFor(() => expect(screen.queryByText(firstParagraph)).not.toBeInTheDocument())
  expect(screen.getByLabelText('제목')).toHaveFocus()

  await input.click(help)
  await screen.findByText(firstParagraph)
  await input.click(screen.getByRole('button', { name: '만들기' }))
  await waitFor(() => expect(screen.queryByText(firstParagraph)).not.toBeInTheDocument())
  await waitFor(() => expect(screen.getByLabelText('제목')).toHaveFocus())
  expect(screen.getByText('S1 제목을 입력하세요.')).toBeVisible()
  expect(name).toHaveValue('도움말 검사')
})
