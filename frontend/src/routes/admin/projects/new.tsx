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
    if (!data.user.isAdmin)
      return (
        <section className="stack">
          <h1>새 프로젝트</h1>
          <AccessDenied />
        </section>
      )
    return <NewProject userId={data.user.id} />
  },
})
