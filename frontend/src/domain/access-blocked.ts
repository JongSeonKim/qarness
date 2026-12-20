import { type QueryKey, useQueryClient } from '@tanstack/react-query'
import { useCallback, useSyncExternalStore } from 'react'

import { isAccessBlockedQuery } from '@/api/access-blocked'
import { isAccessDenied } from '@/api/accounts'

interface AccessQuery {
  error: unknown
}

export function useAccessBlocked(queryKey: QueryKey, query: AccessQuery) {
  const client = useQueryClient()
  const denied = isAccessDenied(query.error)
  const subscribe = useCallback(
    (onStoreChange: () => void) => client.getQueryCache().subscribe(onStoreChange),
    [client],
  )
  const getSnapshot = useCallback(() => isAccessBlockedQuery(client, queryKey), [client, queryKey])
  const recorded = useSyncExternalStore(subscribe, getSnapshot)
  return { denied, blocked: denied || recorded }
}
