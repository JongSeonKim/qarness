import { catalogProjectSearch } from './project-search'

export interface RevisionSearch {
  project?: string
  q?: string
  tool?: string
  category?: string
}

export function revisionSearch(search: Record<string, unknown>): RevisionSearch {
  const { q, tool } = search
  const query = typeof q === 'string' ? q.trim() : ''
  return {
    ...catalogProjectSearch(search),
    category: typeof search.category === 'string' && search.category ? search.category : undefined,
    q: query || undefined,
    tool: typeof tool === 'string' && tool ? tool : undefined,
  }
}
