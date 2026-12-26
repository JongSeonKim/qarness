import { createFileRoute } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { ToolDetailPage } from '@/features/catalog/catalog-detail'
import { catalogDetailSearch } from '@/features/catalog/detail-search'
import { toolListSearch } from '@/features/catalog/revision-search'

export const Route = createFileRoute('/tools/$toolId/')({
  validateSearch: (search: Record<string, unknown>) => ({ ...toolListSearch(search), ...catalogDetailSearch(search) }),
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    const { project, projects, projectsError, missingProject } = useProject()
    const { toolId } = Route.useParams()
    const search = Route.useSearch()
    if (data?.state !== 'full') return null
    return (
      <ToolDetailPage
        user={data.user}
        project={project}
        projects={projects}
        projectsError={projectsError}
        missingProject={missingProject}
        toolId={toolId}
        revision={search.rev}
        from={search.from}
        to={search.to}
      />
    )
  },
})
