import { useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'

import { currentSessionUserId, useSession } from '@/app/session'
import { ConnectPage } from '@/features/daemon/connect-page'

interface ConnectSearch {
  request?: string
}

export const Route = createFileRoute('/daemon/connect')({
  validateSearch: (search: Record<string, unknown>): ConnectSearch => ({
    request: typeof search.request === 'string' && search.request.trim() !== '' ? search.request : undefined,
  }),
  component: function Screen() {
    const client = useQueryClient()
    const { query, refresh, reload } = useSession()
    const { request } = Route.useSearch()
    if (query.data?.state !== 'full') return null
    return (
      <ConnectPage
        key={`${query.data.user.id}:${request ?? ''}`}
        user={query.data.user}
        request={request}
        refresh={refresh}
        reload={async () => {
          await reload()
          return currentSessionUserId(client)
        }}
      />
    )
  },
})
