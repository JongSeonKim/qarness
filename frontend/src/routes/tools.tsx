import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { CatalogPage } from '@/features/catalog/catalog-page'
import { RevisionDetail } from '@/features/catalog/revision-detail'
import { revisionSearch } from '@/features/catalog/revision-search'

export const Route = createFileRoute('/tools')({
  validateSearch: revisionSearch,
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    const { project, projectId, item, rev } = Route.useSearch()
    if (data?.state === 'full' && projectId && item && rev)
      return <RevisionDetail userId={data.user.id} projectId={projectId} item={item} revision={rev} kind="tool" />
    return data?.state === 'full' ? <CatalogPage key={project} user={data.user} selected={project} kind="tool" /> : null
  },
})
