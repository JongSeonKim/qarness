import { createFileRoute } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { catalogProjectSearch } from '@/features/catalog/project-search'
import { ToolCreatePage } from '@/features/catalog/tools'

export const Route = createFileRoute('/tools/new')({
  validateSearch: catalogProjectSearch,
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    const { project, projects, projectsError, missingProject } = useProject()
    if (data?.state !== 'full') return null
    return (
      <ToolCreatePage
        user={data.user}
        project={project}
        projects={projects}
        projectsError={projectsError}
        missingProject={missingProject}
      />
    )
  },
})
