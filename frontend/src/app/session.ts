import { type QueryClient, queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'

import { AccountError, logout, me } from '@/api/accounts'
import type { CurrentUser } from '@/api/schema.gen'

const sessionKey = ['console-session'] as const

type SessionData =
  { state: 'full'; user: CurrentUser } | { state: 'restricted' } | { state: 'anonymous' } | { state: 'expired' }

export function currentSessionUserId(client: QueryClient) {
  const session = client.getQueryData<SessionData>(sessionKey)
  return session?.state === 'full' ? session.user.id : null
}

function clearSessionData(client: QueryClient) {
  // Keep the active identity observer; its data is replaced by the caller.
  client.removeQueries({
    predicate: (query) => query.queryKey[0] !== sessionKey[0] && query.queryKey[0] !== 'public-help',
  })
  client.getMutationCache().clear()
}

const sessionQuery = queryOptions<SessionData>({
  queryKey: sessionKey,
  queryFn: async ({ signal, client }) => {
    const previous = client.getQueryData<SessionData>(sessionKey)
    try {
      return { state: 'full', user: await me(signal) }
    } catch (error) {
      if (error instanceof AccountError) {
        if (error.code === 'SESSION_EXPIRED') {
          if (signal.aborted) throw error
          clearSessionData(client)
          return {
            state: previous?.state === 'restricted' || previous?.state === 'expired' ? 'expired' : 'anonymous',
          }
        }
        if (error.code === 'PASSWORD_CHANGE_REQUIRED') {
          return { state: previous?.state === 'expired' ? 'expired' : 'restricted' }
        }
      }
      throw error
    }
  },
  retry: false,
})

export function useSession(enabled = true) {
  const client = useQueryClient()
  const session = useQuery({ ...sessionQuery, enabled })
  async function refresh() {
    await client.cancelQueries()
    clearSessionData(client)
    await client.resetQueries({ queryKey: sessionQuery.queryKey })
  }
  async function reload() {
    await client.invalidateQueries({ queryKey: sessionQuery.queryKey })
  }
  async function expire() {
    const cancelled = client.cancelQueries()
    clearSessionData(client)
    await cancelled
    client.setQueryData<SessionData>(sessionKey, { state: 'expired' })
  }
  async function signOut() {
    await logout()
    await refresh()
  }
  return { query: session, refresh, reload, expire, signOut }
}
