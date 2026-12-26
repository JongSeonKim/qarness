import { InboxIcon } from 'lucide-react'
import { createContext } from 'react'

import { AccountError } from '@/api/accounts'

const refusal = {
  icon: InboxIcon,
  description: '접근이 필요하면 관리자에게 문의하세요.',
  role: 'alert',
} as const

export const catalogRefusals = {
  FORBIDDEN: { ...refusal, title: '접근 권한이 없습니다.' },
  NOT_FOUND: { ...refusal, title: '프로젝트 또는 항목을 찾을 수 없습니다.', bordered: false },
}

export function catalogRefusalCode(error: unknown) {
  if (!(error instanceof AccountError)) return null
  return error.code === 'FORBIDDEN' || error.code === 'NOT_FOUND' ? error.code : null
}

export function isCatalogAccessDenied(error: unknown) {
  return catalogRefusalCode(error) !== null
}

export function isMissingCatalogItem(error: unknown, revision?: number) {
  if (!(error instanceof AccountError)) return false
  return error.status === 422 || (error.status === 404 && revision === undefined)
}

// 폼이 상세 밖의 조회에서 받은 거절은 상세를 다시 읽지 못해도 권한 안내로 남긴다.
export const ReportRefusalContext = createContext<((error: unknown) => void) | null>(null)
