import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { ProjectEditor } from '@/features/catalog/projects'
import { AccessDenied } from '@/ui/access-denied'

export const Route = createFileRoute('/admin/projects/$projectId')({
  component: function Screen() {
    const {
      query: { data, dataUpdatedAt },
      reload,
    } = useSession()
    const { projectId } = Route.useParams()
    if (data?.state !== 'full') return null
    if (!data.user.isAdmin)
      return (
        <section className="stack">
          <h1>프로젝트</h1>
          <AccessDenied />
        </section>
      )
    return (
      <ProjectEditor
        key={`${data.user.id}:${projectId}`}
        userId={data.user.id}
        projectId={projectId}
        sessionReadAt={dataUpdatedAt}
        reloadSession={reload}
      />
    )
  },
})
