import { type QueryClient, type QueryKey, queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'

import { AccountError, isInputHeld, logout, me, settleHold, tabUser } from '@/api/accounts'
import type { CurrentUser } from '@/api/schema.gen'
import { forgetWorkload } from '@/api/workload'

const sessionKey = ['console-session'] as const

export const isSessionKey = (queryKey: QueryKey) => queryKey[0] === sessionKey[0]

type SessionData =
  // `ended`는 세션이 끝났지만 쓰던 입력을 지키려고 화면을 두고 다시 로그인하기를 기다리는 것이다.
  | { state: 'full'; user: CurrentUser; ended?: true }
  | { state: 'restricted' }
  | { state: 'anonymous' }
  | { state: 'expired' }

export function currentSessionUserId(client: QueryClient) {
  const session = client.getQueryData<SessionData>(sessionKey)
  return session?.state === 'full' && !session.ended ? session.user.id : null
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
    const user = await me(signal)
    if (!signal.aborted) settleHold(user.id)
    return { state: 'full', user }
  } catch (error) {
    if (error instanceof AccountError) {
      if (error.code === 'SESSION_EXPIRED') {
        if (signal.aborted) throw error
        if (isInputHeld() && previous?.state === 'full') return { ...previous, ended: true }
        clearAccountCaches(client)
        return { state: previous?.state === 'restricted' || previous?.state === 'expired' ? 'expired' : 'anonymous' }
      }
      if (error.code === 'PASSWORD_CHANGE_REQUIRED') {
        if (!signal.aborted) settleHold(null)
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
  /** 세션을 바로 다시 읽는다. 읽지 못하면 던진다. */
  async function readNow() {
    // 먼저 보낸 조회에는 시간 제한이 없어 그 답을 기다리지 않는다.
    await client.cancelQueries({ queryKey: sessionQuery.queryKey })
    await client.fetchQuery({
      ...sessionQuery,
      queryFn: ({ signal }) =>
        readSession({ signal: AbortSignal.any([signal, AbortSignal.timeout(confirmTimeout)]), client }),
      staleTime: 0,
    })
  }
  async function refresh() {
    if (isInputHeld()) {
      await client.cancelQueries({ queryKey: sessionQuery.queryKey })
      client.setQueryData<SessionData>(sessionKey, (current) =>
        current?.state === 'full' ? { ...current, ended: true } : current,
      )
      // 다른 탭에서 이미 로그인했을 수 있다. 읽지 못하면 화면을 덮은 채 로그인을 기다린다.
      await readNow().catch(() => undefined)
      return
    }
    await client.cancelQueries()
    clearAccountCaches(client)
    await client.resetQueries({ queryKey: sessionQuery.queryKey })
  }
  async function reload() {
    await client.invalidateQueries({ queryKey: sessionQuery.queryKey })
  }
  /** 지금 계정의 ID를 다시 확인한다. `reload`와 달리 읽지 못하면 던진다. */
  async function confirmUserId() {
    if (isInputHeld()) return null
    await readNow()
    return currentSessionUserId(client)
  }
  async function end(state: 'anonymous' | 'expired') {
    const cancelled = client.cancelQueries()
    clearAccountCaches(client)
    await cancelled
    client.setQueryData<SessionData>(sessionKey, { state })
  }
  const expire = () => end('expired')
  /** 덮은 화면에서 다시 로그인한 뒤 부른다. 쓰던 계정의 세션을 읽어야 이어 쓴다. */
  async function resume(userId: string) {
    if (tabUser() !== userId) {
      settleHold(null)
      return refresh()
    }
    await readNow()
    if (isInputHeld()) throw new AccountError('SESSION_EXPIRED', 0, 401)
  }
  /** 쓰던 입력을 버리고 로그인 화면을 연다. */
  async function discard() {
    settleHold(null)
    await end('anonymous')
  }
  async function signOut() {
    await logout()
    await refresh()
  }
  return { query: session, refresh, reload, confirmUserId, expire, resume, discard, signOut }
}
