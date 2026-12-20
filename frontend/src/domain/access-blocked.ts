import { type QueryKey, useQueryClient } from '@tanstack/react-query'

import { isAccessBlockedQuery } from '@/api/access-blocked'
import { isAccessDenied } from '@/api/accounts'

interface AccessQuery {
  error: unknown
}

export function useAccessBlocked(queryKey: QueryKey, query: AccessQuery) {
  const client = useQueryClient()
  const denied = isAccessDenied(query.error)
  const blocked = denied || isAccessBlockedQuery(client, queryKey)
  return { denied, blocked }
}
