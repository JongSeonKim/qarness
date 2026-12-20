import { createFileRoute } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { CaseDetailPage } from '@/features/catalog/catalog-detail'
import { catalogDetailSearch } from '@/features/catalog/detail-search'

export const Route = createFileRoute('/tcs/$caseId/')({
  validateSearch: catalogDetailSearch,
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    const { project, projects, projectsError, missingProject } = useProject()
    const { caseId } = Route.useParams()
    const search = Route.useSearch()
    if (data?.state !== 'full') return null
    return (
      <CaseDetailPage
        user={data.user}
        project={project}
        projects={projects}
        projectsError={projectsError}
        missingProject={missingProject}
        caseId={caseId}
        revision={search.rev}
        from={search.from}
        to={search.to}
      />
    )
  },
})
