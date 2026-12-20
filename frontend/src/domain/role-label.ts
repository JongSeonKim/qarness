import type { User } from '@/api/schema.gen'

export function roleLabel(role: User['role']) {
  return role === 'admin' ? '관리자' : '사용자'
}
