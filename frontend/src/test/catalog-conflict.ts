import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect } from 'vitest'

import type { CaseDetail, ContractError, ToolDetail, ToolListItem } from '@/api/schema.gen'
import {
  asToolDetail,
  caseEditor,
  caseOutput,
  endpoint,
  item,
  openEditor,
  project,
  setupCatalogServer,
  tool,
  toolDetailOutput,
  toolEditor,
  user,
} from '@/test/catalog-page'
import { holdResponse } from '@/test/hold-response'

export const rev2Tool: ToolListItem = {
  ...tool,
  revision: 2,
  name: '브라우저 2',
  purpose: '새 용도',
  requiresBrowserSession: true,
  bodyMarkdown: '새 방법',
}
export const rev2ToolDetail: ToolDetail = asToolDetail(rev2Tool)
export const rev2Case: CaseDetail = {
  ...caseOutput,
  revision: 2,
  name: '리비전 2 검사',
  outlineMarkdown: '새 개요',
  steps: [{ stepNo: 1, title: '새 단계', bodyMarkdown: '새 단계 내용' }],
}
const conflictSavedBy = 'reviewer@example.org'
export const conflictMessage = `${conflictSavedBy} 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.`
export const secondConflictMessage =
  'second@example.org 님이 12. 15. 14:20에 먼저 저장했습니다. 입력한 내용은 그대로 남아 있습니다.'
const conflictSavedAt = new Date(new Date().getFullYear(), 11, 15, 14, 20).toISOString()
export const conflictCase: CaseDetail = { ...rev2Case, savedByEmail: conflictSavedBy, savedAt: conflictSavedAt }
export const conflictToolDetail: ToolDetail = {
  ...rev2ToolDetail,
  savedByEmail: conflictSavedBy,
  savedAt: conflictSavedAt,
}
export const rev3Case: CaseDetail = { ...conflictCase, revision: 3, name: '리비전 3 검사' }
export const rev3ToolDetail: ToolDetail = { ...conflictToolDetail, revision: 3, name: '브라우저 3' }
export const staleTargets = [
  {
    kind: 'TC',
    ...caseEditor,
    latestName: conflictCase.name,
    latestListItem: { ...item, revision: 2, name: conflictCase.name },
    detailQueryKey: ['test-case', user.id, project.id, item.id],
  },
  {
    kind: 'Tool',
    ...toolEditor,
    latestName: rev2Tool.name,
    latestListItem: rev2Tool,
    detailQueryKey: ['tool', user.id, project.id, tool.id],
  },
] as const

export function staleNotice(kind: ConflictTarget['kind']) {
  return kind === 'TC' ? '편집하는 동안 이 TC가 바뀌었습니다' : '편집하는 동안 이 Tool이 바뀌었습니다'
}

export function initialDetail(target: ConflictTarget) {
  return target.kind === 'TC' ? caseOutput : toolDetailOutput
}

export function latestDetail(target: ConflictTarget) {
  return target.kind === 'TC' ? conflictCase : conflictToolDetail
}

export function thirdDetail(target: ConflictTarget) {
  return target.kind === 'TC'
    ? { ...rev3Case, savedByEmail: 'second@example.org' }
    : { ...rev3ToolDetail, savedByEmail: 'second@example.org' }
}

export function detailItemId(target: ConflictTarget) {
  return target.kind === 'TC' ? item.id : tool.id
}

export function detailPagePath(target: ConflictTarget) {
  return target.kind === 'TC' ? `/tcs/${item.id}?project=${project.key}` : `/tools/${tool.id}?project=${project.key}`
}

type ConflictTarget = (typeof staleTargets)[number]

export function staleRevision() {
  return HttpResponse.json<ContractError>(
    { code: 'STALE_REVISION', reason: 'Stale revision', retryable: false },
    { status: 409 },
  )
}

export async function editName(target: ConflictTarget) {
  const page = await openEditor(target)
  expect(page.heading).toBeVisible()
  const name = screen.getByLabelText('이름')
  await page.input.clear(name)
  await page.input.type(name, '변경한 이름')
  const save = screen.getByRole('button', { name: '저장' })
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'))
  return { ...page, name, save }
}

export async function holdLatestAfterConflict(server: ReturnType<typeof setupCatalogServer>, target: ConflictTarget) {
  let phase: 'initial' | 'current' = 'initial'
  const savedBodies: { expectedRevision: number }[] = []
  const readStarted = holdResponse()
  const readHeld = holdResponse()
  server.use(
    http.get(endpoint(target.detailPath), async () => {
      if (phase === 'initial') return HttpResponse.json(initialDetail(target))
      readStarted.release()
      await readHeld.pending
      return HttpResponse.json(latestDetail(target))
    }),
    http.put(endpoint(target.detailPath), async ({ request }) => {
      savedBodies.push((await request.json()) as { expectedRevision: number })
      if (savedBodies.length === 1) {
        return staleRevision()
      }
      return HttpResponse.json(latestDetail(target))
    }),
  )
  const { input, router, name, save } = await editName(target)

  phase = 'current'
  await input.click(save)
  const alert = await screen.findByRole('alert')
  await readStarted.pending
  const overwrite = within(alert).getByRole('button', { name: '내 수정으로 덮어쓰기' })
  return { input, router, name, alert, overwrite, savedBodies, readHeld }
}
