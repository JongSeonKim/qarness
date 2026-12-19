import { createFileRoute } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { catalogProjectSearch } from '@/features/catalog/project-search'
import { ToolEditPage } from '@/features/catalog/tools'

export const Route = createFileRoute('/tools/$toolId/edit')({
  validateSearch: catalogProjectSearch,
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    const { project, projects, projectsError, missingProject } = useProject()
    const { toolId } = Route.useParams()
    if (data?.state !== 'full') return null
    return (
      <ToolEditPage
        user={data.user}
        project={project}
        projects={projects}
        projectsError={projectsError}
        missingProject={missingProject}
        toolId={toolId}
      />
    )
  },
})
