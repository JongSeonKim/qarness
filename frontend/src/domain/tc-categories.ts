import { useQuery } from '@tanstack/react-query'

import { tcCategories } from '@/api/catalog'

import { useAccessBlocked } from './access-blocked'

/** 접근이 거절된 뒤에는 권한을 다시 확인할 때까지 이전에 읽은 분류를 내놓지 않는다. */
export function useTcCategories(userId: string, projectId: string, enabled = true) {
  const options = tcCategories(userId, projectId)
  const query = useQuery({ ...options, enabled, retry: false })
  const { blocked } = useAccessBlocked(options.queryKey, query)
  // 결과를 통째로 펼치면 쓰지 않는 상태가 바뀔 때도 다시 그리므로 쓰는 것만 내놓는다.
  const { error, isError, isSuccess, isFetching, isFetchedAfterMount, refetch } = query
  return {
    blocked,
    data: blocked ? undefined : query.data,
    error,
    isError,
    isSuccess,
    isFetching,
    isFetchedAfterMount,
    refetch,
  }
}
