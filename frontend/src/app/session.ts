import { type QueryClient, queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'

import { AccountError, me } from '@/api/accounts'

const sessionKey = ['console-session'] as const

function clearSessionData(client: QueryClient) {
  // Keep the active identity observer; its data is replaced by the caller.
  client.removeQueries({ predicate: (query) => query.queryKey[0] !== sessionKey[0] })
  client.getMutationCache().clear()
}

const sessionQuery = queryOptions({
  queryKey: sessionKey,
  queryFn: async ({ signal, client }) => {
    try {
      return { state: 'full' as const, user: await me(signal) }
    } catch (error) {
      if (error instanceof AccountError) {
        if (error.code === 'SESSION_EXPIRED') {
          if (signal.aborted) throw error
          clearSessionData(client)
          return { state: 'anonymous' as const }
        }
        if (error.code === 'PASSWORD_CHANGE_REQUIRED') return { state: 'restricted' as const }
      }
      throw error
    }
  },
  retry: false,
})

export function useSession() {
  const client = useQueryClient()
  const session = useQuery(sessionQuery)
  async function refresh() {
    await client.cancelQueries()
    clearSessionData(client)
    await client.resetQueries({ queryKey: sessionQuery.queryKey })
  }
  return { query: session, refresh }
}
