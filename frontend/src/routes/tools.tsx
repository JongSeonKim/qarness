import { createFileRoute } from '@tanstack/react-router'

import { useSession } from '@/app/session'
import { CatalogPage } from '@/features/catalog/catalog-page'

export const Route = createFileRoute('/tools')({
  validateSearch: (search: Record<string, unknown>) => ({
    project: typeof search.project === 'string' ? search.project : undefined,
  }),
  component: function Screen() {
    const {
      query: { data },
    } = useSession()
    const { project } = Route.useSearch()
    return data?.state === 'full' ? <CatalogPage key={project} user={data.user} selected={project} kind="tool" /> : null
  },
})
