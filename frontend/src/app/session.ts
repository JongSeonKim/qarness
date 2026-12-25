import { type QueryClient, queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'

import { AccountError, logout, me } from '@/api/accounts'
import type { CurrentUser } from '@/api/schema.gen'
import { forgetWorkload } from '@/api/workload'

const sessionKey = ['console-session'] as const

type SessionData =
  { state: 'full'; user: CurrentUser } | { state: 'restricted' } | { state: 'anonymous' } | { state: 'expired' }

export function currentSessionUserId(client: QueryClient) {
  const session = client.getQueryData<SessionData>(sessionKey)
  return session?.state === 'full' ? session.user.id : null
}

export function clearAccountCaches(client: QueryClient) {
  // 호출한 쪽에서 세션 값을 교체하므로 구독 중인 세션 조회는 남겨 둔다.
  client.removeQueries({
    predicate: (query) => query.queryKey[0] !== sessionKey[0] && query.queryKey[0] !== 'public-help',
  })
  client.getMutationCache().clear()
  forgetWorkload(client)
}

/** 쓰기를 거절당한 뒤의 확인은 이 시간 안에 답이 없으면 서버에 닿지 않는 것으로 본다. */
const confirmTimeout = 10_000

async function readSession({ signal, client }: { signal: AbortSignal; client: QueryClient }): Promise<SessionData> {
  const previous = client.getQueryData<SessionData>(sessionKey)
  try {
    return { state: 'full', user: await me(signal) }
  } catch (error) {
    if (error instanceof AccountError) {
      if (error.code === 'SESSION_EXPIRED') {
        if (signal.aborted) throw error
        clearAccountCaches(client)
        return { state: previous?.state === 'restricted' || previous?.state === 'expired' ? 'expired' : 'anonymous' }
      }
      if (error.code === 'PASSWORD_CHANGE_REQUIRED') {
        return { state: previous?.state === 'expired' ? 'expired' : 'restricted' }
      }
    }
    throw error
  }
}

const sessionQuery = queryOptions<SessionData>({ queryKey: sessionKey, queryFn: readSession, retry: false })

export function useSession(enabled = true) {
  const client = useQueryClient()
  const session = useQuery({ ...sessionQuery, enabled })
  async function refresh() {
    await client.cancelQueries()
    clearAccountCaches(client)
    await client.resetQueries({ queryKey: sessionQuery.queryKey })
  }
  async function reload() {
    await client.invalidateQueries({ queryKey: sessionQuery.queryKey })
  }
  /** 지금 계정의 ID를 다시 확인한다. `reload`와 달리 읽지 못하면 던진다. */
  async function confirmUserId() {
    // 먼저 보낸 조회에는 시간 제한이 없어 그 답을 기다리지 않는다.
    await client.cancelQueries({ queryKey: sessionQuery.queryKey })
    await client.fetchQuery({
      ...sessionQuery,
      queryFn: ({ signal }) =>
        readSession({ signal: AbortSignal.any([signal, AbortSignal.timeout(confirmTimeout)]), client }),
      staleTime: 0,
    })
    return currentSessionUserId(client)
  }
  async function expire() {
    const cancelled = client.cancelQueries()
    clearAccountCaches(client)
    await cancelled
    client.setQueryData<SessionData>(sessionKey, { state: 'expired' })
  }
  async function signOut() {
    await logout()
    await refresh()
  }
  return { query: session, refresh, reload, confirmUserId, expire, signOut }
}
