import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Permissions } from '@/features/catalog/permissions'
import { AccessDenied } from '@/ui/access-denied'

export const Route = createFileRoute('/admin/permissions')({
  component: function AdminPermissions() {
    const {
      query: { data },
      refresh,
    } = useSession()
    if (data?.state !== 'full') return null
    if (!data.user.isAdmin)
      return (
        <section className="stack">
          <h1>권한</h1>
          <AccessDenied />
        </section>
      )
    return <Permissions key={data.user.id} userId={data.user.id} refreshSession={refresh} />
  },
})
