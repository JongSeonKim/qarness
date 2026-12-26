import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { Projects } from '@/features/catalog/projects'
import { AccessDenied } from '@/ui/access-denied'

export const Route = createFileRoute('/admin/projects/')({
  component: function Screen() {
    const {
      query: { data },
    } = useSession()

    if (data?.state !== 'full') return null
    if (!data.user.isAdmin)
      return (
        <section className="stack">
          <h1>프로젝트</h1>
          <AccessDenied />
        </section>
      )
    return <Projects userId={data.user.id} />
  },
})
