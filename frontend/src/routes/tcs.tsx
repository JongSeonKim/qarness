import { createFileRoute, Outlet } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { CaseDraftScope } from '@/features/catalog/case-draft-scope'

export const Route = createFileRoute('/tcs')({
  component: function Cases() {
    const {
      query: { data },
    } = useSession()
    const { project } = useProject()
    if (data?.state !== 'full') return null
    return (
      <CaseDraftScope key={`${data.user.id}:${project?.id}`}>
        <Outlet />
      </CaseDraftScope>
    )
  },
})
