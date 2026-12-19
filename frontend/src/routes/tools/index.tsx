import { createFileRoute } from '@tanstack/react-router'

import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { CatalogPage } from '@/features/catalog/catalog-page'
import { RevisionDetail } from '@/features/catalog/revision-detail'
import { revisionDetailTarget, revisionSearch } from '@/features/catalog/revision-search'

export const Route = createFileRoute('/tools/')({
  validateSearch: revisionSearch,
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    const { project: currentProject, projects, projectsError, missingProject } = useProject()
    const search = Route.useSearch()
    const navigate = Route.useNavigate()
    const detail = revisionDetailTarget(search)
    if (data?.state === 'full' && detail)
      return (
        <RevisionDetail
          userId={data.user.id}
          projectId={detail.projectId}
          item={detail.item}
          revision={detail.revision}
          kind="tool"
        />
      )
    return data?.state === 'full' ? (
      <CatalogPage
        user={data.user}
        kind="tool"
        project={currentProject}
        projects={projects}
        projectsError={projectsError}
        missingProject={missingProject}
        search={search}
        change={(next) => void navigate({ search: next, replace: true, resetScroll: false })}
      />
    ) : null
  },
})
