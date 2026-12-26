import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { NewProject } from '@/features/catalog/projects'
import { AccessDenied } from '@/ui/access-denied'

export const Route = createFileRoute('/admin/projects/new')({
  component: function Screen() {
    const {
      query: { data },
    } = useSession()

    if (data?.state !== 'full') return null
    if (!data.user.isAdmin) return <AccessDenied adminOnly />
    return <NewProject userId={data.user.id} />
  },
})
