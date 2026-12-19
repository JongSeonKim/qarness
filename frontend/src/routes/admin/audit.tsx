import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Audit } from '@/features/operations/audit'
import { AccessDenied } from '@/ui/access-denied'

export const Route = createFileRoute('/admin/audit')({
  component: function AdminAudit() {
    const {
      query: { data },
      refresh,
    } = useSession()
    if (data?.state !== 'full') return null
    if (!data.user.isAdmin) return <AccessDenied />
    return <Audit key={data.user.id} userId={data.user.id} refreshSession={refresh} />
  },
})
