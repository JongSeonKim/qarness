import { createFileRoute } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { ProposalsPage } from '@/features/proposals/proposal-list'
import { proposalSearch } from '@/features/proposals/proposal-search'

export const Route = createFileRoute('/proposals/')({
  validateSearch: proposalSearch,
  component: function Screen() {
    const { query } = useSession()
    const { project, projects, projectsLoading, projectsError, missingProject } = useProject()
    const search = Route.useSearch()
    const navigate = Route.useNavigate()
    return query.data?.state === 'full' ? (
      <ProposalsPage
        userId={query.data.user.id}
        isAdmin={query.data.user.isAdmin}
        search={search}
        change={(next) => void navigate({ search: next })}
        project={project}
        projects={projects}
        projectsLoading={projectsLoading}
        projectsError={projectsError}
        missingProject={missingProject}
      />
    ) : null
  },
})
