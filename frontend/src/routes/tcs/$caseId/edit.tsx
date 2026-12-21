import { createFileRoute } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { revisionSearch } from '@/features/catalog/revision-search'
import { CaseEditPage } from '@/features/catalog/test-cases'

export const Route = createFileRoute('/tcs/$caseId/edit')({
  validateSearch: revisionSearch,
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    const { project, projects, projectsError, missingProject } = useProject()
    const { caseId } = Route.useParams()
    if (data?.state !== 'full') return null
    return (
      <CaseEditPage
        user={data.user}
        project={project}
        projects={projects}
        projectsError={projectsError}
        missingProject={missingProject}
        caseId={caseId}
      />
    )
  },
})
