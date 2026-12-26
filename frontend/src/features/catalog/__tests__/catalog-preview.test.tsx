import '@testing-library/jest-dom/vitest'

import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import type { CaseDetail, ToolDetail, ToolListItem } from '@/api/schema.gen'
import {
  asToolDetail,
  caseDetailResponse,
  caseEditor,
  caseOutput,
  endpoint,
  openEditor,
  project,
  setupCatalogServer,
  show,
  tool,
  toolEditor,
  user,
} from '@/test/catalog-page'
import { holdResponse } from '@/test/hold-response'
import { waitForProjects } from '@/test/wait-for-projects'

const server = setupCatalogServer()

test('처음 개요가 비었거나 공백뿐이면 접고 내용이 있으면 펼치며 접은 개요의 값도 저장 요청에 들어간다', async () => {
  let saved: unknown
  server.use(
    caseDetailResponse({ ...caseOutput, outlineMarkdown: '개요 내용' }),
    http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(caseOutput)
    }),
  )
  const { input } = await openEditor(caseEditor)
  const toggle = screen.getByRole('button', { name: '개요 (선택)' })
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  expect(toggle).toHaveAttribute('aria-controls', 'tc-outline-panel')
  const outline = screen.getByLabelText('개요')
  expect(outline).toHaveValue('개요 내용')
  await input.clear(outline)
  await input.type(outline, '접힌 개요')
  await input.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByLabelText('개요')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ outlineMarkdown: '접힌 개요' })
})

test('공백뿐인 개요는 처음에 접혀 있고 펼쳐서 고친 값도 저장 요청에 들어간다', async () => {
  let saved: unknown
  server.use(
    caseDetailResponse({ ...caseOutput, outlineMarkdown: '   ' }),
    http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(caseOutput)
    }),
  )
  const { input } = await openEditor(caseEditor)
  const toggle = screen.getByRole('button', { name: '개요 (선택)' })
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByLabelText('개요')).not.toBeInTheDocument()
  await input.click(toggle)
  const outline = screen.getByLabelText('개요')
  expect(outline).toHaveValue('   ')
  await input.type(outline, '내용')
  await input.click(toggle)
  await input.click(screen.getByRole('button', { name: '저장' }))
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ outlineMarkdown: '   내용' })
})

test('개요 칸은 안쪽 라벨을 입력 칸의 낭독 이름으로 연결하고 탭 낭독 이름에도 칸 이름을 쓴다', async () => {
  server.use(caseDetailResponse({ ...caseOutput, outlineMarkdown: '개요 내용' }))
  await openEditor(caseEditor)
  const textbox = screen.getByRole('textbox', { name: '개요' })
  const label = screen.getByText('개요', { selector: 'label' })
  expect(textbox).toHaveAttribute('id', 'tc-outline')
  expect(label).toHaveAttribute('for', 'tc-outline')
  expect(screen.getByRole('tablist', { name: '개요 보기 방식' })).toBeInTheDocument()
  expect(screen.getByRole('tab', { name: '개요 편집' })).toBeInTheDocument()
  expect(screen.getByRole('tab', { name: '개요 미리 보기' })).toBeInTheDocument()
})

test('편집 중에는 숨은 미리 보기를 만들지 않고 미리 보기를 열 때만 마크다운을 변환한다', async () => {
  server.use(caseDetailResponse({ ...caseOutput, outlineMarkdown: previewContent('개요') }))
  const { input } = await openEditor(caseEditor)
  const previewPanel = () => {
    const previewTab = screen.getByRole('tab', { name: '개요 미리 보기' })
    const id = previewTab.getAttribute('aria-controls')
    const panel = id ? document.getElementById(id) : null
    if (!panel) throw new Error('미리 보기 패널을 찾지 못했습니다.')
    return panel
  }
  expect(previewPanel().querySelector('h1, ul')).toBeNull()

  await input.click(screen.getByRole('tab', { name: '개요 미리 보기' }))
  const active = screen.getByRole('tabpanel', { name: '개요 미리 보기' })
  expect(within(active).getByRole('heading', { name: '개요 제목' })).toBeVisible()

  await input.click(screen.getByRole('tab', { name: '개요 편집' }))
  expect(previewPanel().querySelector('h1, ul')).toBeNull()
})

const previewContent = (name: string) =>
  `# ${name} 제목\n\n- ${name} 목록\n\n<script>alert('${name}')</script>\n\n<strong>${name} 태그</strong>\n\n![사진](data:image/png;base64,AAAA)`

const previewFields = [
  {
    fieldName: '개요',
    ...caseEditor,
    region: '개요 미리 보기',
    label: '개요',
    detail: (content: string): CaseDetail => ({ ...caseOutput, outlineMarkdown: content }),
    savedContent: (saved: unknown) => (saved as CaseDetail).outlineMarkdown,
  },
  {
    fieldName: '단계 본문',
    ...caseEditor,
    region: 'S1 본문 미리 보기',
    label: 'S1 본문',
    detail: (content: string): CaseDetail => ({
      ...caseOutput,
      steps: [{ stepNo: 1, title: '첫 단계', bodyMarkdown: content }],
    }),
    savedContent: (saved: unknown) => (saved as CaseDetail).steps[0]?.bodyMarkdown ?? '',
  },
  {
    fieldName: '사용법',
    ...toolEditor,
    region: '사용법 미리 보기',
    label: '사용법',
    detail: (content: string): ToolDetail => asToolDetail({ ...tool, bodyMarkdown: content }),
    savedContent: (saved: unknown) => (saved as ToolDetail).bodyMarkdown,
  },
]

test.each(previewFields)(
  '$fieldName 미리 보기로 바꾸면 Markdown 결과를 안전하게 보이고 돌아와도 입력을 유지하며 미리 보기에서 저장한다',
  async (field) => {
    const content = previewContent(field.fieldName)
    const detail = field.detail(content)
    let saved: unknown
    server.use(
      http.get(endpoint(field.detailPath), () => HttpResponse.json(detail)),
      http.put(endpoint(field.detailPath), async ({ request }) => {
        saved = await request.json()
        return HttpResponse.json({ ...detail, revision: 2 })
      }),
    )
    const { input, router, heading } = await openEditor(field)
    expect(heading).toBeVisible()
    const editTab = screen.getByRole('tab', { name: `${field.label} 편집` })
    const previewTab = screen.getByRole('tab', { name: `${field.label} 미리 보기` })
    expect(editTab).toHaveAttribute('aria-selected', 'true')
    expect(previewTab).toHaveAttribute('aria-selected', 'false')
    expect(screen.getByRole('tablist', { name: `${field.label} 보기 방식` })).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: field.label })).toHaveValue(content)

    await input.click(previewTab)
    const region = screen.getByRole('tabpanel', { name: field.region })
    expect(within(region).getByRole('heading', { name: `${field.fieldName} 제목` })).toBeVisible()
    expect(within(region).getByRole('listitem')).toHaveTextContent(`${field.fieldName} 목록`)
    expect(region.querySelector('script, img, strong')).toBeNull()
    expect(region).not.toHaveTextContent('alert(')
    const label = screen.getByText(field.label, { selector: 'label' })
    if (field.fieldName === '개요') expect(label).toBeInTheDocument()
    else expect(label).toBeVisible()
    expect(screen.queryByRole('textbox', { name: field.label })).not.toBeInTheDocument()
    expect(previewTab).toHaveFocus()
    expect(previewTab).toHaveAttribute('aria-selected', 'true')
    expect(editTab).toHaveAttribute('aria-selected', 'false')

    await input.click(editTab)
    expect(editTab).toHaveFocus()
    expect(screen.getByLabelText(field.label)).toHaveValue(content)

    await input.click(previewTab)
    const save = screen.getByRole('button', { name: '저장' })
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
    await input.click(save)
    await waitFor(() => expect(saved).toBeDefined())
    expect(field.savedContent(saved)).toBe(content)
    await waitFor(() => expect(router.state.location.pathname).toBe(field.listRoute))
  },
)

test('빈 사용법 미리 보기에서 저장하면 편집으로 바꾸고 입력 칸에 초점을 두며 요청하지 않는다', async () => {
  const emptyBodyTool: ToolListItem = { ...tool, bodyMarkdown: '' }
  let requests = 0
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${emptyBodyTool.id}`), () =>
      HttpResponse.json(asToolDetail(emptyBodyTool)),
    ),
    http.put(endpoint(`/projects/${project.id}/tools/${emptyBodyTool.id}`), () => {
      requests += 1
      return HttpResponse.json(asToolDetail({ ...emptyBodyTool, bodyMarkdown: '채운 사용법', revision: 2 }))
    }),
  )
  const { queryClient, input } = show(`/tools/${emptyBodyTool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${emptyBodyTool.name} 편집`, level: 1 })).toBeVisible()
  await input.click(screen.getByRole('tab', { name: '사용법 미리 보기' }))
  const region = screen.getByRole('tabpanel', { name: '사용법 미리 보기' })
  expect(region).toHaveTextContent('—')
  expect(screen.queryByLabelText('사용법')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByText('사용법을 입력하세요')).toBeVisible()
  const bodyInput = screen.getByLabelText('사용법')
  expect(bodyInput).toHaveFocus()
  expect(bodyInput).toHaveValue('')
  expect(bodyInput).toHaveAttribute('aria-describedby', 'tool-body-error')
  expect(screen.queryByRole('tabpanel', { name: '사용법 미리 보기' })).not.toBeInTheDocument()
  expect(screen.getByRole('tab', { name: '사용법 편집' })).toHaveAttribute('aria-selected', 'true')
  expect(requests).toBe(0)
})

test('개요를 접었다 펴도 미리 보기 상태를 유지한다', async () => {
  server.use(caseDetailResponse())
  const { input } = await openEditor(caseEditor)
  await input.click(screen.getByRole('tab', { name: '개요 미리 보기' }))
  expect(screen.getByRole('tabpanel', { name: '개요 미리 보기' })).toBeVisible()
  const toggle = screen.getByRole('button', { name: '개요 (선택)' })
  await input.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('tabpanel', { name: '개요 미리 보기' })).not.toBeInTheDocument()
  await input.click(toggle)
  expect(screen.getByRole('tabpanel', { name: '개요 미리 보기' })).toBeVisible()
})

test('다른 단계를 고르면 본문은 편집으로 시작하고 순서만 바꾸면 보던 상태를 유지한다', async () => {
  const twoSteps: CaseDetail = {
    ...caseOutput,
    steps: [
      { stepNo: 1, title: '첫 단계', bodyMarkdown: '첫 본문' },
      { stepNo: 2, title: '둘째 단계', bodyMarkdown: '둘째 본문' },
    ],
  }
  server.use(caseDetailResponse(twoSteps))
  const { input } = await openEditor(caseEditor)
  await input.click(screen.getByRole('tab', { name: 'S1 본문 미리 보기' }))
  expect(screen.getByRole('tabpanel', { name: 'S1 본문 미리 보기' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: 'S1 아래로 이동' }))
  expect(screen.getByRole('tab', { name: 'S2 본문 미리 보기' })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('tabpanel', { name: 'S2 본문 미리 보기' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '둘째 단계' }))
  expect(screen.getByRole('tab', { name: 'S1 본문 편집' })).toHaveAttribute('aria-selected', 'true')
  expect(screen.queryByRole('tabpanel', { name: /미리 보기$/ })).not.toBeInTheDocument()
  expect(screen.getByLabelText('S1 본문')).toHaveValue('둘째 본문')
})

test('저장 요청 중에도 미리 보기와 편집을 전환한다', async () => {
  const held = holdResponse()
  let requests = 0
  let saved: unknown
  server.use(
    caseDetailResponse(),
    http.put(endpoint(caseEditor.detailPath), async ({ request }) => {
      requests += 1
      saved = await request.json()
      await held.pending
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  const { input, router } = await openEditor(caseEditor)
  await input.click(screen.getByRole('tab', { name: '개요 미리 보기' }))
  expect(screen.getByRole('tabpanel', { name: '개요 미리 보기' })).toBeVisible()
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  await input.click(save)
  await waitFor(() => expect(requests).toBe(1))
  await input.click(screen.getByRole('tab', { name: '개요 편집' }))
  const outline = screen.getByLabelText('개요')
  expect(outline).toHaveValue('개요 내용')
  expect(outline).toHaveAttribute('readonly')
  await input.click(screen.getByRole('tab', { name: '개요 미리 보기' }))
  expect(screen.getByRole('tabpanel', { name: '개요 미리 보기' })).toBeVisible()
  held.release()
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ outlineMarkdown: '개요 내용' })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('미리 보기의 일반 링크는 새 탭으로 열고 # 링크와 각주는 화면 안에서 이동한다', async () => {
  const body = '[문서](https://example.org/doc) [개요](#overview) [^1]\n\n[^1]: 설명'
  server.use(
    http.get(endpoint(toolEditor.detailPath), () => HttpResponse.json(asToolDetail({ ...tool, bodyMarkdown: body }))),
  )
  const { input, heading } = await openEditor(toolEditor)
  expect(heading).toBeVisible()
  await input.click(screen.getByRole('tab', { name: '사용법 미리 보기' }))
  const region = screen.getByRole('tabpanel', { name: '사용법 미리 보기' })
  const link = within(region).getByRole('link', { name: '문서' })
  expect(link).toHaveAttribute('href', 'https://example.org/doc')
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  const hash = within(region).getByRole('link', { name: '개요' })
  expect(hash).toHaveAttribute('href', '#overview')
  expect(hash).not.toHaveAttribute('rel')
  for (const anchor of [...region.querySelectorAll<HTMLAnchorElement>('a[href^="#"]')]) {
    expect(anchor).not.toHaveAttribute('target')
  }
  expect(region.querySelector('a[data-footnote-ref]')).not.toBeNull()
  expect(region.querySelector('a[data-footnote-backref]')).not.toBeNull()
})

test('미리 보기로 바꿨다가 돌아와도 같은 입력 칸과 선택 범위가 남는다', async () => {
  server.use(caseDetailResponse())
  const { input, heading } = await openEditor(caseEditor)
  expect(heading).toBeVisible()
  const textarea = screen.getByLabelText<HTMLTextAreaElement>('개요')
  textarea.focus()
  textarea.setSelectionRange(1, 3)
  await input.click(screen.getByRole('tab', { name: '개요 미리 보기' }))
  expect(textarea.isConnected).toBe(true)
  expect(textarea).not.toBeVisible()
  expect(textarea.selectionStart).toBe(1)
  expect(textarea.selectionEnd).toBe(3)
  expect(screen.queryByLabelText('개요')).not.toBeInTheDocument()
  await input.click(screen.getByRole('tab', { name: '개요 편집' }))
  expect(screen.getByLabelText('개요')).toBe(textarea)
  expect(textarea.selectionStart).toBe(1)
  expect(textarea.selectionEnd).toBe(3)
})

test('미리 보기의 주소가 빈 링크는 href 없이 그리고 # 링크는 그대로 둔다', async () => {
  const body = '[빈]() [위험](javascript:alert(1)) [해시](#overview)'
  server.use(
    http.get(endpoint(toolEditor.detailPath), () => HttpResponse.json(asToolDetail({ ...tool, bodyMarkdown: body }))),
  )
  const { input, heading } = await openEditor(toolEditor)
  expect(heading).toBeVisible()
  await input.click(screen.getByRole('tab', { name: '사용법 미리 보기' }))
  const region = screen.getByRole('tabpanel', { name: '사용법 미리 보기' })
  for (const name of ['빈', '위험']) {
    const link = within(region).getByText(name)
    expect(link.tagName).toBe('A')
    expect(link).not.toHaveAttribute('href')
  }
  const hash = within(region).getByRole('link', { name: '해시' })
  expect(hash).toHaveAttribute('href', '#overview')
  expect(hash).not.toHaveAttribute('target')
})

test('단계 제목을 비운 채 본문 미리 보기에서 저장하면 제목에 초점을 두고 미리 보기를 유지한다', async () => {
  server.use(caseDetailResponse())
  const { input, heading } = await openEditor(caseEditor)
  expect(heading).toBeVisible()
  await input.clear(screen.getByLabelText('제목'))
  await input.click(screen.getByRole('tab', { name: 'S1 본문 미리 보기' }))
  expect(screen.getByRole('tabpanel', { name: 'S1 본문 미리 보기' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByText('S1 제목을 입력하세요.')).toBeVisible()
  await waitFor(() => expect(screen.getByLabelText('제목')).toHaveFocus())
  expect(screen.getByRole('tabpanel', { name: 'S1 본문 미리 보기' })).toBeVisible()
  expect(screen.getByRole('tab', { name: 'S1 본문 미리 보기' })).toHaveAttribute('aria-selected', 'true')
})
