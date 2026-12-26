import { keepPreviousData, useQuery } from '@tanstack/react-query'

import { inboxList } from '@/api/inbox'
import type { ListedTab } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { useEnvironment } from '@/domain/environment-context'

/** 받은 일 화면과 사이드바가 같은 조회를 읽어, 두 곳의 건수가 어긋나지 않는다. */
export function useInbox(user: string, project: string, view: ListedTab) {
  const config = inboxList(user, project, view)
  const query = useQuery({ ...config, placeholderData: keepPreviousData })
  const { blocked, refusal } = useAccessBlocked(config.queryKey, query)
  const { disconnected } = useEnvironment()
  const data = blocked ? undefined : query.data
  return {
    query,
    blocked,
    refusal,
    list: query.isPlaceholderData ? undefined : data,
    counts: data && (!query.isError || disconnected) ? data.inbox : undefined,
  }
}
