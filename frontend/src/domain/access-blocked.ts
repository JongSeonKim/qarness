import { notifyManager, type QueryKey, useQueryClient } from '@tanstack/react-query'
import { useCallback, useSyncExternalStore } from 'react'

import { blockedQueryError, isRefusedOutside } from '@/api/access-blocked'
import { isAccessDenied } from '@/api/accounts'

interface AccessQuery {
  error: unknown
}

export function useAccessBlocked(queryKey: QueryKey, query: AccessQuery) {
  const client = useQueryClient()
  const denied = isAccessDenied(query.error)
  const subscribe = useCallback(
    // 캐시는 다른 컴포넌트가 그리며 조회를 만들 때도 바로 알리므로, 조회 결과의 알림과 함께 미뤄 받는다.
    (onStoreChange: () => void) => client.getQueryCache().subscribe(notifyManager.batchCalls(onStoreChange)),
    [client],
  )
  const getSnapshot = useCallback(() => blockedQueryError(client, queryKey), [client, queryKey])
  const recorded = useSyncExternalStore(subscribe, getSnapshot)
  const getRefused = useCallback(() => isRefusedOutside(client, queryKey), [client, queryKey])
  const refused = useSyncExternalStore(subscribe, getRefused)
  // 거절 안내는 `refusal`로 고른다. 다시 읽는 중이거나 다른 까닭으로 실패하면 `query.error`는 거절이 아니다.
  return { denied, blocked: denied || recorded !== undefined, refusal: denied ? query.error : recorded, refused }
}
