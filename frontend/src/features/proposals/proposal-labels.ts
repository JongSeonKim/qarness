import { AccountError } from '@/api/accounts'
import type { ProposalSummary } from '@/api/schema.gen'

export const stateLabels = { pending: '대기', approved: '승인', rejected: '거절' } as const
export const stateBadgeVariants = { pending: null, approved: 'success', rejected: 'neutral' } as const
export const entityLabels = { tc: 'TC', tool: 'Tool' } as const
export const submitterLabels = { author_agent: '작성 Agent', review_agent: '검토 Agent' } as const

export function proposalError(error: unknown) {
  const code = error instanceof AccountError ? error.code : null
  switch (code) {
    case 'ALREADY_DECIDED':
      return '이미 결정된 제안입니다. 최신 결과를 확인하세요.'
    case 'STALE_REVISION':
      return '기준 리비전이 바뀌었습니다. 현재 내용과 비교한 뒤 새 제안을 제출하세요.'
    case 'REQUEST_CHANGED':
      return '이전 요청과 내용이 다릅니다. 현재 결정을 확인하세요.'
    case 'CATEGORY_DELETED':
      return '삭제된 분류가 있어 승인할 수 없습니다.'
    case 'TOOL_NAME_TAKEN':
      return '이 프로젝트에 같은 이름의 Tool 정의가 있습니다.'
    case 'NOT_FOUND':
      return '제안을 찾을 수 없습니다.'
    case 'FORBIDDEN':
      return '이 제안을 처리할 권한이 없습니다.'
    case 'SESSION_EXPIRED':
      return '로그인 세션이 만료되었습니다.'
    case 'INVALID_PAYLOAD':
      return '입력한 값을 확인하세요.'
    default:
      return '요청을 완료하지 못했습니다. 다시 시도하세요.'
  }
}

type TargetItem = Pick<
  ProposalSummary,
  'entity' | 'operation' | 'state' | 'name' | 'targetId' | 'targetKey' | 'applied'
>

function firstNonEmpty(...values: (string | null | undefined)[]) {
  return values.find(Boolean) ?? ''
}

export function proposalTargetKey(item: TargetItem) {
  return item.operation === 'create'
    ? firstNonEmpty(item.applied?.key, item.name)
    : firstNonEmpty(item.targetKey, item.applied?.key, item.name)
}

export function proposalTargetText(item: TargetItem) {
  const entity = entityLabels[item.entity]
  if (item.operation === 'create' && item.state !== 'approved') return `새 ${entity} · ${item.name}`
  const key = proposalTargetKey(item)
  return key === item.name ? `${entity} · ${key}` : `${entity} · ${key} · ${item.name}`
}

export function proposalTargetId(item: TargetItem) {
  if (item.operation === 'create') return item.state === 'approved' ? (item.applied?.id ?? null) : null
  return item.targetId ?? item.applied?.id ?? null
}

export function objectParticle(name: string) {
  const last = Array.from(name.trim()).at(-1)
  if (!last) return '을'
  const code = last.codePointAt(0) ?? 0
  if (code < 0xac00 || code > 0xd7a3) return '을'
  return (code - 0xac00) % 28 === 0 ? '를' : '을'
}
