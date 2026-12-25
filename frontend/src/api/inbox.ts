// 받은 일의 목록과 본인 상태의 변경이다. 사이드바의 건수와 화면의 탭은 같은 조회를 읽는다.
import { type QueryClient, queryOptions } from '@tanstack/react-query'

import { withAccessBlocked } from './access-blocked'
import { AccountError, consoleRequest, isAccessDenied } from './accounts'
import type { InboxChange, InboxItem, InboxView, ListedTab } from './schema.gen'

const writeTimeout = 10_000

export const inboxKey = (user: string, project: string) => ['inbox', user, project] as const

/** 첫 쪽의 건수와 위치에 읽은 쪽의 항목을 이어 붙인 것이다. */
export interface InboxList extends InboxView {
  /** 보일 쪽 수다. 읽을 때는 첫 쪽부터 이만큼 읽고, 「더 보기」가 하나 늘린다. */
  pages: number
  /** `items`에 담은 쪽 수다. */
  read: number
  /** 「더 보기」로 읽지 못했다. */
  failed?: boolean
}

function request(project: string, tab: ListedTab, pageAfter: string | null, signal: AbortSignal) {
  const search = new URLSearchParams({ tab })
  if (pageAfter) search.set('pageAfter', pageAfter)
  return consoleRequest<InboxView>(
    `/projects/${encodeURIComponent(project)}/inbox?${search.toString()}`,
    'GET',
    undefined,
    signal,
  )
}

/** 첫 쪽부터 보일 데까지 읽는다. 중간에 페이지 키가 거절되면 첫 쪽부터 한 번 다시 읽는다. */
async function readList(
  project: string,
  tab: ListedTab,
  signal: AbortSignal,
  held: () => InboxList | undefined,
): Promise<InboxList> {
  for (let attempt = 1; ; attempt += 1) {
    const first = await request(project, tab, null, signal)
    const applied = held()
    // 이미 적용한 값보다 앞서 읽은 답은 버린다.
    if (applied && (first.projectSeq < applied.projectSeq || first.selfSeq < applied.selfSeq)) {
      return { ...applied, pages: applied.read }
    }
    const items = [...first.items]
    let { nextPage } = first
    let read = 1
    try {
      // 읽는 동안 「더 보기」를 누르면 그 쪽까지 이어 읽는다.
      while (nextPage && read < (held()?.pages ?? 1)) {
        const page = await request(project, tab, nextPage, signal)
        items.push(...page.items)
        nextPage = page.nextPage
        read += 1
      }
      return { ...first, items, nextPage, pages: read, read }
    } catch (error) {
      if (attempt > 1 || !(error instanceof AccountError && error.status === 422)) throw error
    }
  }
}

export function inboxList(user: string, project: string, tab: ListedTab) {
  return queryOptions<InboxList>({
    queryKey: [...inboxKey(user, project), tab],
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: withAccessBlocked(async ({ client, queryKey, signal }) => {
      const held = () => client.getQueryData<InboxList>(queryKey)
      try {
        return await readList(project, tab, signal, held)
      } catch (error) {
        if (signal.aborted) throw error
        if (isAccessDenied(error)) {
          client.removeQueries({ queryKey: inboxKey(user, project), type: 'inactive' })
          throw error
        }
        const list = held()
        // 「더 보기」로 읽다 실패하면 받은 행과 앞의 쪽 수를 그대로 둔다.
        if (list && list.pages > list.read) return { ...list, pages: list.read, failed: true }
        throw error
      }
    }),
  })
}

/** 보일 쪽을 하나 늘려 읽고, 새로 나온 첫 항목의 ID를 돌려준다. */
export async function showMoreInbox(client: QueryClient, user: string, project: string, tab: ListedTab) {
  const { queryKey } = inboxList(user, project, tab)
  const before = client.getQueryData(queryKey)
  if (!before?.nextPage) return undefined
  let list = before
  // 이미 돌던 읽기에 얹히면 늘린 쪽까지 읽지 않을 수 있어 한 번 더 읽는다.
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const updatedAt = client.getQueryState(queryKey)?.dataUpdatedAt
    client.setQueryData(queryKey, { ...list, pages: before.read + 1, failed: false }, { updatedAt })
    await client.refetchQueries({ queryKey, exact: true }, { cancelRefetch: false })
    list = client.getQueryData(queryKey) ?? before
    if (list.read > before.read || list.failed || !list.nextPage) break
  }
  const known = new Set(before.items.map((item) => item.itemId))
  const last = before.items.at(-1)
  // 그사이 앞에 온 새 항목은 「더 보기」로 나온 것이 아니다.
  // 소수초가 없는 시각도 있어 문자열이 아니라 시각으로 비교한다.
  const bound = last ? Date.parse(last.updatedAt) : Infinity
  return list.items.find((item) => !known.has(item.itemId) && Date.parse(item.updatedAt) <= bound)?.itemId
}

/** 본인 상태 하나를 바꾼다. 그사이 해결된 항목이면 바꾸지 않고 `resolved`를 담아 답한다. */
export function changeInbox(project: string, item: string, body: InboxChange) {
  return consoleRequest<InboxItem>(
    `/projects/${encodeURIComponent(project)}/inbox/${encodeURIComponent(item)}`,
    'PATCH',
    body,
    AbortSignal.timeout(writeTimeout),
  )
}
