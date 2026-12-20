import type { CaseDetail, ToolDetail, ToolListItem } from '@/api/schema.gen'
import { asToolDetail, caseOutput, item, project, tool, toolDetailOutput, user } from '@/test/catalog-page'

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
export const conflictSavedBy = 'reviewer@example.org'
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
    path: `/tcs/${item.id}/edit?project=${project.key}`,
    heading: `${item.key} ${item.name} 편집`,
    listPath: `/projects/${project.id}/test-cases`,
    putPath: `/projects/${project.id}/test-cases/${item.id}`,
    detailPath: `/projects/${project.id}/test-cases/${item.id}`,
    listRoute: '/tcs',
    latestName: conflictCase.name,
    latestListItem: { ...item, revision: 2, name: conflictCase.name },
    detailQueryKey: ['test-case', user.id, project.id, item.id],
  },
  {
    kind: 'Tool',
    path: `/tools/${tool.id}/edit?project=${project.key}`,
    heading: `${tool.name} 편집`,
    listPath: `/projects/${project.id}/tools`,
    putPath: `/projects/${project.id}/tools/${tool.id}`,
    detailPath: `/projects/${project.id}/tools/${tool.id}`,
    listRoute: '/tools',
    latestName: rev2Tool.name,
    latestListItem: rev2Tool,
    detailQueryKey: ['tool', user.id, project.id, tool.id],
  },
] as const

export function staleNotice(kind: (typeof staleTargets)[number]['kind']) {
  return kind === 'TC' ? '편집하는 동안 이 TC가 바뀌었습니다' : '편집하는 동안 이 Tool이 바뀌었습니다'
}

export function initialDetail(target: (typeof staleTargets)[number]) {
  return target.kind === 'TC' ? caseOutput : toolDetailOutput
}

export function latestDetail(target: (typeof staleTargets)[number]) {
  return target.kind === 'TC' ? conflictCase : conflictToolDetail
}

export function thirdDetail(target: (typeof staleTargets)[number]) {
  return target.kind === 'TC'
    ? { ...rev3Case, savedByEmail: 'second@example.org' }
    : { ...rev3ToolDetail, savedByEmail: 'second@example.org' }
}

export function detailItemId(target: (typeof staleTargets)[number]) {
  return target.kind === 'TC' ? item.id : tool.id
}

export function detailPagePath(target: (typeof staleTargets)[number]) {
  return target.kind === 'TC' ? `/tcs/${item.id}?project=${project.key}` : `/tools/${tool.id}?project=${project.key}`
}
