import type { LucideIcon } from 'lucide-react'
import { InboxIcon, TriangleAlert } from 'lucide-react'

import { AccountError } from '@/api/accounts'

export interface Refusal {
  icon: LucideIcon
  title: string
  description?: string
}

export function isCatalogAccessDenied(error: unknown) {
  return error instanceof AccountError && (error.code === 'FORBIDDEN' || error.code === 'NOT_FOUND')
}

export function refusalNotice(error: unknown): Refusal | null {
  if (!(error instanceof AccountError)) return null
  switch (error.code) {
    case 'FORBIDDEN':
      return {
        icon: InboxIcon,
        title: '접근 권한이 없습니다.',
        description: '접근이 필요하면 관리자에게 문의하세요.',
      }
    case 'NOT_FOUND':
      return {
        icon: InboxIcon,
        title: '프로젝트 또는 항목을 찾을 수 없습니다.',
        description: '접근이 필요하면 관리자에게 문의하세요.',
      }
    case 'SESSION_EXPIRED':
      return { icon: TriangleAlert, title: '로그인 세션이 만료되었습니다.' }
  }
  return null
}
