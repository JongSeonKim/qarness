import { normalizeCategoryFilter } from '@/domain/category'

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
    category: normalizeCategoryFilter(search.category),
    q: query || undefined,
    tool: typeof tool === 'string' && tool ? tool : undefined,
  }
}
