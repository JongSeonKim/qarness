import '@testing-library/jest-dom/vitest'

import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import type { CaseDetail, ToolDetail, ToolListItem } from '@/api/schema.gen'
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

test('처음 개요가 비었거나 공백뿐이면 접고 내용이 있으면 펼치며 접은 개요의 값도 저장 요청에 들어간다', async () => {
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, outlineMarkdown: '개요 내용' }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(caseOutput)
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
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
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () =>
      HttpResponse.json({ ...caseOutput, outlineMarkdown: '   ' }),
    ),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      saved = await request.json()
      return HttpResponse.json(caseOutput)
    }),
  )
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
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

const previewContent = (name: string) =>
  `# ${name} 제목\n\n- ${name} 목록\n\n<script>alert('${name}')</script>\n\n<strong>${name} 태그</strong>\n\n![사진](data:image/png;base64,AAAA)`

const previewFields = [
  {
    fieldName: '개요',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    heading: `${item.key} ${item.name} 편집`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    listRoute: '/tcs',
    group: '개요 보기',
    region: '개요 미리 보기',
    label: '개요',
    detail: (content: string): CaseDetail => ({ ...caseOutput, outlineMarkdown: content }),
    savedContent: (saved: unknown) => (saved as CaseDetail).outlineMarkdown,
  },
  {
    fieldName: '단계 본문',
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    heading: `${item.key} ${item.name} 편집`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    listRoute: '/tcs',
    group: 'S1 본문 보기',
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
    path: `/tools/${tool.id}/edit?project=${project.key}`,
    heading: `${tool.name} 편집`,
    detailPath: `/projects/${project.id}/tools/${tool.id}`,
    putPath: `/projects/${project.id}/tools/${tool.id}`,
    listRoute: '/tools',
    group: '사용법 보기',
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
      http.put(endpoint(field.putPath), async ({ request }) => {
        saved = await request.json()
        return HttpResponse.json({ ...detail, revision: 2 })
      }),
    )
    const { queryClient, input, router } = show(field.path)
    await waitForProjects(queryClient, user.id)
    expect(await screen.findByRole('heading', { name: field.heading, level: 1 })).toBeVisible()
    const group = screen.getByRole('group', { name: field.group })
    const editButton = within(group).getByRole('button', { name: '편집' })
    const previewButton = within(group).getByRole('button', { name: '미리 보기' })
    expect(editButton).toHaveAttribute('aria-pressed', 'true')
    expect(previewButton).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByLabelText(field.label)).toHaveValue(content)

    await input.click(previewButton)
    const region = screen.getByRole('region', { name: field.region })
    expect(within(region).getByRole('heading', { name: `${field.fieldName} 제목` })).toBeVisible()
    expect(within(region).getByRole('listitem')).toHaveTextContent(`${field.fieldName} 목록`)
    expect(region.querySelector('script, img, strong')).toBeNull()
    expect(region).not.toHaveTextContent('alert(')
    expect(screen.getByText(field.label, { selector: 'label' })).toBeVisible()
    expect(screen.queryByLabelText(field.label)).not.toBeInTheDocument()
    expect(previewButton).toHaveFocus()
    expect(previewButton).toHaveAttribute('aria-pressed', 'true')
    expect(editButton).toHaveAttribute('aria-pressed', 'false')

    await input.click(editButton)
    expect(editButton).toHaveFocus()
    expect(screen.getByLabelText(field.label)).toHaveValue(content)

    await input.click(previewButton)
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
  const group = screen.getByRole('group', { name: '사용법 보기' })
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  const region = screen.getByRole('region', { name: '사용법 미리 보기' })
  expect(region).toHaveTextContent('내용이 없습니다.')
  expect(screen.queryByLabelText('사용법')).not.toBeInTheDocument()
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByText('사용법을 입력하세요')).toBeVisible()
  const bodyInput = screen.getByLabelText('사용법')
  expect(bodyInput).toHaveFocus()
  expect(bodyInput).toHaveValue('')
  expect(bodyInput).toHaveAttribute('aria-describedby', 'tool-body-error')
  expect(screen.queryByRole('region', { name: '사용법 미리 보기' })).not.toBeInTheDocument()
  expect(requests).toBe(0)
})

test('개요를 접었다 펴도 미리 보기 상태를 유지한다', async () => {
  server.use(http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)))
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const group = screen.getByRole('group', { name: '개요 보기' })
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  expect(screen.getByRole('region', { name: '개요 미리 보기' })).toBeVisible()
  const toggle = screen.getByRole('button', { name: '개요 (선택)' })
  await input.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('region', { name: '개요 미리 보기' })).not.toBeInTheDocument()
  await input.click(toggle)
  expect(screen.getByRole('region', { name: '개요 미리 보기' })).toBeVisible()
})

test('다른 단계를 고르면 본문은 편집으로 시작하고 순서만 바꾸면 보던 상태를 유지한다', async () => {
  const twoSteps: CaseDetail = {
    ...caseOutput,
    steps: [
      { stepNo: 1, title: '첫 단계', bodyMarkdown: '첫 본문' },
      { stepNo: 2, title: '둘째 단계', bodyMarkdown: '둘째 본문' },
    ],
  }
  server.use(http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(twoSteps)))
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  await input.click(
    within(screen.getByRole('group', { name: 'S1 본문 보기' })).getByRole('button', { name: '미리 보기' }),
  )
  expect(screen.getByRole('region', { name: 'S1 본문 미리 보기' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: 'S1 아래로' }))
  const movedGroup = screen.getByRole('group', { name: 'S2 본문 보기' })
  expect(within(movedGroup).getByRole('button', { name: '미리 보기' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('region', { name: 'S2 본문 미리 보기' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '둘째 단계' }))
  const otherGroup = screen.getByRole('group', { name: 'S1 본문 보기' })
  expect(within(otherGroup).getByRole('button', { name: '편집' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.queryByRole('region', { name: /미리 보기$/ })).not.toBeInTheDocument()
  expect(screen.getByLabelText('S1 본문')).toHaveValue('둘째 본문')
})

test('저장 요청 중에도 미리 보기와 편집을 전환한다', async () => {
  const held = holdResponse()
  let requests = 0
  let saved: unknown
  server.use(
    http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)),
    http.put(endpoint(`/projects/${project.id}/test-cases/${item.id}`), async ({ request }) => {
      requests += 1
      saved = await request.json()
      await held.pending
      return HttpResponse.json({ ...caseOutput, revision: 2 })
    }),
  )
  const { queryClient, input, router } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })
  const group = screen.getByRole('group', { name: '개요 보기' })
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  expect(screen.getByRole('region', { name: '개요 미리 보기' })).toBeVisible()
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  await input.click(save)
  await waitFor(() => expect(requests).toBe(1))
  await input.click(within(group).getByRole('button', { name: '편집' }))
  const outline = screen.getByLabelText('개요')
  expect(outline).toHaveValue('개요 내용')
  expect(outline).toHaveAttribute('readonly')
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  expect(screen.getByRole('region', { name: '개요 미리 보기' })).toBeVisible()
  held.release()
  await waitFor(() => expect(saved).toBeDefined())
  expect(saved).toMatchObject({ outlineMarkdown: '개요 내용' })
  await waitFor(() => expect(router.state.location.pathname).toBe('/tcs'))
})

test('미리 보기의 일반 링크는 새 탭으로 열고 # 링크와 각주는 화면 안에서 이동한다', async () => {
  const body = '[문서](https://example.org/doc) [개요](#overview) [^1]\n\n[^1]: 설명'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), () =>
      HttpResponse.json(asToolDetail({ ...tool, bodyMarkdown: body })),
    ),
  )
  const { queryClient, input } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  await input.click(
    within(screen.getByRole('group', { name: '사용법 보기' })).getByRole('button', { name: '미리 보기' }),
  )
  const region = screen.getByRole('region', { name: '사용법 미리 보기' })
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
  server.use(http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)))
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  const textarea = screen.getByLabelText<HTMLTextAreaElement>('개요')
  textarea.focus()
  textarea.setSelectionRange(1, 3)
  const group = screen.getByRole('group', { name: '개요 보기' })
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  expect(textarea.isConnected).toBe(true)
  expect(textarea).not.toBeVisible()
  expect(textarea.selectionStart).toBe(1)
  expect(textarea.selectionEnd).toBe(3)
  expect(screen.queryByLabelText('개요')).not.toBeInTheDocument()
  await input.click(within(group).getByRole('button', { name: '편집' }))
  expect(screen.getByLabelText('개요')).toBe(textarea)
  expect(textarea.selectionStart).toBe(1)
  expect(textarea.selectionEnd).toBe(3)
})

test('미리 보기의 주소가 빈 링크는 href 없이 그리고 # 링크는 그대로 둔다', async () => {
  const body = '[빈]() [위험](javascript:alert(1)) [해시](#overview)'
  server.use(
    http.get(endpoint(`/projects/${project.id}/tools/${tool.id}`), () =>
      HttpResponse.json(asToolDetail({ ...tool, bodyMarkdown: body })),
    ),
  )
  const { queryClient, input } = show(`/tools/${tool.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${tool.name} 편집`, level: 1 })).toBeVisible()
  await input.click(
    within(screen.getByRole('group', { name: '사용법 보기' })).getByRole('button', { name: '미리 보기' }),
  )
  const region = screen.getByRole('region', { name: '사용법 미리 보기' })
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
  server.use(http.get(endpoint(`/projects/${project.id}/test-cases/${item.id}`), () => HttpResponse.json(caseOutput)))
  const { queryClient, input } = show(`/tcs/${item.id}/edit?project=${project.key}`)
  await waitForProjects(queryClient, user.id)
  expect(await screen.findByRole('heading', { name: `${item.key} ${item.name} 편집`, level: 1 })).toBeVisible()
  await input.clear(screen.getByLabelText('제목'))
  const group = screen.getByRole('group', { name: 'S1 본문 보기' })
  await input.click(within(group).getByRole('button', { name: '미리 보기' }))
  expect(screen.getByRole('region', { name: 'S1 본문 미리 보기' })).toBeVisible()
  await input.click(screen.getByRole('button', { name: '저장' }))
  expect(await screen.findByText('S1 제목을 입력하세요.')).toBeVisible()
  await waitFor(() => expect(screen.getByLabelText('제목')).toHaveFocus())
  expect(screen.getByRole('region', { name: 'S1 본문 미리 보기' })).toBeVisible()
  expect(within(group).getByRole('button', { name: '미리 보기' })).toHaveAttribute('aria-pressed', 'true')
})
