import { type QueryKey, useQueryClient } from '@tanstack/react-query'

import { AccountError } from '@/api/accounts'

const deniedCodes = new Set(['FORBIDDEN', 'NOT_FOUND', 'SESSION_EXPIRED', 'PASSWORD_CHANGE_REQUIRED'])

export function isAccessDenied(error: unknown) {
  return error instanceof AccountError && deniedCodes.has(error.code)
}

interface AccessQuery {
  error: unknown
  isSuccess: boolean
}

// 거절을 본 조회는 성공하기 전까지 화면을 다시 열어도 내용을 드러내지 않는다.
const deniedQueries = new WeakSet<object>()

export function useAccessBlocked(queryKey: QueryKey, query: AccessQuery) {
  const client = useQueryClient()
  const instance = client.getQueryCache().find({ queryKey, exact: true })
  const denied = isAccessDenied(query.error)
  if (instance) {
    if (denied) deniedQueries.add(instance)
    else if (query.isSuccess) deniedQueries.delete(instance)
  }
  const blocked = denied || (instance !== undefined && deniedQueries.has(instance) && !query.isSuccess)
  return { denied, blocked }
}
