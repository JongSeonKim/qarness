import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useSyncExternalStore } from 'react'

import { inboxList } from '@/api/inbox'
import type { ListedTab } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { useEnvironment } from '@/domain/environment-context'
import { useLive } from '@/domain/live-context'

/** 받은 일 화면과 사이드바가 같은 조회를 읽어, 두 곳의 건수가 어긋나지 않는다. */
export function useInbox(user: string, project: string, view: ListedTab) {
  const config = inboxList(user, project, view)
  const live = useLive()
  const { ready } = useSyncExternalStore(live.subscribe, live.state)
  // 탭을 옮겨 읽는 동안에도 건수는 앞 탭의 값을 둔다.
  const query = useQuery({ ...config, enabled: ready, placeholderData: keepPreviousData })
  const { blocked, refusal } = useAccessBlocked(config.queryKey, query)
  const { disconnected } = useEnvironment()
  const data = blocked ? undefined : query.data
  return {
    query,
    blocked,
    refusal,
    list: query.isPlaceholderData ? undefined : data,
    // 읽지 못했으면 0이 아니라 비운다. 연결이 끊긴 동안에는 마지막으로 확인한 값을 둔다.
    counts: data && (!query.isError || disconnected) ? data.inbox : undefined,
  }
}
