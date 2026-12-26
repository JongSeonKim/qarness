import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { ProjectEditor } from '@/features/catalog/projects'

export const Route = createFileRoute('/admin/projects/$projectId')({
  component: function Screen() {
    const {
      query: { data, dataUpdatedAt },
      confirmUserId,
    } = useSession()
    const { projectId } = Route.useParams()
    if (data?.state !== 'full') return null
    if (!data.user.isAdmin) return <p role="alert">관리자 권한이 필요합니다.</p>
    return (
      <ProjectEditor
        key={`${data.user.id}:${projectId}`}
        userId={data.user.id}
        projectId={projectId}
        sessionReadAt={dataUpdatedAt}
        reloadSession={confirmUserId}
      />
    )
  },
})
