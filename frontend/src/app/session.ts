import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'

import { AccountError, me } from '@/api/accounts'

const sessionQuery = queryOptions({
  queryKey: ['console-session'],
  queryFn: async ({ signal }) => {
    try {
      return { state: 'full' as const, user: await me(signal) }
    } catch (error) {
      if (error instanceof AccountError) {
        if (error.code === 'SESSION_EXPIRED') return { state: 'anonymous' as const }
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
    client.removeQueries({ queryKey: ['users'] })
    await client.resetQueries({ queryKey: sessionQuery.queryKey })
  }
  return { query: session, refresh }
}
