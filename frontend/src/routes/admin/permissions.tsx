import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Permissions } from '@/features/catalog/permissions'

export const Route = createFileRoute('/admin/permissions')({
  component: function AdminPermissions() {
    const {
      query: { data },
      refresh,
      reload,
    } = useSession()
    if (data?.state !== 'full') return null
    return (
      <Permissions
        key={data.user.id}
        userId={data.user.id}
        isAdmin={data.user.isAdmin}
        refreshSession={refresh}
        reloadSession={reload}
      />
    )
  },
})
