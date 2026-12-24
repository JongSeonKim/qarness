import { useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'

import { currentSessionUserId, useSession } from '@/app/session'
import { CodeEntry } from '@/features/daemon/code-entry'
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
    const { query, refresh, reload, signOut } = useSession()
    const { request } = Route.useSearch()
    const navigate = Route.useNavigate()
    if (query.data?.state !== 'full') return null
    const { user } = query.data
    const reloadUserId = async () => {
      await reload()
      return currentSessionUserId(client)
    }
    if (!request) {
      return (
        <CodeEntry
          key={user.id}
          user={user}
          refresh={refresh}
          reload={reloadUserId}
          signOut={signOut}
          onOpen={(pairingId) => navigate({ search: { request: pairingId } })}
        />
      )
    }
    return (
      <ConnectPage
        key={`${user.id}:${request}`}
        user={user}
        request={request}
        refresh={refresh}
        reload={reloadUserId}
        signOut={signOut}
      />
    )
  },
})
